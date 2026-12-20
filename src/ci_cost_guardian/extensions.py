"""Opt-in v4 flags and report extensions. Static contracts remain unchanged."""

import json
import re
import textwrap
from decimal import Decimal
from html import escape

from .i18n import tr
from .reporter import _to_json_compatible
from .safe_files import relative, workspace

EXTRA = {
    "max_observed_minutes": "observed_minutes",
    "max_billed_usd": "billed_amount",
    "max_storage_usd": "storage_amount",
    "max_total_usd": "total_amount",
}


def add_options(parser):
    g = parser.add_argument_group(tr("Local edits and evidence", "Alterações locais e evidências"))
    mode = g.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help=tr(
            "Preview and confirm safe local edits.",
            "Visualizar e confirmar correções locais seguras.",
        ),
    )
    mode.add_argument(
        "--rollback",
        action="store_true",
        help=tr("Review and restore the last batch.", "Revisar e restaurar o último lote."),
    )
    g.add_argument(
        "--yes",
        action="store_true",
        help=tr("Explicit noninteractive consent.", "Confirmação explícita sem interação."),
    )
    g.add_argument("--backup-dir", help=tr("Relative backup folder.", "Pasta relativa de backup."))
    g.add_argument(
        "--rules",
        help=tr(
            "Filter edits by comma-separated rule IDs.",
            "Filtrar correções por regras separadas por vírgulas.",
        ),
    )
    g.add_argument(
        "--save-forecast",
        metavar="FILE.json",
        help=tr(
            "Save a snapshot and append local history.",
            "Salvar uma previsão e registrar no histórico local.",
        ),
    )
    g.add_argument(
        "--compare",
        metavar="FILE.json",
        help=tr(
            "Compare a saved forecast with matching Billing.",
            "Comparar previsão salva e faturamento do mesmo período.",
        ),
    )
    g.add_argument(
        "--history",
        action="store_true",
        help=tr("Show local daily and monthly records.", "Ver histórico diário e mensal local."),
    )
    g.add_argument(
        "--reconcile",
        action="store_true",
        help=tr(
            "Show the latest comparable evidence.", "Ver evidências comparáveis mais recentes."
        ),
    )
    g.add_argument(
        "--include-costs",
        action="store_true",
        help=tr(
            "Consent to embedding cost data in SARIF.", "Autorizar dados financeiros no SARIF."
        ),
    )
    for key in EXTRA:
        g.add_argument(
            "--" + key.replace("_", "-"),
            metavar="N",
            help=tr(
                "Opt-in window budget with --forecast-days.",
                "Orçamento opcional da janela com --forecast-days.",
            ),
        )


def validate(args):
    args.edit = args.apply or args.rollback
    args.ledger = bool(args.save_forecast or args.compare or args.history or args.reconcile)
    if args.edit:
        if (
            args.format in ("plain", "patch")
            or args.with_usage
            or args.ledger
            or (args.rules and not args.apply)
        ):
            raise ValueError(
                tr("Use one local edit mode alone.", "Use um modo de edição local por vez.")
            )
        workspace(args.target)
    elif args.yes or args.rules is not None or args.backup_dir is not None:
        raise ValueError(
            tr(
                "Edit options require --apply or --rollback.",
                "Opções de edição exigem --apply ou --rollback.",
            )
        )
    if args.ledger:
        workspace(args.target)
        if args.format in ("plain", "patch") or (args.save_forecast and args.compare):
            raise ValueError(
                tr("Incompatible history options.", "Opções de histórico incompatíveis.")
            )
        for name in [args.save_forecast, args.compare]:
            if name is not None and (
                relative(name).suffix != ".json"
                or relative(name).parts[0]
                in {".github", ".ci-cost-guardian", ".forgejo", ".gitea", ".circleci"}
            ):
                raise ValueError(
                    tr(
                        "Use a separate relative JSON path.",
                        "Use um caminho JSON relativo separado.",
                    )
                )
    if args.format == "sarif" and (args.with_usage or args.ledger) and not args.include_costs:
        raise ValueError(
            tr("SARIF costs require --include-costs.", "Custos no SARIF exigem --include-costs.")
        )
    args.extra_limits = {}
    for key, metric in EXTRA.items():
        raw = getattr(args, key)
        if raw is not None:
            n = Decimal(raw)
            if not n.is_finite() or n < 0 or abs(n.adjusted()) > 18:
                raise ValueError(tr("Invalid budget.", "Orçamento inválido."))
            args.extra_limits[metric] = n


def render(output, fmt, extra):
    """Keep SARIF result locations intact. Use the run property bag for ancillary data."""
    if not extra:
        return output
    data = _to_json_compatible(extra)
    if fmt in ("json", "sarif"):
        doc = json.loads(output)
        if fmt == "sarif":
            doc["runs"][0].setdefault("properties", {})["ciCostGuardian"] = data
        else:
            if "cost_analysis" in doc and "evidence" in data:
                doc["cost_analysis"]["evidence"] = data.pop("evidence")
            doc.update(data)
        return json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False)
    from .ledger import summary

    lines = []
    if "changes" in data:
        c = data["changes"]
        lines.append(
            tr("Local changes", "Alterações locais") + f" · {c['event']} · {len(c['files'])}"
        )
        if c["backup"]:
            lines.append("Backup  " + c["backup"])
        for item in c["files"]:
            lines.append(
                item["path"] + "  " + ", ".join(rule + " " + loc for rule, loc in item["changes"])
            )
    if "evidence" in data:
        lines += summary(data["evidence"])
    if "history" in data:
        lines.append(
            tr(
                "Repository · date · minutes · net USD",
                "Repositório · data · minutos · USD líquido",
            )
        )
        for row in data["history"]:
            lines.append(
                " · ".join(
                    str(row[k]) if row[k] is not None else "—"
                    for k in ("repository", "date", "minutes", "net_amount")
                )
            )
    text = "\n".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", s) for s in lines)
    if fmt == "html":
        card = (
            "<section><h2>"
            + tr("Audit", "Auditoria")
            + "</h2><pre>"
            + escape(text)
            + "</pre><details><summary>"
            + tr("Evidence", "Evidências")
            + "</summary><pre>"
            + escape(json.dumps(data, indent=2, ensure_ascii=False))
            + "</pre></details></section>"
        )
        return (
            output.replace("</main>", "</main>" + card, 1)
            if "</main>" in output
            else output.replace("</body>", card + "</body>", 1)
        )
    return output + "\n\n" + "\n".join(textwrap.fill(line, 80) for line in text.splitlines())
