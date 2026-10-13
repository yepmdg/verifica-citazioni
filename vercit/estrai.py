"""Lettura dei documenti ed estrazione delle citazioni giurisprudenziali.

Le citazioni normative (art. 2043 c.c., art. 5 l. 241/1990, ECLI) sono estratte da
it_eli_mcp.verify.parse_citations. Questo modulo aggiunge le sentenze citate per
estremi: Cassazione, Corte costituzionale, Consiglio di Stato, C.G.A.R.S. e TAR.
"""

from __future__ import annotations

import io
import logging
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

logging.getLogger("pypdf").setLevel(logging.ERROR)

# ---------------------------------------------------------------------------
# Lettura file
# ---------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DOCX_PARTS = ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")


def _docx_text(data: bytes) -> str:
    """Testo del corpo, delle note a piè di pagina e delle note di chiusura."""
    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        for part in _DOCX_PARTS:
            if part not in names:
                continue
            root = etree.fromstring(z.read(part))
            for p in root.iter(f"{_W}p"):
                chunks = []
                for node in p.iter(f"{_W}t", f"{_W}tab", f"{_W}br"):
                    chunks.append(node.text or "" if node.tag == f"{_W}t" else " ")
                line = "".join(chunks).strip()
                if line:
                    out.append(line)
    return "\n".join(out)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ValueError("PDF non leggibile (danneggiato o protetto da password).") from exc
    # Nei PDF un a capo singolo è quasi sempre l'andata a capo della riga, non la fine
    # del paragrafo: si ricompongono le righe perché le citazioni non vengano spezzate.
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return re.sub(r"[ \t]*\n(?!\s*\n)[ \t]*", " ", text)


# Formati convertiti con textutil, incluso in macOS.
TEXTUTIL_EXT = (".doc", ".rtf", ".odt", ".html", ".htm", ".webarchive")
SUPPORTED = (".docx", ".pdf", ".txt", ".md", *TEXTUTIL_EXT)


def _textutil_text(data: bytes, ext: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"documento{ext}"
        src.write_bytes(data)
        try:
            res = subprocess.run(
                ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(src)],
                capture_output=True, timeout=120, check=True,
            )
        except FileNotFoundError as exc:
            raise ValueError(f"Il formato {ext} si apre solo su macOS: salvalo come .docx o .pdf.") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"Impossibile convertire il file {ext}: salvalo come .docx o .pdf.") from exc
    return res.stdout.decode("utf-8", errors="replace")


def read_document(name: str, data: bytes) -> str:
    """Testo di un documento Word (.docx/.doc), PDF, RTF, ODT o di testo."""
    ext = Path(name).suffix.lower()
    if ext == ".docx":
        return _docx_text(data)
    if ext == ".pdf":
        return _pdf_text(data)
    if ext in TEXTUTIL_EXT:
        return _textutil_text(data, ext)
    if ext in (".txt", ".md", ".text", ""):
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
    if ext == ".pages":
        raise ValueError("File Pages: esportalo come Word o PDF (Archivio > Esporta) e riprova.")
    raise ValueError(f"Formato {ext} non supportato. Usa Word (.docx/.doc), PDF, RTF, ODT o testo.")


def normalize(text: str) -> str:
    """Spazi uniformi e parole spezzate a fine riga (tipico dei PDF) ricomposte."""
    text = text.replace(" ", " ").replace("’", "'")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return text


# ---------------------------------------------------------------------------
# Citazioni giurisprudenziali
# ---------------------------------------------------------------------------

MONTHS = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
}
_MONTHS_ALT = "|".join(MONTHS)

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}

# Regione -> sedi TAR (sede principale prima). Usato quando la citazione non indica la città.
TAR_REGIONS: dict[str, list[str]] = {
    "abruzzo": ["L'Aquila", "Pescara"], "basilicata": ["Potenza"],
    "calabria": ["Catanzaro", "Reggio Calabria"], "campania": ["Napoli", "Salerno"],
    "emilia-romagna": ["Bologna", "Parma"], "emilia romagna": ["Bologna", "Parma"],
    "emilia": ["Bologna", "Parma"], "friuli-venezia giulia": ["Trieste"],
    "friuli venezia giulia": ["Trieste"], "friuli": ["Trieste"], "lazio": ["Roma", "Latina"],
    "liguria": ["Genova"], "lombardia": ["Milano", "Brescia"], "marche": ["Ancona"],
    "molise": ["Campobasso"], "piemonte": ["Torino"], "puglia": ["Bari", "Lecce"],
    "sardegna": ["Cagliari"], "sicilia": ["Palermo", "Catania"], "toscana": ["Firenze"],
    "trentino-alto adige": ["Trento", "Bolzano"], "trentino alto adige": ["Trento", "Bolzano"],
    "trentino": ["Trento"], "alto adige": ["Bolzano"], "umbria": ["Perugia"],
    "valle d'aosta": ["Aosta"], "veneto": ["Venezia"],
}
TAR_CITIES = sorted(
    {c for seats in TAR_REGIONS.values() for c in seats} | {"Reggio Calabria"},
    key=len, reverse=True,
)

# Ancore: l'organo giudicante. L'ordine conta: le forme più lunghe prima.
_COURT_RE = re.compile(
    r"""
    (?<![\w.])
    (?:
        (?P<cost>corte\s+cost(?:ituzionale|\.)?|c\.\s*cost\.)
      | (?P<cass>cass(?:azione)?\.?(?:\s+(?:civ(?:ile|\.)?|pen(?:ale|\.)?|lav\.?))?
          |corte\s+(?:suprema\s+)?di\s+cassazione)
      | (?P<cgars>c\.\s*g\.\s*a\.(?:\s*r\.\s*s\.)?|cgars|consiglio\s+di\s+giustizia\s+amministrativa
          (?:\s+per\s+la\s+regione\s+siciliana)?)
      | (?P<cds>cons(?:iglio|\.)?\s*(?:di\s+)?st(?:ato|\.)|c\.\s*d\.\s*s\.|cds
          |ad(?:unanza|\.)\s*plen(?:aria|\.)?)
      | (?P<tar>t\.\s*a\.\s*r\.?|tar\b|tribunale\s+amministrativo\s+regionale)
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)

# "n. 1234/2021", "n. 1234 del 2021", "n.1234", "nn. 12 e 13/2020"
_NUM_RE = re.compile(
    r"\bn(?:n|um)?\.?\s*(?:ro\.?\s*)?(\d{1,6})(?:\s*/\s*(\d{4})|\s+del(?:l'anno)?\s+(\d{4}))?",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    rf"\b(\d{{1,2}})°?\s*(?:(?P<mname>{_MONTHS_ALT})\s+|[./-](?P<mnum>\d{{1,2}})[./-])(\d{{4}}|\d{{2}})\b",
    re.IGNORECASE,
)
_SECTION_RE = re.compile(
    r"\bs(?:ez(?:ione|\.)?|s\.)\s*(?P<sez>un(?:ite|\.)?|u\.|lav(?:oro|\.)?|trib(?:utaria|\.)?"
    r"|feriale|[ivx]+(?:\s*-\s*\d+|\s+bis|\s+ter)?\b|\d+(?:\s*-\s*\d+)?(?:\s*bis|\s*ter)?)"
    r"|\bs\.\s*u\.|\bss\.\s*uu\.",
    re.IGNORECASE,
)
_TIPO_RE = re.compile(
    r"\b(sent(?:enza|\.)?|ord(?:inanza|\.)?|decr(?:eto|\.)?|parere)\b", re.IGNORECASE
)
_CHAMBER_RE = re.compile(r"\b(civ(?:ile|\.)?|pen(?:ale|\.)?|lav\.?)", re.IGNORECASE)

# Il segmento di una citazione termina al prossimo organo, a ";" o a fine riga.
_SEGMENT_MAX = 220
_SEGMENT_STOP = re.compile(r"[;\n]|\)\s*[.,;]?\s*[A-Z]|\b(?:e|nonché|ma|cfr\.|v\.)\s+(?=[A-Z])")


@dataclass
class CaseCitation:
    raw: str
    court: str                 # cass | cost | cds | cgars | tar
    number: str
    year: int | None
    chamber: str | None = None   # civ | pen (solo Cassazione)
    section: str | None = None   # "3", "lav", "trib", "un", ...
    tipo: str | None = None      # sentenza | ordinanza | decreto | parere
    date: tuple[int, int, int] | None = None  # (anno, mese, giorno)
    tar_seats: list[str] = field(default_factory=list)
    plenaria: bool = False
    position: int = 0


def _norm_section(raw: str) -> str:
    s = raw.lower().replace(" ", "").rstrip(".")
    if s.startswith(("un", "u", "s.u", "ss.uu")) or s in ("s.u", "ss.uu"):
        return "un"
    if s.startswith("lav"):
        return "lav"
    if s.startswith("trib"):
        return "trib"
    if s.startswith("feriale"):
        return "feriale"
    m = re.match(r"([ivx]+|\d+)(.*)", s)
    if not m:
        return s
    head, tail = m.groups()
    num = _ROMAN.get(head, None) if not head.isdigit() else int(head)
    return f"{num}{tail}" if num else s


def _parse_date(m: re.Match[str]) -> tuple[int, int, int] | None:
    day = int(m.group(1))
    month = MONTHS[m.group("mname").lower()] if m.group("mname") else int(m.group("mnum"))
    year_s = m.group(4)
    year = int(year_s) if len(year_s) == 4 else (2000 + int(year_s) if int(year_s) < 50 else 1900 + int(year_s))
    if 1 <= day <= 31 and 1 <= month <= 12 and 1940 <= year <= 2100:
        return (year, month, day)
    return None


def _tar_seats(segment: str) -> list[str]:
    head = segment[:90]
    for city in TAR_CITIES:
        if re.search(rf"(?<!\w){re.escape(city)}(?!\w)", head, re.IGNORECASE):
            return [city]
    low = head.lower()
    for region in sorted(TAR_REGIONS, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(region)}(?!\w)", low):
            return list(TAR_REGIONS[region])
    return []


def _court_key(m: re.Match[str]) -> str:
    return next(k for k in ("cost", "cass", "cgars", "cds", "tar") if m.group(k))


def parse_case_citations(text: str) -> list[CaseCitation]:
    """Estrae le sentenze citate per estremi (organo + numero + anno)."""
    anchors = list(_COURT_RE.finditer(text))
    found: list[CaseCitation] = []
    seen: set[tuple[object, ...]] = set()

    for i, m in enumerate(anchors):
        court = _court_key(m)
        end_limit = anchors[i + 1].start() if i + 1 < len(anchors) else len(text)
        seg = text[m.end():min(end_limit, m.end() + _SEGMENT_MAX)]
        stop = _SEGMENT_STOP.search(seg)
        if stop:
            seg = seg[:stop.start()]

        anchor_txt = m.group(0)
        chamber = None
        if court == "cass":
            ch = _CHAMBER_RE.search(anchor_txt) or _CHAMBER_RE.match(seg.lstrip(" ,"))
            if ch:
                c = ch.group(1).lower()
                chamber = "pen" if c.startswith("pen") else "civ"
        section = None
        sm = _SECTION_RE.search(seg)
        if sm:
            section = _norm_section(sm.group("sez") or sm.group(0))
        if court == "cass" and re.search(r"\blav\b", anchor_txt, re.IGNORECASE):
            section = section or "lav"
        tm = _TIPO_RE.search(seg)
        tipo = None
        if tm:
            t = tm.group(1).lower()
            tipo = {"s": "sentenza", "o": "ordinanza", "d": "decreto", "p": "parere"}[t[0]]
        date = None
        dm = _DATE_RE.search(seg)
        if dm:
            date = _parse_date(dm)
        seats = _tar_seats(seg) if court == "tar" else []
        plenaria = court == "cds" and bool(re.match(r"ad", anchor_txt, re.IGNORECASE))
        plenaria = plenaria or (court == "cds" and bool(re.search(r"ad(?:unanza|\.)\s*plen", seg, re.IGNORECASE)))

        for nm in _NUM_RE.finditer(seg):
            # Un numero preceduto da "r.g." o "ric." è il ruolo, non la decisione.
            before = seg[max(0, nm.start() - 8):nm.start()].lower()
            if re.search(r"r\.\s*g\.?\s*$|ric\.?\s*$|reg\.?\s*$", before):
                continue
            number = str(int(nm.group(1)))
            year_s = nm.group(2) or nm.group(3)
            year = int(year_s) if year_s else (date[0] if date else None)
            if year is None:
                # "Cass. 12345/2020" senza "n.": cercato sotto.
                pass
            raw_end = m.end() + nm.end()
            raw = re.sub(r"\s+", " ", text[m.start():raw_end]).strip()
            key = (court, chamber, number, year)
            if key in seen:
                continue
            seen.add(key)
            found.append(CaseCitation(
                raw=raw, court=court, number=number, year=year, chamber=chamber,
                section=section, tipo=tipo, date=date, tar_seats=seats,
                plenaria=plenaria, position=m.start(),
            ))

        # Forma breve senza "n.": "Cass. 12345/2020", "Corte cost. 242/2019"
        if not _NUM_RE.search(seg):
            short = re.search(r"(?<![\w/.])(\d{1,6})\s*/\s*(\d{4})\b", seg)
            if short and not _DATE_RE.search(seg[:short.end()]):
                number, year = str(int(short.group(1))), int(short.group(2))
                key = (court, chamber, number, year)
                if key not in seen:
                    seen.add(key)
                    raw = re.sub(r"\s+", " ", text[m.start():m.end() + short.end()]).strip()
                    found.append(CaseCitation(
                        raw=raw, court=court, number=number, year=year, chamber=chamber,
                        section=section, tipo=tipo, date=date, tar_seats=seats,
                        plenaria=plenaria, position=m.start(),
                    ))
    return found
