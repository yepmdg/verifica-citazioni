"""Verifica citazioni: avvio dell'interfaccia locale o uso da riga di comando.

    python app.py                       apre l'app nel browser
    python app.py atto.docx -o rep.html verifica un file senza interfaccia
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import socket
import sys
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from vercit import fonti, report, ricerca
from vercit.estrai import read_document
from vercit.verifica import summary, verify_text

HERE = Path(__file__).resolve().parent
UI_FILE = HERE / "vercit" / "ui.html"
MAX_UPLOAD = 40 * 1024 * 1024

# Un solo event loop in background per tutte le verifiche.
_loop = asyncio.new_event_loop()
threading.Thread(target=_loop.run_forever, daemon=True).start()

JOBS: dict[str, dict] = {}


def _start_job(text: str, titolo: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    job = {"fatte": 0, "totali": 0, "ultima": "", "finito": False, "errore": None,
           "risultati": [], "titolo": titolo}
    JOBS[job_id] = job

    def progress(done: int, total: int, last: str) -> None:
        job.update(fatte=done, totali=total, ultima=last)

    async def run() -> None:
        try:
            job["risultati"] = await verify_text(text, progress)
        except Exception as exc:  # mostrato all'utente invece di bloccare l'app
            job["errore"] = f"{type(exc).__name__}: {exc}"
        finally:
            job["finito"] = True

    asyncio.run_coroutine_threadsafe(run(), _loop)
    return job_id


class Handler(BaseHTTPRequestHandler):
    server_version = "VerificaCitazioni/1.0"

    def log_message(self, *args) -> None:  # niente rumore nel Terminale
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: object, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self._send(200, UI_FILE.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/api/testo":
            qs = parse_qs(urlsplit(self.path).query)
            try:
                doc = asyncio.run_coroutine_threadsafe(
                    ricerca.testo(qs.get("fonte", [""])[0], qs.get("id", [""])[0]), _loop).result(90)
                self._json(doc)
            except Exception as exc:
                self._json({"errore": f"Testo non disponibile: {exc}"}, 502)
            return
        if path == "/api/fonti":
            self._json(fonti.STATO)
            return
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "stato"]:
            job = JOBS.get(parts[2])
            if not job:
                self._json({"errore": "verifica non trovata"}, 404)
                return
            res = job["risultati"]
            self._json({
                "fatte": job["fatte"], "totali": job["totali"], "ultima": job["ultima"],
                "finito": job["finito"], "errore": job["errore"],
                "riepilogo": summary(res) if job["finito"] else None,
                "righe": report.rows_html(res) if job["finito"] else None,
                "conteggio": len(res),
            })
            return
        if len(parts) == 3 and parts[:2] == ["api", "report"]:
            job_id, _, ext = parts[2].partition(".")
            job = JOBS.get(job_id)
            if not job or not job["finito"]:
                self._json({"errore": "report non disponibile"}, 404)
                return
            nome = Path(job["titolo"]).stem or "testo"
            if ext == "csv":
                body = report.to_csv(job["risultati"]).encode("utf-8")
                ctype = "text/csv; charset=utf-8"
            else:
                body = report.to_html(job["risultati"], job["titolo"]).encode("utf-8")
                ctype, ext = "text/html; charset=utf-8", "html"
            fname = f"verifica_{nome}.{ext}"
            self._send(200, body, ctype, {
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"})
            return
        self._send(404, b"Not found", "text/plain")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD * 1.4:
            self._json({"errore": "File troppo grande (massimo 40 MB)."}, 413)
            return
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"errore": "Richiesta non valida."}, 400)
            return
        if self.path == "/api/avvia":
            try:
                if payload.get("file_b64"):
                    nome = payload.get("nome_file") or "documento"
                    text = read_document(nome, base64.b64decode(payload["file_b64"]))
                    titolo = nome
                else:
                    text = payload.get("testo") or ""
                    titolo = "Testo incollato"
            except Exception as exc:
                self._json({"errore": f"Impossibile leggere il file: {exc}"}, 400)
                return
            if not text.strip():
                self._json({"errore": "Il documento non contiene testo leggibile "
                                      "(se è un PDF scansionato, serve prima l'OCR)."}, 400)
                return
            self._json({"id": _start_job(text, titolo)})
            return
        if self.path == "/api/cerca":
            try:
                res = asyncio.run_coroutine_threadsafe(ricerca.cerca(
                    payload.get("query", ""), list(payload.get("fonti") or []),
                    frase=bool(payload.get("frase")), anno=(payload.get("anno") or "").strip() or None,
                    sezione_cass=payload.get("sezione_cass") or None,
                    sede_ga=payload.get("sede_ga") or None,
                ), _loop).result(120)
                self._json(res)
            except ValueError as exc:
                self._json({"errore": str(exc)}, 400)
            except Exception as exc:
                self._json({"errore": f"Ricerca non riuscita: {exc}"}, 502)
            return
        if self.path == "/api/chiudi":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        self._send(404, b"Not found", "text/plain")


def _free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("Nessuna porta libera")


def serve(open_browser: bool = True) -> None:
    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    asyncio.run_coroutine_threadsafe(fonti.on_startup(), _loop)
    print(f"\nVerifica citazioni è attiva su {url}")
    print("Per chiudere: premi 'Chiudi app' nella pagina, oppure chiudi questa finestra.\n")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("App chiusa.")


def run_cli(path: Path, out: Path | None) -> int:
    text = read_document(path.name, path.read_bytes())
    asyncio.run_coroutine_threadsafe(fonti.on_startup(), _loop).result()

    def progress(done: int, total: int, last: str) -> None:
        print(f"\r  {done}/{total} citazioni verificate", end="", flush=True)

    results = asyncio.run_coroutine_threadsafe(verify_text(text, progress), _loop).result()
    print()
    for e in results:
        print(f"  [{report.LABEL[e.stato]:>16}] {e.citazione}  ->  {e.dettaglio}")
        for n in e.note:
            print(f"  {'':>18}  nota: {n}")
    print("  " + ", ".join(f"{report.LABEL[k]}: {v}" for k, v in summary(results).items()))
    if out:
        out.write_text(report.to_html(results, path.name), encoding="utf-8")
        print(f"  Report salvato in {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Verifica le citazioni di norme e sentenze.")
    ap.add_argument("file", nargs="?", type=Path, help="documento .docx, .pdf o .txt")
    ap.add_argument("-o", "--out", type=Path, help="salva il report HTML")
    ap.add_argument("--no-browser", action="store_true", help="non aprire il browser")
    args = ap.parse_args()
    if args.file:
        return run_cli(args.file, args.out)
    serve(open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
