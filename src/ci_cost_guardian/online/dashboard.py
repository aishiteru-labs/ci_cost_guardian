"""Server-rendered, script-free dashboard. All remote fields are text."""

from datetime import UTC, datetime
from html import escape

from ..i18n import tr
from ..ledger import summary

STYLE = """
:root{color-scheme:dark;font:16px/1.6 system-ui;background:#10141d;color:#e1e7f2}
body{max-width:1000px;margin:auto;padding:4vw}header,form,.row{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}
a,summary{color:#8fd7ff}h1{font-size:clamp(2rem,6vw,3.3rem);letter-spacing:-.045em;margin:.4em 0}h2{font-size:1.2rem}
article,form{background:#191f2d;border:1px solid #374154;border-radius:14px;padding:1.2rem;margin:1rem 0}
strong,b{color:#ffcc80}small{color:#b6c2db}input,button,.cta{font:inherit;padding:.6rem 1rem;border:1px solid #62728e;border-radius:8px}
button,.cta{cursor:pointer;background:#ffcc80;color:#121622;text-decoration:none;font-weight:650}
pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#cfd9e7}summary{cursor:pointer}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:1em}
.grid div{display:grid}b{font:600 1.35rem monospace}table{width:100%;text-align:left}th{color:#8fd7ff}
"""


def value(x):
    return "—" if x is None else escape(str(x))


def card(job):
    report = job["report"]
    header = (
        '<article><div class="row"><h2>'
        + value(job["repository"])
        + "</h2><small>"
        + value(job["state"])
        + " · "
        + datetime.fromtimestamp(job["created"], UTC).strftime("%Y-%m-%d %H:%M UTC")
        + "</small></div>"
    )
    if not report:
        return header + "</article>"
    metrics = [
        (tr("Minutes", "Minutos"), "observed_minutes"),
        (tr("30 days · USD", "30 dias · USD"), "prediction"),
        ("Billing · USD", "billed_amount"),
        ("MAPE %", "mape"),
        (tr("Confidence", "Confiança"), "confidence"),
    ]
    grid = ""
    for title, key in metrics:
        v = report.get(key)
        if v is not None and key != "confidence":
            from decimal import Decimal

            v = f"{Decimal(v):.4f}"
        grid += "<div><small>" + title + "</small><b>" + value(v) + "</b></div>"
    daily = "".join(
        "<tr>"
        + "".join(
            "<td>" + value(row[k]) + "</td>" for k in ("date", "minutes", "estimate", "net_amount")
        )
        + "</tr>"
        for row in report["daily"]
    )
    analysis = report["analysis"]
    static = (
        value(analysis.get("workflows"))
        + " workflows · "
        + value(analysis.get("errors"))
        + tr(" errors", " erros")
        + " · "
        + value(analysis.get("findings", analysis.get("status")))
    )
    return (
        header
        + '<div class="grid">'
        + grid
        + "</div><p>"
        + static
        + "</p><pre>"
        + escape("\n".join(summary(report)))
        + "</pre><details><summary>"
        + tr("Daily compute", "Computação diária")
        + "</summary><table><tr><th>UTC</th><th>Min</th><th>"
        + tr("Estimate", "Estimativa")
        + "</th><th>Billing</th></tr>"
        + daily
        + "</table></details></article>"
    )


def page(lang, jobs=None):
    content = (
        "<h1>"
        + tr("Workflow costs", "Custos de workflows")
        + "</h1><p>"
        + tr(
            "Read-only · 30 complete UTC days. Missing prices stay unknown.",
            "Somente leitura · 30 dias UTC completos. Preços ausentes ficam indisponíveis.",
        )
        + "</p>"
    )
    if jobs is None:
        content += (
            '<a class="cta" href="/login">' + tr("Connect GitHub", "Conectar GitHub") + "</a>"
        )
    else:
        content += (
            '<form action="/collect" method="post"><label>'
            + tr("Repository", "Repositório")
            + ' <input name="repo" required placeholder="owner/repo" maxlength="257"></label><button>'
            + tr("Collect", "Coletar")
            + "</button></form>"
        )
        content += (
            '<div class="row"><a href="/?lang='
            + lang
            + '">'
            + tr("Refresh", "Atualizar")
            + '</a><a href="/api/reports">JSON</a></div>'
        )
        content += "".join(card(j) for j in jobs)
        content += (
            '<form action="/logout" method="post"><button>'
            + tr("Sign out", "Sair")
            + "</button></form>"
        )
    return (
        '<!doctype html><html lang="'
        + lang
        + '"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CI Cost Guardian</title><style>'
        + STYLE
        + '</style><body><header><strong>CI Cost Guardian / 4.0</strong><nav><a href="/?lang=en">EN</a> · <a href="/?lang=pt-BR">PT-BR</a></nav></header>'
        + content
        + "</body></html>"
    )
