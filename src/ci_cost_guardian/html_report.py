"""Self-contained, progressively enhanced report with a hash-restricted script."""

from base64 import b64encode
from collections import Counter, defaultdict
from hashlib import sha256
from html import escape

from . import __version__
from .i18n import tr
from .models import AnalysisReport, Finding

_CSS = """
:root{color-scheme:dark;--gold:#e0af68;--blue:#7dcfff;--green:#9ece6a;--muted:#b2bdd5}
*{box-sizing:border-box}body{margin:auto;padding:32px 5%;max-width:1120px;background:#0f111a;color:#e4e8f5;font:1rem/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
header{border-top:3px solid var(--gold);padding-top:18px}header div,.tags,nav{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:clamp(1.6rem,4vw,2.5rem);margin:0;letter-spacing:-.04em}small,footer,.muted{color:var(--muted)}
header b{margin-left:auto;color:var(--green)}h2,summary{color:var(--blue);font:600 1rem/1.6 monospace}
h2{margin-top:2em}h3{margin:12px 0;font-size:1.18rem}h4{margin-bottom:0;color:var(--gold)}
.tags strong{color:var(--gold)}.tags span,nav,article,.error{background:#161926;border:1px solid #33394c;border-radius:10px;padding:6px 12px}
.tags{margin:12px 0}.error,[data-severity=high] strong{color:#ff999a}article,nav{padding:18px;margin:12px 0}
article{border-left:3px solid var(--blue)}article[data-severity=medium]{border-left-color:var(--gold)}article[data-severity=high]{border-left-color:#ff999a}
pre{background:#0f111a;overflow:auto;border-radius:6px;padding:12px;line-height:1.65}pre span{color:var(--blue);user-select:none}
button,input,select{padding:8px 12px;border:1px solid #65718a;background:#0f111a;border-radius:6px;font:inherit;color:inherit;max-width:100%}
button,summary{cursor:pointer}button[aria-pressed=true]{background:var(--gold);color:#0f111a}input{flex:1;min-width:10ch}
:focus-visible{outline:3px solid var(--blue);outline-offset:3px}footer{padding:22px 0}ol,ul{margin-top:4px}[hidden]{display:none!important}
"""
_JS = """
const nav=document.querySelector('nav'), search=nav.querySelector('input'), rule=nav.querySelector('select');
let severity='';
function filter(){
  let count=0;
  for(const group of document.querySelectorAll('main section')){
    let visible=false;
    for(const card of group.querySelectorAll('article')){
      card.hidden = !!((severity && card.dataset.severity!==severity) ||
        (rule.value && card.dataset.rule!==rule.value) ||
        !(group.querySelector('h2').textContent+' '+card.textContent).toLowerCase().includes(search.value.trim().toLowerCase()));
      if(!card.hidden){visible=true;count++;}
    }
    group.hidden=!visible;
  }
  nav.querySelector('output').textContent=count+' / '+document.querySelectorAll('article').length;
}
for(const b of nav.querySelectorAll('button')) b.onclick=()=>{
  severity=b.value;
  for(const other of nav.querySelectorAll('button')) other.setAttribute('aria-pressed',String(b===other));
  filter();
};
rule.onchange=filter;search.oninput=filter;filter();nav.hidden=false;
"""


def _list(items: tuple[str, ...], ordered: bool = False) -> str:
    """Escape each list item separately."""
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{escape(item)}</li>" for item in items) + f"</{tag}>"


def _card(f: Finding) -> str:
    """Render the complete evidence and advice for one finding."""
    rule, severity = escape(f.rule_id), escape(f.severity)
    pieces = [
        f'<article data-rule="{rule}" data-severity="{severity}">',
        f'<div class="tags"><strong>{rule}</strong><span>{severity}</span><span>{tr("Change risk", "Risco")} · {escape(f.change_risk)}</span></div>',
        f"<h3>{escape(f.title)}</h3><small>{escape(f.location)} · L{f.line_number or '?'}</small>",
        f'<p>{escape(f.explanation)}</p><p class="muted">{escape(f.evidence)}</p>',
    ]
    bundle = f.evidence_bundle
    if bundle:
        for loc in bundle.locations:
            code = "\n".join(
                f"<span>{(loc.line_start or 1) + i:4} │ </span>{escape(line)}"
                for i, line in enumerate(loc.snippet.splitlines())
            )
            pieces.append(f"<pre><code>{code}</code></pre>")
    pieces.append(f"<h4>{tr('Suggestion', 'Sugestão')}</h4><p>{escape(f.suggestion)}</p>")
    if f.risk_notes:
        pieces.append(f"<p>{escape(f.risk_notes)}</p>")
    if f.validation_steps:
        pieces.append(f"<h4>{tr('Verify', 'Validar')}</h4>" + _list(f.validation_steps, True))
    if bundle and bundle.assumptions:
        pieces.append(
            f"<details open><summary>{tr('Assumptions', 'Premissas')}</summary>"
            + _list(bundle.assumptions)
            + "</details>"
        )
    return "".join(pieces) + "</article>"


def format_html_report(report: AnalysisReport, parse_ms: float) -> str:
    """Render HTML5 using no external assets or executable data from workflows."""
    digest = b64encode(sha256(_JS.encode()).digest()).decode()
    severity = Counter(f.severity for f in report.findings)
    risk = Counter(f.change_risk for f in report.findings)
    groups = defaultdict(list)
    for f in report.findings:
        groups[f.file_path].append(f)
    parts = [
        f"""<!doctype html>
<html lang="{tr("en", "pt-BR")}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CI Cost Guardian · {escape(report.target)}</title><style>{_CSS}</style></head>
<body><header><div><h1>CI Cost Guardian</h1><small>v{__version__}</small>
<b>● Offline · {tr("Read-only", "Somente leitura")}</b></div>
<p>{escape(report.target)}</p>
<div class="tags"><span>{report.workflows_scanned} workflows</span>
<span>{len(report.findings)} {tr("findings", "achados")}</span><span>{len(report.errors)} {tr("errors", "erros")}</span>
<span>YAML · {parse_ms:.2f} ms</span></div></header>"""
    ]
    levels = ("high", "medium", "low", "info")
    for title, counts, keys in [
        (tr("Severity", "Severidade"), severity, levels),
        (tr("Change risk", "Risco"), risk, ("high", "moderate", "safe")),
    ]:
        parts.append(
            f'<div class="tags"><strong>{title}</strong>'
            + "".join(f"<span>{k} {counts[k]}</span>" for k in keys)
            + "</div>"
        )
    for err in report.errors:
        parts.append(f'<p class="error">{escape(err.file_path)} · {escape(err.message)}</p>')
    parts.append(f'<nav hidden><button value="" aria-pressed="true">{tr("All", "Todos")}</button>')
    parts.extend(f'<button value="{s}" aria-pressed="false">{s}</button>' for s in levels)
    parts.append(
        f'<select aria-label="{tr("Rule", "Regra")}"><option value="">{tr("All rules", "Todas as regras")}</option>'
    )
    parts.extend(
        f"<option>{escape(r)}</option>" for r in sorted({f.rule_id for f in report.findings})
    )
    label = tr("Search", "Buscar")
    parts.append(
        f'</select><input type="search" aria-label="{label}" placeholder="{label}"><output aria-live="polite"></output></nav><main>'
    )
    for path, findings in sorted(groups.items()):
        parts.append(f"<section><h2>{escape(path)}</h2>")
        parts.extend(_card(f) for f in findings)
        parts.append("</section>")
    parts.append(
        f"</main><footer>{tr('Static analysis cannot establish spend or savings.', 'A análise estática não comprova gastos ou economia.')}</footer><script>{_JS}</script></body></html>"
    )
    return "\n".join(parts)
