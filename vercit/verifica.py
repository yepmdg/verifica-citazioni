"""Verifica delle citazioni sulle banche dati pubbliche ufficiali.

Fonti (tutte gratuite, senza credenziali, nessun modello di IA):
- Normattiva (norme statali, articolo per articolo)
- Corte costituzionale, open data (indice locale completo dal 1956)
- Corte di cassazione, SentenzeWeb (ricerca pubblica)
- Giustizia amministrativa (Consiglio di Stato, C.G.A.R.S., TAR)
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from it_eli_mcp import server as eli
from it_eli_mcp.caselaw import corpus as cost_corpus
from it_eli_mcp.caselaw import db as cost_db
from it_eli_mcp.cassazione import client as cass
from it_eli_mcp.cassazione.records import normalize_decision
from it_eli_mcp.client import NormattivaClient
from it_eli_mcp.giustizia_amministrativa import client as ga
from it_eli_mcp.verify import parse_citations

from .estrai import CaseCitation, normalize, parse_case_citations

VERIFICATA = "verificata"
DA_CONTROLLARE = "da_controllare"
NON_TROVATA = "non_trovata"
NON_VERIFICABILE = "non_verificabile"

FONTE = {
    "norma": "Normattiva",
    "cost": "Corte costituzionale (open data)",
    "cass": "Cassazione - SentenzeWeb",
    "cds": "Giustizia amministrativa",
    "cgars": "Giustizia amministrativa",
    "tar": "Giustizia amministrativa",
}
TIPO = {
    "norma": "Norma",
    "cost": "Corte costituzionale",
    "cass": "Cassazione",
    "cds": "Consiglio di Stato",
    "cgars": "C.G.A.R.S.",
    "tar": "TAR",
}

CASS_URL = "https://www.italgiure.giustizia.it/sncass/"
GA_URL = "https://www.giustizia-amministrativa.it/web/guest/dcsnprr"


@dataclass
class Esito:
    citazione: str
    tipo: str
    stato: str
    dettaglio: str
    fonte: str
    link: str | None = None
    trovata_come: str | None = None
    note: list[str] = field(default_factory=list)
    posizione: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Utilità di confronto
# ---------------------------------------------------------------------------

def _fmt_date(d: tuple[int, int, int] | None) -> str:
    return f"{d[2]:02d}/{d[1]:02d}/{d[0]}" if d else ""


def _iso_to_tuple(s: str | None) -> tuple[int, int, int] | None:
    """'2021-07-22' o '22/07/2021' -> (2021, 7, 22)."""
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s.strip())
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s.strip())
    if m:
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def _section_of_number(label: str | None) -> str | None:
    """'SEZIONE 4' -> '4'; '3' -> '3'."""
    if not label:
        return None
    m = re.search(r"(\d+)", label)
    return m.group(1) if m else None


def _date_note(cited: tuple[int, int, int] | None, *found: tuple[str, str | None]) -> str | None:
    """Nota se la data citata non coincide con nessuna delle date della decisione."""
    if not cited:
        return None
    dates = [(lbl, _iso_to_tuple(v)) for lbl, v in found]
    dates = [(lbl, d) for lbl, d in dates if d]
    if not dates or any(d == cited for _, d in dates):
        return None
    elenco = ", ".join(f"{lbl} {_fmt_date(d)}" for lbl, d in dates)
    return f"data citata {_fmt_date(cited)} diversa da quella della decisione ({elenco})"


# ---------------------------------------------------------------------------
# Norme (Normattiva)
# ---------------------------------------------------------------------------

_STATUS_MAP = {
    "verified": VERIFICATA,
    "not_found": NON_TROVATA,
    "content_mismatch": DA_CONTROLLARE,
    "unverified": NON_VERIFICABILE,
}


def _translate_statute_detail(check: Any, gaps: list[Any]) -> tuple[str, list[str]]:
    notes: list[str] = []
    if check.status == "verified":
        dettaglio = f"Articolo esistente: {check.human_readable_citation}"
    elif check.status == "not_found":
        hint = check.range_hint or ""
        m = re.search(r"the act has (\d+) articles, numbered art\. (\S+)", hint)
        dettaglio = f"L'articolo {check.article} non esiste in questo atto"
        if m:
            dettaglio += f" (l'atto ha {m.group(1)} articoli, numerati art. {m.group(2).rstrip('.')})"
    elif check.status == "content_mismatch":
        dettaglio = (f"Articolo esistente, ma la descrizione tra parentesi non corrisponde al "
                     f"testo della norma ({check.human_readable_citation})")
    else:
        dettaglio = "Atto non identificabile o non disponibile su Normattiva"
        for g in gaps:
            if g.citation == check.raw:
                if g.gap_type == "unparseable_citation":
                    dettaglio = "Atto non indicato accanto all'articolo: impossibile verificare"
                elif g.gap_type == "upstream_unavailable":
                    dettaglio = "Normattiva non raggiungibile: riprova più tardi"
                elif g.gap_type == "out_of_corpus":
                    dettaglio = ("Atto non trovato su Normattiva in formato consultabile: "
                                 "controlla gli estremi dell'atto")
    if check.comma and "not machine-checkable" in check.detail:
        notes.append(f"comma {check.comma} non verificabile automaticamente")
    elif check.comma and "not found among detected commi" in check.detail:
        notes.append(f"comma {check.comma} non trovato nel testo dell'articolo")
    return dettaglio, notes


async def verify_statutes(text: str, on_each: Callable[[str], None] | None = None) -> list[Esito]:
    cites = [c for c in parse_citations(text, max_citations=10_000) if c.kind == "statute"]
    out: list[Esito] = []
    if not cites:
        return out
    doc_cache: dict[str, Any] = {}
    async with NormattivaClient(base_url=eli._base_url()) as client:
        for cite in cites:
            gaps: list[Any] = []
            try:
                check = await eli._verify_statute(cite, client, doc_cache, gaps)
            except Exception as exc:  # una norma problematica non ferma le altre
                out.append(Esito(cite.raw, TIPO["norma"], NON_VERIFICABILE,
                                 f"Errore durante la verifica: {exc}", FONTE["norma"],
                                 posizione=max(text.find(cite.raw), 0)))
                if on_each:
                    on_each(cite.raw)
                continue
            dettaglio, notes = _translate_statute_detail(check, gaps)
            out.append(Esito(
                citazione=cite.raw, tipo=TIPO["norma"], stato=_STATUS_MAP[check.status],
                dettaglio=dettaglio, fonte=FONTE["norma"], link=check.source_url,
                trovata_come=check.human_readable_citation if check.status in ("verified", "content_mismatch") else None,
                note=notes,
                posizione=max(text.find(cite.raw), 0),
            ))
            if on_each:
                on_each(cite.raw)
    return out


# ---------------------------------------------------------------------------
# Corte costituzionale
# ---------------------------------------------------------------------------

_cost_lock = asyncio.Lock()
_cost_path: Any = None


async def _cost_conn():
    global _cost_path
    async with _cost_lock:
        if _cost_path is None:
            _cost_path = await cost_corpus.ensure_index()
    return cost_db.connect(_cost_path, must_exist=True)


async def verify_cost(c: CaseCitation) -> Esito:
    base = dict(citazione=c.raw, tipo=TIPO["cost"], fonte=FONTE["cost"], posizione=c.position)
    if c.year is None:
        return Esito(**base, stato=NON_VERIFICABILE, dettaglio="Anno della decisione non indicato")
    ecli = f"ECLI:IT:COST:{c.year}:{c.number}"
    try:
        conn = await _cost_conn()
    except Exception as exc:
        return Esito(**base, stato=NON_VERIFICABILE,
                     dettaglio=f"Indice della Corte costituzionale non disponibile: {exc}")
    try:
        row = cost_db.get_by_ecli(conn, ecli)
    finally:
        conn.close()
    if row is None:
        from .fonti import STATO, last_cost_year
        latest = last_cost_year()
        if latest is None or c.year >= latest:
            agg = STATO["archivio_cost"].get("aggiornato_al") or "data sconosciuta"
            return Esito(**base, stato=DA_CONTROLLARE,
                         dettaglio=(f"Decisione n. {c.number}/{c.year} non presente nell'archivio "
                                    f"(aggiornato al {agg}): potrebbe essere più recente"))
        return Esito(**base, stato=NON_TROVATA,
                     dettaglio=f"Nessuna decisione n. {c.number}/{c.year} (archivio completo dal 1956)")
    notes: list[str] = []
    tip = (row.get("tipologia_label") or "").lower()
    if c.tipo in ("sentenza", "ordinanza") and tip and c.tipo != tip:
        notes.append(f"citata come {c.tipo}, ma è una {tip}")
    dn = _date_note(c.date, ("decisione", row.get("data_decisione")),
                    ("deposito", row.get("data_deposito")))
    if dn:
        notes.append(dn)
    return Esito(**base, stato=DA_CONTROLLARE if notes else VERIFICATA,
                 dettaglio=f"Esiste: {row.get('citation')}, depositata il {row.get('data_deposito')}",
                 link=row.get("source_url"), trovata_come=row.get("citation"), note=notes)


# ---------------------------------------------------------------------------
# Cassazione (SentenzeWeb)
# ---------------------------------------------------------------------------

_CASS_FIELDS = "id,kind,numdec,anno,tipoprov,szdec,ssz,datdec,datdep,pd,materia"
_cass_reachable: bool | None = None


async def _cass_query(q: str, timeout_s: float) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_s, connect=10.0),
        headers={"User-Agent": "verifica-citazioni/1.0"},
        follow_redirects=True,
    ) as client:
        resp = await client.get(cass.BASE_URL, params={
            "q": q, "rows": "10", "wt": "json", "fl": _CASS_FIELDS,
        })
        resp.raise_for_status()
        return list(resp.json().get("response", {}).get("docs", []))


def _cass_section_note(c: CaseCitation, rec: Any) -> str | None:
    if not c.section or c.section in ("un", "feriale"):
        return None
    if c.section == "lav":
        return None if rec.szdec.upper() == "L" else "citata come sez. lavoro, ma la decisione non è della sezione lavoro"
    if c.section == "trib":
        return None if rec.szdec == "5" else "citata come sez. tributaria, ma la decisione non è della sezione tributaria"
    cited = re.match(r"\d+", c.section)
    if cited and rec.ssz and rec.ssz not in ("0", ""):
        if cited.group(0) != rec.ssz.strip():
            return f"sezione citata {c.section}, ma la decisione risulta della sez. {rec.ssz}"
    return None


async def verify_cass(c: CaseCitation, query: Callable[..., Any] = _cass_query) -> Esito:
    global _cass_reachable
    base = dict(citazione=c.raw, tipo=TIPO["cass"], fonte=FONTE["cass"], posizione=c.position)
    if c.year is None:
        return Esito(**base, stato=NON_VERIFICABILE, dettaglio="Anno della decisione non indicato")
    if _cass_reachable is False:
        return Esito(**base, stato=NON_VERIFICABILE, link=CASS_URL,
                     dettaglio="SentenzeWeb non raggiungibile da questa rete: verifica a mano")
    q = f"numdec:{c.number} AND anno:{c.year}"
    if c.chamber:
        q += f" AND kind:{'snpen' if c.chamber == 'pen' else 'snciv'}"
    try:
        docs = await query(q, 25.0)
        _cass_reachable = True
    except (httpx.TransportError, httpx.TimeoutException):
        if _cass_reachable is None:
            _cass_reachable = False
        return Esito(**base, stato=NON_VERIFICABILE, link=CASS_URL,
                     dettaglio="SentenzeWeb non raggiungibile da questa rete: verifica a mano")
    except (httpx.HTTPStatusError, ValueError) as exc:
        return Esito(**base, stato=NON_VERIFICABILE, link=CASS_URL,
                     dettaglio=f"Risposta non valida da SentenzeWeb: {exc}")

    recs = []
    for d in docs:
        try:
            recs.append(normalize_decision(d))
        except ValueError:
            continue
    if not recs:
        return Esito(**base, stato=NON_TROVATA, link=CASS_URL,
                     dettaglio=(f"Nessuna decisione n. {c.number}/{c.year} su SentenzeWeb. "
                                "Attenzione: SentenzeWeb non contiene tutto l'archivio, "
                                "controlla su DeJure o ItalgiureWeb"))

    def score(rec: Any) -> int:
        s = 0
        if c.tipo and c.tipo.startswith(rec.tipoprov.lower()[:3]):
            s += 2
        if _cass_section_note(c, rec) is None:
            s += 1
        if not _date_note(c.date, ("decisione", rec.data_decisione), ("deposito", rec.data_deposito)):
            s += 1
        return s

    recs.sort(key=score, reverse=True)
    best = recs[0]
    notes: list[str] = []
    if len(recs) > 1 and not c.chamber:
        notes.append(f"{len(recs)} decisioni con questo numero e anno (civile/penale): "
                     "indica la sezione civile o penale")
    sn = _cass_section_note(c, best)
    if sn:
        notes.append(sn)
    dn = _date_note(c.date, ("decisione", best.data_decisione), ("deposito", best.data_deposito))
    if dn:
        notes.append(dn)
    if c.tipo and best.tipoprov and not c.tipo.startswith(best.tipoprov.lower()[:3]):
        notes.append(f"citata come {c.tipo}, ma è una {best.tipoprov.lower()}")
    dep = _fmt_date(_iso_to_tuple(best.data_deposito))
    return Esito(**base, stato=DA_CONTROLLARE if notes else VERIFICATA,
                 dettaglio=f"Esiste: {best.citation}" + (f", depositata il {dep}" if dep else ""),
                 link=CASS_URL, trovata_come=best.citation, note=notes)


# ---------------------------------------------------------------------------
# Giustizia amministrativa (CdS, C.G.A.R.S., TAR)
# ---------------------------------------------------------------------------

def _sede_label(sede: str) -> str:
    """'CONSIGLIO DI STATO' -> 'Consiglio di Stato'; 'ROMA' -> 'Roma'."""
    words = (sede or "").title().split()
    return " ".join(w.lower() if w.lower() in ("di", "del", "della", "per", "la") and i else w
                    for i, w in enumerate(words))


_ga_sem = asyncio.Semaphore(2)  # il portale è lento: poche richieste alla volta


async def _ga_search(numero: str, anno: str, sede: str | None):
    async with _ga_sem:
        return await ga.search(numero=numero, anno=anno, sede=sede, limit=60)


async def verify_ga(c: CaseCitation, search: Callable[..., Any] = _ga_search) -> Esito:
    base = dict(citazione=c.raw, tipo=TIPO[c.court], fonte=FONTE[c.court],
                posizione=c.position, link=GA_URL)
    if c.year is None:
        return Esito(**base, stato=NON_VERIFICABILE, dettaglio="Anno della decisione non indicato")
    if c.court == "cds":
        seats: list[str | None] = ["Consiglio di Stato"]
    elif c.court == "cgars":
        seats = ["C.G.A.R.S"]
    else:
        seats = list(c.tar_seats) or [None]

    hits: list[Any] = []
    truncated = False
    try:
        for sede in seats:
            total, found = await search(c.number, str(c.year), sede)
            hits.extend(found)
            truncated = truncated or total > 60
    except Exception as exc:
        return Esito(**base, stato=NON_VERIFICABILE,
                     dettaglio=f"Portale della giustizia amministrativa non raggiungibile: {exc}")

    hits = [h for h in hits if str(int(h.numero or 0)) == c.number]
    if c.court == "tar":
        hits = [h for h in hits if not h.sede.upper().startswith(("CONSIGLIO", "C.G.A"))]
    if c.plenaria:
        plen = [h for h in hits if "PLEN" in (h.sezione + h.tipo).upper()]
        hits = plen or hits
    if not hits:
        dove = ("" if c.court != "tar" or c.tar_seats
                else " (sede del TAR non indicata: indica la città, es. TAR Lazio, Roma)")
        stato = DA_CONTROLLARE if truncated or (c.court == "tar" and not c.tar_seats) else NON_TROVATA
        return Esito(**base, stato=stato,
                     dettaglio=f"Nessuna decisione n. {c.number}/{c.year} trovata{dove}")

    def score(h: Any) -> int:
        s = 0
        if c.tipo and h.tipo.lower().startswith(c.tipo[:3]):
            s += 2
        if not c.tipo and h.tipo.lower().startswith("sent"):
            s += 2  # senza indicazione, la citazione è quasi sempre di una sentenza
        sec = _section_of_number(h.sezione)
        if c.section and sec and re.match(r"\d+", c.section) and c.section.split("-")[0] == sec:
            s += 1
        return s

    hits.sort(key=score, reverse=True)
    best = hits[0]
    notes: list[str] = []
    tipi = {h.tipo.lower() for h in hits}
    if len(hits) > 1 and not c.tipo and len(tipi) > 1 and not best.tipo.lower().startswith("sent"):
        notes.append(f"{len(hits)} provvedimenti con questo numero ({', '.join(sorted(tipi))}): "
                     "indica se sentenza o ordinanza")
    if c.tipo and not best.tipo.lower().startswith(c.tipo[:3]):
        notes.append(f"citata come {c.tipo}, ma è una {best.tipo.lower()}")
    sec = _section_of_number(best.sezione)
    if c.section and sec and re.match(r"\d+", c.section) and c.section.split("-")[0] != sec:
        notes.append(f"sezione citata {c.section}, ma la decisione risulta della sez. {sec}")
    if len(c.tar_seats) > 1:
        notes.append(f"sede del TAR non indicata: trovata a {_sede_label(best.sede)}")
    return Esito(**base | {"link": best.document_url or GA_URL},
                 stato=DA_CONTROLLARE if notes else VERIFICATA,
                 dettaglio=f"Esiste: {best.citation} ({_sede_label(best.sede)})",
                 trovata_come=best.ecli or best.citation, note=notes)


# ---------------------------------------------------------------------------
# Orchestrazione
# ---------------------------------------------------------------------------

async def verify_text(
    text: str,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[Esito]:
    """Estrae e verifica tutte le citazioni del testo. ``progress(fatte, totali, ultima)``."""
    global _cass_reachable
    _cass_reachable = None
    text = normalize(text)
    cases = parse_case_citations(text)
    statute_count = sum(1 for c in parse_citations(text, max_citations=10_000) if c.kind == "statute")
    total = len(cases) + statute_count
    done = 0
    results: list[Esito] = []

    def tick(label: str, n: int = 1) -> None:
        nonlocal done
        done += n
        if progress:
            progress(done, total, label)

    if progress:
        progress(0, total, "")

    async def run_case(c: CaseCitation) -> Esito:
        if c.court == "cost":
            e = await verify_cost(c)
        elif c.court == "cass":
            e = await verify_cass(c)
        else:
            e = await verify_ga(c)
        tick(c.raw)
        return e

    async def run_statutes() -> list[Esito]:
        return await verify_statutes(text, on_each=tick)

    case_task = asyncio.gather(*(run_case(c) for c in cases))
    statute_res, case_res = await asyncio.gather(run_statutes(), case_task)
    results.extend(statute_res)
    results.extend(case_res)
    results.sort(key=lambda e: e.posizione)
    if progress:
        progress(total, total, "")
    return results


def summary(results: list[Esito]) -> dict[str, int]:
    out = {VERIFICATA: 0, DA_CONTROLLARE: 0, NON_TROVATA: 0, NON_VERIFICABILE: 0}
    for r in results:
        out[r.stato] += 1
    return out
