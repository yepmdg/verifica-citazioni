"""Report scaricabili: HTML autonomo e CSV."""

from __future__ import annotations

import csv
import html
import io
from datetime import datetime

from .verifica import (
    DA_CONTROLLARE,
    NON_TROVATA,
    NON_VERIFICABILE,
    VERIFICATA,
    Esito,
    summary,
)

LABEL = {
    VERIFICATA: "Verificata",
    DA_CONTROLLARE: "Da controllare",
    NON_TROVATA: "Non trovata",
    NON_VERIFICABILE: "Non verificabile",
}

LEGENDA = {
    VERIFICATA: "la fonte ufficiale conferma gli estremi citati.",
    DA_CONTROLLARE: "esiste, ma qualche dettaglio (data, sezione, tipo) non coincide o è ambiguo.",
    NON_TROVATA: "la fonte non contiene la norma o la decisione citata.",
    NON_VERIFICABILE: "fonte non raggiungibile o estremi incompleti: va controllata a mano.",
}

CSS = """
:root{--bg:#fafaf7;--fg:#1d1f24;--muted:#5d6370;--line:#e3e1d8;--card:#fff;
--ok:#1f7a4d;--ok-bg:#e3f4ea;--warn:#8a5a00;--warn-bg:#fdf1d6;--bad:#a12a2a;--bad-bg:#fbe4e2;
--na:#4b5563;--na-bg:#eceef1;--accent:#2f4fb5}
@media (prefers-color-scheme:dark){:root{--bg:#15171b;--fg:#e8e6df;--muted:#a3a8b3;--line:#2c3038;
--card:#1d2026;--ok:#7fd4a6;--ok-bg:#173326;--warn:#f2c46b;--warn-bg:#3a2d10;--bad:#f39a93;
--bad-bg:#3d1b1a;--na:#c2c7d0;--na-bg:#2a2e35;--accent:#8fa6ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:28px 16px 60px}
h1{font:600 26px/1.2 Georgia,"Times New Roman",serif;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 22px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:0 0 18px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.tile b{display:block;font-size:26px;line-height:1.1}
.tile span{color:var(--muted);font-size:13px}
.t-verificata b{color:var(--ok)}.t-da_controllare b{color:var(--warn)}
.t-non_trovata b{color:var(--bad)}.t-non_verificabile b{color:var(--na)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line)}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:var(--bg)}
tr:last-child td{border-bottom:0}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.p-verificata{color:var(--ok);background:var(--ok-bg)}.p-da_controllare{color:var(--warn);background:var(--warn-bg)}
.p-non_trovata{color:var(--bad);background:var(--bad-bg)}.p-non_verificabile{color:var(--na);background:var(--na-bg)}
.cit{font-weight:600}.tipo{color:var(--muted);font-size:13px}
.note{margin:4px 0 0;padding-left:18px;color:var(--warn);font-size:13px}
a{color:var(--accent)}
.legenda{color:var(--muted);font-size:13px;margin:18px 0 0}
.legenda p{margin:2px 0}
@media (max-width:700px){thead{display:none}table,tbody,tr,td{display:block;width:100%}
tr{border-bottom:1px solid var(--line)}td{border:0;padding:6px 12px}tr td:first-child{padding-top:12px}}
"""


def _row_html(e: Esito) -> str:
    esc = html.escape
    notes = "".join(f"<li>{esc(n)}</li>" for n in e.note)
    notes_html = f"<ul class='note'>{notes}</ul>" if notes else ""
    link = (f"<a href='{esc(e.link)}' target='_blank' rel='noopener'>{esc(e.fonte)}</a>"
            if e.link else esc(e.fonte))
    return (
        f"<tr data-stato='{e.stato}'>"
        f"<td><span class='pill p-{e.stato}'>{LABEL[e.stato]}</span></td>"
        f"<td><div class='cit'>{esc(e.citazione)}</div><div class='tipo'>{esc(e.tipo)}</div></td>"
        f"<td>{esc(e.dettaglio)}{notes_html}</td>"
        f"<td>{link}</td></tr>"
    )


def rows_html(results: list[Esito]) -> str:
    return "".join(_row_html(e) for e in results)


def tiles_html(results: list[Esito]) -> str:
    s = summary(results)
    return "".join(
        f"<div class='tile t-{k}'><b>{v}</b><span>{LABEL[k]}</span></div>" for k, v in s.items()
    )


def legend_html() -> str:
    return "".join(f"<p><b>{LABEL[k]}</b>: {html.escape(v)}</p>" for k, v in LEGENDA.items())


def to_html(results: list[Esito], titolo: str) -> str:
    when = datetime.now().strftime("%d/%m/%Y %H:%M")
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Verifica citazioni</title><style>{CSS}</style></head><body><div class="wrap">
<h1>Verifica citazioni</h1>
<p class="sub">{html.escape(titolo)} | {len(results)} citazioni | {when}</p>
<div class="tiles">{tiles_html(results)}</div>
<table><thead><tr><th>Esito</th><th>Citazione</th><th>Risultato</th><th>Fonte</th></tr></thead>
<tbody>{rows_html(results)}</tbody></table>
<div class="legenda">{legend_html()}
<p>Fonti pubbliche ufficiali: Normattiva, Corte costituzionale (open data), Corte di cassazione
(SentenzeWeb), Giustizia amministrativa. Il controllo è automatico e non sostituisce la lettura
del provvedimento.</p></div>
</div></body></html>"""


def to_csv(results: list[Esito]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["esito", "tipo", "citazione", "risultato", "note", "trovata_come", "fonte", "link"])
    for e in results:
        w.writerow([LABEL[e.stato], e.tipo, e.citazione, e.dettaglio, " | ".join(e.note),
                    e.trovata_come or "", e.fonte, e.link or ""])
    return "﻿" + buf.getvalue()  # BOM: Excel apre correttamente gli accenti
