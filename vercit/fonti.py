"""Stato e aggiornamento delle fonti, eseguiti all'apertura dell'app.

- Normattiva, Cassazione e Giustizia amministrativa sono interrogate in tempo reale a
  ogni verifica: sono sempre aggiornate. All'apertura si svuota solo la cache locale
  di Normattiva, così ogni sessione parte da testi appena scaricati.
- La Corte costituzionale usa un archivio locale (open data ufficiali della Corte).
  All'apertura, se ha più di AGE_DAYS giorni, viene ricostruito in background dagli
  open data e sostituito in modo atomico; nel frattempo resta usabile quello vecchio.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from it_eli_mcp.cache import HttpCache
from it_eli_mcp.caselaw import corpus, db, ingest
from it_eli_mcp.cassazione import client as cass

AGE_DAYS = 7

PROBES = {
    "normattiva": ("Normattiva", "https://www.normattiva.it/"),
    "cost": ("Corte costituzionale", "https://dati.cortecostituzionale.it/"),
    "cass": ("Cassazione (SentenzeWeb)", cass.BASE_URL + "?q=anno:2024&rows=0&wt=json"),
    "ga": ("Giustizia amministrativa", "https://www.giustizia-amministrativa.it/web/guest/dcsnprr"),
}

STATO: dict[str, Any] = {
    "fonti": {k: {"nome": v[0], "ok": None} for k, v in PROBES.items()},
    "archivio_cost": {"aggiornato_al": None, "ultima": None, "in_corso": False, "messaggio": ""},
}


def _index_info(path: Path) -> tuple[datetime | None, str | None]:
    """(data di costruzione, ultima decisione presente) dell'archivio locale."""
    if not path.exists() or path.stat().st_size == 0:
        return None, None
    try:
        conn = db.connect(path, must_exist=True)
    except Exception:
        return None, None
    try:
        built = db.get_meta(conn, "ingested_at")
        row = conn.execute(
            "SELECT citation, data_deposito FROM decisions "
            "ORDER BY CAST(anno AS INTEGER) DESC, CAST(numero AS INTEGER) DESC LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        return None, None
    finally:
        conn.close()
    when = None
    if built:
        try:
            when = datetime.fromisoformat(built)
        except ValueError:
            when = None
    last = f"{row[0]} (dep. {row[1]})" if row else None
    return when, last


def _set_archive_state(path: Path, messaggio: str = "") -> None:
    when, last = _index_info(path)
    a = STATO["archivio_cost"]
    a["aggiornato_al"] = when.astimezone().strftime("%d/%m/%Y") if when else None
    a["ultima"] = last
    a["messaggio"] = messaggio


def last_cost_year() -> int | None:
    """Anno più recente presente nell'archivio locale (per non dare per inesistenti
    decisioni uscite dopo l'ultimo aggiornamento)."""
    path = db.resolve_db_path()
    if not path.exists():
        return None
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("SELECT MAX(CAST(anno AS INTEGER)) FROM decisions").fetchone()
        return int(row[0]) if row and row[0] else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


async def _probe(key: str, url: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=8.0),
                                     follow_redirects=True,
                                     headers={"User-Agent": "verifica-citazioni/1.0"}) as c:
            r = await c.get(url)
            STATO["fonti"][key]["ok"] = r.status_code < 500
    except Exception:
        STATO["fonti"][key]["ok"] = False


def _rebuild(target: Path) -> None:
    """Ricostruisce l'archivio dagli open data della Corte in un file temporaneo,
    poi lo sostituisce all'archivio in uso con un'operazione atomica."""
    tmp = target.with_suffix(".rebuild")
    tmp.unlink(missing_ok=True)
    ingest.build_index(tmp, list(ingest.DUMP_URLS), progress=False)
    corpus._stamp_provenance(tmp, "local-build (Corte Costituzionale open data)")
    os.replace(tmp, target)


async def refresh_cost_archive(force: bool = False) -> None:
    a = STATO["archivio_cost"]
    if a["in_corso"]:
        return
    target = db.resolve_db_path()
    a["in_corso"] = True
    try:
        when, _ = _index_info(target)
        age = (datetime.now(UTC) - when).days if when else None
        if age is None:
            a["messaggio"] = ("Primo scaricamento dell'archivio della Corte costituzionale "
                              "dagli open data (circa un minuto)...")
            target.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(_rebuild, target)
            _set_archive_state(target, "Archivio scaricato ora.")
        elif force or age > AGE_DAYS:
            a["messaggio"] = "Aggiornamento dell'archivio dagli open data della Corte..."
            await asyncio.to_thread(_rebuild, target)
            _set_archive_state(target, "Archivio aggiornato ora.")
        else:
            _set_archive_state(target, "")
    except Exception as exc:
        _set_archive_state(target, f"Aggiornamento non riuscito ({type(exc).__name__}): "
                                   "si usa l'archivio già presente.")
    finally:
        a["in_corso"] = False


def clear_normattiva_cache() -> None:
    try:
        cache = HttpCache()
        cache._cache.clear()
        cache.close()
    except Exception:
        pass


async def on_startup() -> None:
    """Da chiamare all'apertura: controlla le fonti e aggiorna ciò che serve."""
    try:
        clear_normattiva_cache()
        _set_archive_state(db.resolve_db_path())
        await asyncio.gather(*(_probe(k, v[1]) for k, v in PROBES.items()))
        await refresh_cost_archive()
    except Exception as exc:  # non deve mai impedire l'uso dell'app
        print(f"Avviso: controllo delle fonti non completato ({type(exc).__name__}: {exc})", flush=True)
