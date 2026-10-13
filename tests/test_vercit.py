"""Test offline: estrazione, lettura file e logica di verifica con risposte simulate."""

import asyncio
import io
import shutil
import subprocess
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from vercit import verifica as v
from vercit.estrai import normalize, parse_case_citations, read_document

SAMPLE = (
    "Cass. civ., sez. III, 12 marzo 2021, n. 6789; Cass., Sez. Un., 11 novembre 2008, n. 26972; "
    "Cass. pen., Sez. VI, n. 19000/2018; Cass. lav. n. 1234 del 2020.\n"
    "Corte cost., sent. n. 242/2019. Cons. Stato, sez. IV, 1 luglio 2026, n. 5268; "
    "Ad. Plen., n. 3/2020; TAR Lazio, Roma, sez. I, n. 2695/2021; T.A.R. Lombardia, n. 456/2020; "
    "C.G.A.R.S., n. 12/2021; Cass. 12345/2019."
)


def _by_number(cites):
    return {c.number: c for c in cites}


def test_case_extraction():
    c = _by_number(parse_case_citations(normalize(SAMPLE)))
    assert (c["6789"].court, c["6789"].chamber, c["6789"].section, c["6789"].year) == ("cass", "civ", "3", 2021)
    assert c["6789"].date == (2021, 3, 12)
    assert c["26972"].section == "un"
    assert (c["19000"].chamber, c["19000"].section, c["19000"].year) == ("pen", "6", 2018)
    assert (c["1234"].section, c["1234"].year) == ("lav", 2020)
    assert (c["242"].court, c["242"].tipo, c["242"].year) == ("cost", "sentenza", 2019)
    assert (c["5268"].court, c["5268"].section) == ("cds", "4")
    assert c["3"].plenaria
    assert c["2695"].tar_seats == ["Roma"]
    assert c["456"].tar_seats == ["Milano", "Brescia"]
    assert c["12"].court == "cgars"
    assert (c["12345"].court, c["12345"].year) == ("cass", 2019)


def test_ruolo_number_ignored():
    cites = parse_case_citations("Cons. Stato, sez. V, n. 100/2020, r.g. n. 5555/2019")
    assert [x.number for x in cites] == ["100"]


def _docx_bytes(body: str, footnote: str) -> bytes:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   f'<w:document {w}><w:body><w:p><w:r><w:t>{body}</w:t></w:r></w:p></w:body></w:document>')
        z.writestr("word/footnotes.xml",
                   f'<w:footnotes {w}><w:footnote><w:p><w:r><w:t>{footnote}</w:t></w:r></w:p></w:footnote></w:footnotes>')
    return buf.getvalue()


def test_docx_reads_footnotes():
    text = read_document("atto.docx", _docx_bytes("Ai sensi dell'art. 2043 c.c.", "Cass. n. 6789/2021"))
    assert "art. 2043 c.c." in text and "Cass. n. 6789/2021" in text


@pytest.mark.skipif(not shutil.which("textutil"), reason="solo macOS")
def test_rtf_and_doc_via_textutil(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("Corte cost., sent. n. 242/2019", encoding="utf-8")
    for fmt in ("rtf", "doc"):
        subprocess.run(["textutil", "-convert", fmt, str(src), "-output", str(tmp_path / f"a.{fmt}")], check=True)
        assert "n. 242/2019" in read_document(f"a.{fmt}", (tmp_path / f"a.{fmt}").read_bytes())


def test_unsupported_format():
    with pytest.raises(ValueError):
        read_document("a.xyz", b"abc")


# --- Cassazione (risposte simulate) ---

def _cass_doc(**kw):
    base = {"id": "snciv2021306789O", "kind": "snciv", "numdec": "6789", "anno": "2021",
            "tipoprov": "Ordinanza", "szdec": "0", "ssz": "3", "datdec": "20210115", "datdep": "20210312"}
    return base | kw


def _cite(raw):
    return parse_case_citations(raw)[0]


def _run(coro):
    v._cass_reachable = None
    return asyncio.run(coro)


def test_cass_verified():
    async def q(_q, _t):
        return [_cass_doc()]
    e = _run(v.verify_cass(_cite("Cass. civ., sez. III, 12 marzo 2021, n. 6789"), q))
    assert e.stato == v.VERIFICATA, e


def test_cass_wrong_section_and_date():
    async def q(_q, _t):
        return [_cass_doc()]
    e = _run(v.verify_cass(_cite("Cass. civ., sez. II, 1 aprile 2021, n. 6789"), q))
    assert e.stato == v.DA_CONTROLLARE
    assert any("sezione" in n for n in e.note) and any("data citata" in n for n in e.note)


def test_cass_not_found():
    async def q(_q, _t):
        return []
    assert _run(v.verify_cass(_cite("Cass. n. 999999/2021"), q)).stato == v.NON_TROVATA


def test_cass_unreachable():
    async def q(_q, _t):
        raise httpx.ConnectTimeout("timeout")
    assert _run(v.verify_cass(_cite("Cass. n. 6789/2021"), q)).stato == v.NON_VERIFICABILE


def test_cass_query_filters_chamber():
    seen = []

    async def q(query, _t):
        seen.append(query)
        return [_cass_doc(kind="snpen")]
    _run(v.verify_cass(_cite("Cass. pen., Sez. VI, n. 19000/2018"), q))
    assert seen == ["numdec:19000 AND anno:2018 AND kind:snpen"]


# --- Giustizia amministrativa (risposte simulate) ---

def _hit(**kw):
    base = dict(tipo="SENTENZA", sede="TAR ROMA", sezione="SEZIONE 1", numero="2695", anno="2021",
                ecli="ECLI:IT:TARLAZ:2021:2695SENT", citation="T.A.R. Roma, sez. 1, n. 2695/2021",
                document_url="https://mdp.giustizia-amministrativa.it/visualizza/?x")
    return SimpleNamespace(**(base | kw))


def test_ga_prefers_sentenza_without_noise():
    async def s(_n, _a, sede):
        assert sede == "Roma"
        return 3, [_hit(tipo="ORDINANZA CAUTELARE"), _hit(), _hit(tipo="DECRETO DECISORIO")]
    e = asyncio.run(v.verify_ga(_cite("TAR Lazio, Roma, sez. I, n. 2695/2021"), s))
    assert e.stato == v.VERIFICATA and e.link.startswith("https://mdp."), e


def test_ga_region_only_searches_all_seats():
    sedi = []

    async def s(_n, _a, sede):
        sedi.append(sede)
        return (1, [_hit(sede="TAR MILANO", numero="456", anno="2020")]) if sede == "Milano" else (0, [])
    e = asyncio.run(v.verify_ga(_cite("T.A.R. Lombardia, n. 456/2020"), s))
    assert sedi == ["Milano", "Brescia"]
    assert e.stato == v.DA_CONTROLLARE and any("sede del TAR" in n for n in e.note)


def test_ga_not_found():
    async def s(_n, _a, _sede):
        return 0, []
    e = asyncio.run(v.verify_ga(_cite("Cons. Stato, sez. IV, n. 99999/2021"), s))
    assert e.stato == v.NON_TROVATA


def test_same_citations_from_every_format():
    from pathlib import Path

    from it_eli_mcp.verify import parse_citations
    base = Path(__file__).parent.parent / "esempi"
    counts = set()
    for name in ("atto_di_prova.txt", "atto_di_prova.docx", "atto_di_prova.pdf"):
        t = normalize(read_document(name, (base / name).read_bytes()))
        counts.add((len(parse_case_citations(t)),
                    sum(1 for c in parse_citations(t, 999) if c.kind == "statute")))
    assert counts == {(11, 5)}
