"""Ricerca libera nelle banche dati pubbliche (stile banca dati giuridica).

Una ricerca per parole interroga in parallelo le fonti scelte e restituisce un elenco
unico di provvedimenti con estremi, data, passo pertinente e collegamento al testo
integrale. Se la ricerca contiene estremi di norme (art. 2043 c.c.), mostra anche il
testo vigente dell'articolo da Normattiva.
"""

from __future__ import annotations

import asyncio
import html
import re
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from it_eli_mcp import server as eli
from it_eli_mcp.akn import find_article
from it_eli_mcp.caselaw import db as cost_db
from it_eli_mcp.cassazione import client as cass
from it_eli_mcp.cassazione.records import normalize_decision
from it_eli_mcp.client import NormattivaClient
from it_eli_mcp.giustizia_amministrativa import client as ga
from it_eli_mcp.verify import parse_citations

from .estrai import _pdf_text
from .verifica import CASS_URL, GA_URL, _cost_conn, _fmt_date, _iso_to_tuple, _sede_label

LIMIT = 30


@dataclass
class Risultato:
    fonte: str          # cass | cost | ga | norma
    organo: str
    citazione: str
    data: str           # gg/mm/aaaa (deposito o pubblicazione)
    estratto: str       # HTML già sanificato, con <mark> sui termini trovati
    doc_id: str | None  # per aprire il testo integrale
    link: str | None
    ordine: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _snippet(raw: str, open_tag: str, close_tag: str) -> str:
    """Estratto sicuro: tutto escapato tranne i marcatori dei termini trovati."""
    s = html.escape(re.sub(r"\s+", " ", raw or "").strip())
    s = s.replace(html.escape(open_tag), "<mark>").replace(html.escape(close_tag), "</mark>")
    return s


def _words(query: str) -> list[str]:
    return [w for w in re.findall(r"[\wàèéìòùÀÈÉÌÒÙ'-]{2,}", query) if w.lower() not in _STOP]


_STOP = {"di", "del", "della", "dei", "delle", "il", "lo", "la", "le", "gli", "un", "una",
         "e", "ed", "o", "per", "con", "su", "in", "da", "al", "alla", "ai", "che", "non"}


# ---------------------------------------------------------------------------
# Fonti
# ---------------------------------------------------------------------------

async def _cassazione(query: str, frase: bool, sezione: str | None, anno: str | None) -> tuple[int, list[Risultato]]:
    if frase:
        clauses = [f'ocr:"{cass._sanitize_term(query)}"']
    else:
        clauses = [f'ocr:"{cass._sanitize_term(w)}"' for w in _words(query)] or [f'ocr:"{cass._sanitize_term(query)}"']
    if sezione == "civile":
        clauses.append("kind:snciv")
    elif sezione == "penale":
        clauses.append("kind:snpen")
    elif sezione == "lavoro":
        clauses += ["kind:snciv", "szdec:L"]
    elif sezione == "tributaria":
        clauses += ["kind:snciv", "szdec:5"]
    if anno:
        clauses.append(f"anno:{anno}")
    params = {
        "q": " AND ".join(clauses), "rows": str(LIMIT), "wt": "json",
        "fl": "id,kind,numdec,anno,tipoprov,szdec,ssz,datdec,datdep,pd,materia",
        "hl": "true", "hl.fl": "ocr", "hl.snippets": "2", "hl.fragsize": "240",
        "hl.simple.pre": "[[", "hl.simple.post": "]]",
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0),
                                 headers={"User-Agent": "verifica-citazioni/1.0"}) as client:
        data = await cass._get(client, params)
    resp = data.get("response", {})
    hl = data.get("highlighting") or {}
    out = []
    for i, raw in enumerate(resp.get("docs", [])):
        try:
            d = normalize_decision(raw)
        except ValueError:
            continue
        frags = (hl.get(d.sic_id) or {}).get("ocr") or []
        out.append(Risultato(
            fonte="cass", organo="Cassazione " + ("penale" if d.kind == "snpen" else "civile"),
            citazione=d.citation, data=_fmt_date(_iso_to_tuple(d.data_deposito)),
            estratto=" ... ".join(_snippet(f, "[[", "]]") for f in frags),
            doc_id=d.sic_id, link=CASS_URL, ordine=i,
        ))
    return int(resp.get("numFound", 0)), out


async def _corte_cost(query: str, anno: str | None) -> tuple[int, list[Risultato]]:
    conn = await _cost_conn()
    fts_query = " ".join(_words(query)) or query
    try:
        rows = cost_db.search(conn, fts_query, anno=anno, limit=LIMIT)
        sql, params = "SELECT COUNT(*) FROM decisions WHERE decisions MATCH ?", [cost_db._sanitize_query(fts_query)]
        if anno:
            sql += " AND anno = ?"
            params.append(anno)
        total = int(conn.execute(sql, params).fetchone()[0])
    finally:
        conn.close()
    out = [Risultato(
        fonte="cost", organo="Corte costituzionale", citazione=r["citation"],
        data=r.get("data_deposito") or "", estratto=_snippet(r.get("snippet") or "", "<<", ">>"),
        doc_id=r["ecli"], link=r.get("source_url"), ordine=i,
    ) for i, r in enumerate(rows)]
    return total, out


async def _giustizia_amm(query: str, sede: str | None, anno: str | None) -> tuple[int, list[Risultato]]:
    total, hits = await ga.search(query, sede=sede or None, anno=anno or None, limit=60)
    terms = _words(query)
    out = []
    for i, h in enumerate(hits[:LIMIT]):
        snip = html.escape(h.snippet or "")
        for t in terms:
            snip = re.sub(rf"({re.escape(html.escape(t))})", r"<mark>\1</mark>", snip, flags=re.IGNORECASE)
        organo = _sede_label(h.sede) if h.sede.upper().startswith(("CONSIGLIO", "C.G.A")) else f"TAR {_sede_label(h.sede)}"
        out.append(Risultato(
            fonte="ga", organo=organo, citazione=h.citation, data="",
            estratto=snip, doc_id=h.document_url, link=h.document_url or GA_URL, ordine=i,
        ))
    return total, out


async def _norme(query: str) -> list[Risultato]:
    cites = [c for c in parse_citations(query, max_citations=5) if c.kind == "statute"]
    out: list[Risultato] = []
    if not cites:
        return out
    async with NormattivaClient(base_url=eli._base_url()) as client:
        for i, c in enumerate(cites):
            ref = eli._statute_reference(c)
            if not ref:
                continue
            try:
                doc = await eli._fetch_act_doc(client, ref)
            except Exception:
                continue
            art = find_article(doc, c.article or "")
            if art is None:
                continue
            title = getattr(doc, "title", None) or ref
            heading = f" ({art.heading})" if art.heading else ""
            out.append(Risultato(
                fonte="norma", organo="Normattiva",
                citazione=f"Art. {c.article}{heading}, {title}",
                data="testo vigente", estratto=html.escape(art.text[:700]) + ("..." if len(art.text) > 700 else ""),
                doc_id=None, link=eli.entry_url(ref), ordine=i,
            ))
    return out


# ---------------------------------------------------------------------------
# Ricerca combinata
# ---------------------------------------------------------------------------

async def cerca(
    query: str,
    fonti: list[str],
    *,
    frase: bool = False,
    anno: str | None = None,
    sezione_cass: str | None = None,
    sede_ga: str | None = None,
) -> dict[str, Any]:
    query = (query or "").strip()
    if len(query) < 3:
        raise ValueError("Scrivi almeno 3 caratteri.")
    if anno and not re.fullmatch(r"\d{4}", anno):
        raise ValueError("L'anno deve avere 4 cifre.")

    tasks: dict[str, Any] = {}
    if "norma" in fonti:
        tasks["norma"] = _norme(query)
    skipped: dict[str, Any] = {}
    if "cass" in fonti:
        from .fonti import STATO
        if STATO["fonti"]["cass"]["ok"] is False:
            skipped["cass"] = {"totale": None, "errore": "fonte non raggiungibile da questa rete"}
        else:
            tasks["cass"] = _cassazione(query, frase, sezione_cass, anno)
    if "cost" in fonti:
        tasks["cost"] = _corte_cost(query, anno)
    if "ga" in fonti:
        tasks["ga"] = _giustizia_amm(query, sede_ga, anno)

    done = await asyncio.gather(*tasks.values(), return_exceptions=True)
    per_fonte: dict[str, Any] = dict(skipped)
    risultati: list[Risultato] = []
    for key, res in zip(tasks, done, strict=True):
        if isinstance(res, BaseException):
            per_fonte[key] = {"totale": None, "errore": _err(key, res)}
            continue
        if key == "norma":
            if res:  # mostrato solo se la ricerca contiene estremi di norme
                per_fonte[key] = {"totale": len(res), "errore": None}
                risultati.extend(res)
        else:
            total, items = res
            per_fonte[key] = {"totale": total, "mostrati": len(items), "errore": None}
            risultati.extend(items)
    return {"query": query, "fonti": per_fonte, "risultati": [r.as_dict() for r in risultati]}


def _err(key: str, exc: BaseException) -> str:
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)) or "network" in str(exc).lower():
        return "fonte non raggiungibile da questa rete"
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Testo integrale
# ---------------------------------------------------------------------------

async def testo(fonte: str, doc_id: str) -> dict[str, Any]:
    if fonte == "cass":
        d = await cass.get_by_id(doc_id)
        if d is None:
            raise ValueError("Decisione non trovata.")
        return {"titolo": d.citation, "testo": d.testo, "massima": d.massima, "link": CASS_URL,
                "data": _fmt_date(_iso_to_tuple(d.data_deposito))}
    if fonte == "cost":
        conn = await _cost_conn()
        try:
            row = cost_db.get_by_ecli(conn, doc_id)
        finally:
            conn.close()
        if row is None:
            raise ValueError("Decisione non trovata.")
        parts = [row.get("epigrafe"), row.get("testo"), row.get("dispositivo")]
        return {"titolo": row.get("citation"), "testo": "\n\n".join(p for p in parts if p),
                "massima": "", "link": row.get("source_url"), "data": row.get("data_deposito")}
    if fonte == "ga":
        if not doc_id.startswith(ga.MDP_DOCUMENT_PREFIX):
            raise ValueError("Indirizzo del documento non valido.")
        async with ga._client() as client:
            resp = await client.get(doc_id)
            resp.raise_for_status()
        if resp.content.lstrip()[:5] == b"%PDF-":
            # Alcuni provvedimenti sono pubblicati solo in PDF: se ne estrae il testo.
            body = _pdf_text(resp.content)
            m = re.search(r"nomeFile=(\d{4})(\d+)_", doc_id)
            titolo = f"Provvedimento n. {int(m.group(2))}/{m.group(1)}" if m else "Provvedimento"
            return {"titolo": titolo, "testo": body, "massima": "", "link": doc_id, "data": ""}
        d = ga.parse_document(resp.content)
        titolo = f"{d.tipologia.title()} n. {int(d.numero or 0)}/{d.anno}".strip()
        return {"titolo": titolo, "testo": d.testo, "massima": "", "link": doc_id,
                "data": _fmt_date(_iso_to_tuple(d.data_pubblicazione)) or d.data_pubblicazione}
    raise ValueError("Fonte sconosciuta.")
