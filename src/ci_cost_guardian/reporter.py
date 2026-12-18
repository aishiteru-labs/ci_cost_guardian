"""Formatadores de relatório (texto de terminal e JSON estruturado)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ci_cost_guardian import __version__
from ci_cost_guardian.analyzers.circle import CIRCLE
from ci_cost_guardian.analyzers.gitlab import DESCRIPTIONS
from ci_cost_guardian.context import WORKFLOW_ROOTS
from ci_cost_guardian.cost_models import CostReconciliation
from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import AnalysisReport, Finding
from ci_cost_guardian.rules import get_default_contextual_rules, get_default_rules

_SARIF_LEVEL = {"high": "error", "medium": "warning", "low": "note", "info": "note"}


def _source_root(target: str) -> Path:
    path = Path(target).resolve()
    if path.is_file() or path.suffix.lower() in {".yml", ".yaml"} and not path.is_dir():
        path = path.parent
    if path.name == "workflows" and path.parent.name in WORKFLOW_ROOTS:
        return path.parent.parent
    if any((path / forge / "workflows").is_dir() for forge in WORKFLOW_ROOTS):
        return path
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), path)


def _sarif_location(file_path: str, root: Path, line: int | None = None) -> dict:
    path = Path(file_path).resolve()
    if path.is_relative_to(root):
        uri = quote(path.relative_to(root).as_posix(), safe="/")
    elif not Path(file_path).is_absolute():
        uri = quote(Path(file_path).as_posix(), safe="/")
    else:
        uri = path.as_uri()
    physical: dict[str, Any] = {"artifactLocation": {"uri": uri}}
    if line is not None and line > 0:
        physical["region"] = {"startLine": line}
    return {"physicalLocation": physical}


def _sarif_text(text: str) -> str:
    # Literal braces in workflow expressions must survive SARIF message formatting.
    return text.replace("{", "{{").replace("}", "}}")


def format_sarif_report(report: AnalysisReport) -> str:
    """Serializa somente achados estáticos, sem executar uploads."""
    root = _source_root(report.target)
    descriptions = {
        rule.rule_id: rule.description
        for rule in [*get_default_rules(), *get_default_contextual_rules()]
    }
    descriptions.update(DESCRIPTIONS)
    descriptions.update(CIRCLE)
    indices = {rid: i for i, rid in enumerate(sorted({f.rule_id for f in report.findings}))}
    rules = [
        {"id": rid, "shortDescription": {"text": descriptions.get(rid, rid)}} for rid in indices
    ]
    results = []
    for finding in report.findings:
        message = f"{finding.title}\n{finding.explanation}\nSugestão: {finding.suggestion}"
        results.append(
            {
                "ruleId": finding.rule_id,
                "ruleIndex": indices[finding.rule_id],
                "level": _SARIF_LEVEL[finding.severity],
                "message": {"text": _sarif_text(message)},
                "locations": [_sarif_location(finding.file_path, root, finding.line_number)],
                "properties": {
                    "severity": finding.severity,
                    "confidence": finding.confidence,
                    "changeRisk": finding.change_risk,
                    "yamlPath": finding.location,
                },
            }
        )
    notifications = [
        {
            "level": "warning",
            "message": {"text": _sarif_text(error.message)},
            "locations": [_sarif_location(error.file_path, root)],
        }
        for error in report.errors
    ]
    run = {
        "tool": {"driver": {"name": "CI Cost Guardian", "rules": rules}},
        "results": results,
        "invocations": [
            {
                "executionSuccessful": not report.errors,
                "toolExecutionNotifications": notifications,
            }
        ],
    }
    return json.dumps(
        {
            "$schema": "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json",
            "version": "2.1.0",
            "runs": [run],
        },
        indent=2,
        ensure_ascii=False,
    )


def _to_json_compatible(value: Any) -> Any:
    """Converte dataclasses, MappingProxyType e tuplas para tipos JSON nativos."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("Timestamp sem fuso.")
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _to_json_compatible(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _to_json_compatible(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_compatible(item) for item in value]
    return value


def format_json_report(report: AnalysisReport) -> str:
    """Serializa o AnalysisReport para JSON legível e auditável."""
    severity_counts = Counter(f.severity for f in report.findings)
    payload = {
        "target": report.target,
        "workflows_scanned": report.workflows_scanned,
        "summary": {
            "total_findings": len(report.findings),
            "by_severity": dict(severity_counts),
            "errors": len(report.errors),
        },
        "findings": [_to_json_compatible(f) for f in report.findings],
        "errors": [_to_json_compatible(e) for e in report.errors],
        "disclaimer": (
            "Static YAML analysis only. Findings highlight configurations worth investigating "
            "and do not measure actual financial spend without execution and billing history."
        ),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


_SEVERITIES = ("high", "medium", "low", "info")
_PALETTE = {
    "gold": 222,
    "high": 203,
    "medium": 222,
    "low": 116,
    "info": 245,
    "safe": 114,
    "moderate": 222,
    "path": 152,
    "muted": 247,
}
# Never interpret control sequences embedded in untrusted paths, YAML or provider messages.
_CONTROLS = {i: f"\\x{i:02x}" for i in (*range(32), *range(127, 160)) if i != 9}


def _cells(text: str):
    """Approximate terminal cells for unstyled text, keeping common emoji together."""
    cluster = ""
    width = 0
    for char in text:
        if unicodedata.category(char) in {"Mn", "Me", "Cf"} or "🏻" <= char <= "🏿":
            cluster += char
            if char == "\ufe0f":
                width = 2
        elif cluster.endswith("\u200d") or (
            len(cluster) == 1 and "🇦" <= cluster <= "🇿" and "🇦" <= char <= "🇿"
        ):
            cluster += char
            width = 2
        else:
            if cluster:
                yield cluster, width
            cluster = char
            width = 2 if unicodedata.east_asian_width(char) in "WF" else 1
    if cluster:
        yield cluster, width


def _width(text: str) -> int:
    return len(text) if text.isascii() else sum(size for _, size in _cells(text))


def _wrap(text: str, width: int, *, code: bool = False) -> list[str]:
    """Wrap before coloring. Keep YAML indentation and never drop long identifiers."""
    text = text.translate(_CONTROLS).expandtabs(4)
    if _width(text) <= width:
        return [text]
    lines = []
    line = ""
    used = 0
    for word in [text] if code else text.split():
        size = _width(word)
        if line and used + 1 + size > width:
            lines.append(line)
            line, used = "", 0
        if size > width:
            for cluster, cells in _cells(word):
                if used + cells > width:
                    lines.append(line)
                    line, used = "", 0
                line += cluster
                used += cells
        else:
            if line:
                line += " "
                used += 1
            line += word
            used += size
    return [*lines, line]


class _Terminal:
    def __init__(self, no_color: bool):
        self.tty = sys.stdout.isatty() and not any(
            os.getenv(key)
            for key in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "GITEA_ACTIONS", "FORGEJO_ACTIONS")
        )
        self.color = (
            self.tty
            and not no_color
            and "NO_COLOR" not in os.environ
            and os.getenv("TERM") != "dumb"
        )
        self.width = (
            max(48, min(104, shutil.get_terminal_size((96, 24)).columns)) if self.tty else 104
        )

    def paint(self, value: str, tone: str = "") -> str:
        value = value.translate(_CONTROLS)
        if self.color and tone and value:
            return f"\033[38;5;{_PALETTE[tone]}m{value}\033[0m"
        return value

    def badge(self, severity: str) -> str:
        return "[" + self.paint(severity.upper(), severity) + "]" + " " * (6 - len(severity))

    def path(self, value: str, prefix: str = "") -> list[str]:
        """Keep the filename and line number intact when a long path wraps."""
        width = self.width - _width(prefix)
        value = value.translate(_CONTROLS).expandtabs(4)
        rows = []
        while _width(value) > width:
            cut = max(value.rfind("/", 0, width), value.rfind("\\", 0, width)) + 1
            if cut <= 1:
                break
            rows.extend(self.flow(value[:cut], "path", prefix))
            value = value[cut:]
        return [*rows, *self.flow(value, "path", prefix)]

    def flow(self, value: str, tone: str = "", prefix: str = "") -> list[str]:
        return [
            self.paint(prefix, "muted") + self.paint(part, tone)
            for part in _wrap(value, self.width - _width(prefix))
        ]

    def row(
        self, label: str, value: str, *, cost: bool = False, marker: str = "", tone: str = ""
    ) -> list[str]:
        """Wrap prose before styling, keeping indentation for code."""
        prefix, column = ("  ", 23) if cost else ("│  ", 12)
        width = self.width - len(prefix) - column - len(marker)
        rows = []
        for line in value.split("\n"):
            for part in _wrap(line, width, code=line.startswith(" ")):
                key = "" if rows else label
                bullet = " " * len(marker) if rows else marker
                rows.append(
                    self.paint(prefix + key.ljust(column) + bullet, "muted")
                    + self.paint(part, tone)
                )
        return rows


def _location(finding: Finding) -> str:
    if finding.line_number:
        return f"{finding.file_path}:{finding.line_number}"
    return finding.file_path


def _summary(finding: Finding) -> str:
    # A missing timeout can repeat across many jobs. Keep the job name visible.
    return finding.evidence if finding.rule_id == "CCG003" else finding.title


def _ordered(report: AnalysisReport) -> list[Finding]:
    return sorted(report.findings, key=lambda f: _SEVERITIES.index(f.severity))


def format_plain_report(report: AnalysisReport) -> str:
    """One record per finding. Keep tabs and newlines in input out of the TSV structure."""
    records = []
    for finding in _ordered(report):
        fields = (
            finding.file_path,
            str(finding.line_number or ""),
            finding.rule_id,
            finding.severity,
            finding.change_risk,
            _summary(finding),
        )
        records.append("\t".join(s.translate(_CONTROLS).replace("\t", r"\t") for s in fields))
    return "\n".join(records)


def _finding_lines(term: _Terminal, finding: Finding, *, verbose: bool) -> list[str]:
    paint = term.paint
    prefix = "│  "
    meta = tr("risk ", "risco ") + finding.change_risk
    meta += tr("  ·  confidence ", "  ·  confiança ") + finding.confidence
    first = term.badge(finding.severity) + "  " + paint(finding.rule_id, "gold")
    lines = [first]
    if 15 + len(finding.rule_id) + _width(meta) <= term.width:
        lines[0] += paint("  ·  " + meta, "muted")
    else:
        lines.extend(term.flow(meta, "muted", prefix))
    lines.extend(term.flow(finding.title, prefix=prefix))
    lines.extend(term.path(_location(finding), prefix))
    if verbose:
        lines.extend(term.flow(f"{finding.location}  ·  {finding.category}", "muted", prefix))
        lines.extend(term.row(tr("Evidence", "Evidência"), finding.evidence))
    bundle = finding.evidence_bundle
    if bundle:
        for loc in bundle.locations:
            if loc.file_path != finding.file_path:
                lines.extend(term.path(loc.file_path, prefix))
            for offset, source in enumerate(loc.snippet.splitlines()[:3]):
                number = str(loc.line_start + offset) if loc.line_start else "·"
                key = "YAML" if offset == 0 else ""
                gutter = f"{prefix}{key:4}{number:>5} │"
                for part in _wrap(source, term.width - len(gutter), code=True):
                    lines.append(paint(gutter, "muted") + paint(part, "path"))
                    gutter = prefix + " " * (len(gutter) - len(prefix) - 1) + "│"

    for label, value in (
        (tr("Why", "Por quê"), finding.explanation),
        (tr("Impact", "Impacto"), finding.expected_impact),
        (tr("Risk", "Risco"), finding.risk_notes),
    ):
        if value and (verbose or (label == tr("Risk", "Risco") and finding.change_risk == "high")):
            lines.extend(term.row(label, value))
    lines.append(paint("│", "muted"))
    lines.extend(term.row(tr("Suggestion", "Sugestão"), finding.suggestion, tone="gold"))
    for i, step in enumerate(finding.validation_steps, 1):
        lines.extend(term.row(tr("Verify", "Validar") if i == 1 else "", step, marker=f"{i}. "))
    if verbose and bundle:
        for i, assumption in enumerate(bundle.assumptions):
            lines.extend(
                term.row(
                    tr("Assumptions", "Premissas") if i == 0 else "",
                    assumption,
                    marker="• ",
                    tone="muted",
                )
            )
    return lines


def _other_findings(term: _Terminal, findings: list[Finding]) -> list[str]:
    paint = term.paint
    lines = [
        "",
        paint(
            tr(f"Other findings ({len(findings) - 1})", f"Outros achados ({len(findings) - 1})"),
            "gold",
        ),
    ]
    previous = findings[0].file_path
    line_width = max(len(str(f.line_number or "")) + 1 for f in findings)
    rule_width = max(len(f.rule_id) for f in findings)
    risk_width = max(len(f.change_risk) for f in findings[1:])
    indent = 10 + rule_width + 2 + line_width + 2 + risk_width + 2
    for finding in findings[1:]:
        if finding.file_path != previous:
            lines.extend(term.path(finding.file_path))
            previous = finding.file_path
        line = f"L{finding.line_number}" if finding.line_number else "—"
        columns = (
            term.badge(finding.severity)
            + "  "
            + paint(f"{finding.rule_id:<{rule_width}}  ", "muted")
            + paint(f"{line:<{line_width}}  ", "path")
            + paint(f"{finding.change_risk:<{risk_width}}  ", finding.change_risk)
        )
        if term.width - indent < 20:
            lines.append(columns.rstrip())
            lines.extend(term.flow(_summary(finding), prefix="  "))
        else:
            for i, part in enumerate(_wrap(_summary(finding), term.width - indent)):
                lines.append((columns if i == 0 else " " * indent) + paint(part))
    return lines


def format_text_report(
    report: AnalysisReport,
    *,
    no_color: bool = False,
    with_usage: bool = False,
    elapsed_ms: Decimal | float | None = None,
    verbose: bool = False,
    include_errors: bool = True,
) -> str:
    """Render human-readable output without changing the report or machine formats."""
    term = _Terminal(no_color)
    paint = term.paint
    mode = "live" if with_usage else "offline"
    heading = paint(f"CI Cost Guardian v{__version__}", "gold")
    heading += paint(f"  ·  {mode}  ·  " + tr("read-only", "somente leitura"), "muted")

    findings = _ordered(report)
    found = (
        tr("1 finding", "1 achado")
        if len(findings) == 1
        else tr(f"{len(findings)} findings", f"{len(findings)} achados")
    )
    errors = (
        tr("1 error", "1 erro")
        if len(report.errors) == 1
        else tr(f"{len(report.errors)} errors", f"{len(report.errors)} erros")
    )
    scanned = report.workflows_scanned
    summary = f"{scanned} workflow{'s' if scanned != 1 else ''}  ·  {found}  ·  {errors}"
    # Keep the pipe contract deterministic: no clock or extra lines per finding.
    if term.tty and elapsed_ms is not None:
        summary += "  ·  " + tr("scan ", "análise ") + f"{elapsed_ms:.1f} ms"
    lines = [heading, *term.flow(summary)]
    if not findings or verbose or report.workflows_scanned > 1:
        lines.extend(term.path(report.target, tr("Target  ", "Alvo  ")))
    if findings and (term.tty or verbose):
        risks = Counter(f.change_risk for f in findings)
        risk_summary = "  ·  ".join(
            f"{key} {risks[key]}" for key in ("safe", "moderate", "high") if risks[key]
        )
        lines.extend(term.flow(risk_summary, "muted", tr("Change risk  ", "Risco  ")))
    if include_errors and report.errors:
        lines.extend(
            [
                "",
                paint(
                    tr(
                        f"Read or parse errors ({len(report.errors)})",
                        f"Erros de leitura/parsing ({len(report.errors)})",
                    ),
                    "high",
                ),
            ]
        )
        for error in report.errors:
            lines.extend(term.flow(error.file_path, "path", "  [ERROR] "))
            for line in error.message.splitlines():
                lines.extend(term.flow(line, prefix="    "))
    if not scanned and not report.errors:
        lines.extend(
            [
                "",
                tr(
                    "No workflows found. Check the target or specify a YAML file.",
                    "Nenhum workflow encontrado. Confira o alvo ou informe um arquivo YAML.",
                ),
            ]
        )
    elif not findings and not report.errors:
        lines.extend(
            [
                "",
                paint("OK", "safe")
                + tr(
                    "  No findings from active rules.",
                    "  Nenhum alerta encontrado pelas regras ativas.",
                ),
            ]
        )

    if verbose:
        for finding in findings:
            lines.append("")
            lines.extend(_finding_lines(term, finding, verbose=True))
        if findings:
            lines.extend(
                [
                    "",
                    paint(
                        tr(
                            "Findings do not prove spending or savings.",
                            "Os achados não comprovam gastos ou economia.",
                        ),
                        "muted",
                    ),
                ]
            )
    elif term.tty and findings:
        lines.append("")
        lines.extend(_finding_lines(term, findings[0], verbose=False))
        if len(findings) > 1:
            lines.extend(_other_findings(term, findings))
    elif findings:
        lines[0:2] = [f"{heading}  ·  {summary}"]
        for f in findings:
            lines.append(
                paint(
                    tr(
                        f"{_location(f)}  {f.rule_id}  {f.severity}  risk={f.change_risk}  {_summary(f)}",
                        f"{_location(f)}  {f.rule_id}  {f.severity}  risco={f.change_risk}  {_summary(f)}",
                    )
                )
            )
    if term.tty or verbose:
        totals = Counter(f.severity for f in findings)
        counts = [f"{totals[key]} {key}" for key in _SEVERITIES if totals[key]]
        lines.append("")
        lines.extend(term.flow("  ·  ".join((counts or [found]) + [errors])))
        if report.errors:
            tip = tr("Check the reported files before retrying.", "Confira os arquivos com erros.")
        elif with_usage:
            tip = tr("Export usage with --format json.", "Exporte o uso com --format json.")
        elif findings:
            tip = tr(
                "--patch previews supported edits  ·  --verbose shows evidence",
                "--patch mostra alterações possíveis  ·  --verbose mostra evidências",
            )
        else:
            tip = tr(
                "GitHub forecast: --with-usage --repo OWNER/REPO --forecast-days 14",
                "Previsão GitHub: --with-usage --repo DONO/REPO --forecast-days 14",
            )
        lines.extend(term.flow(tip, "muted", tr("Tip  ", "Dica  ")))
    return "\n".join(lines)


def with_costs(
    static: str,
    costs: CostReconciliation,
    *,
    as_json: bool,
    no_color: bool = False,
    billing_requested: bool = True,
    forecast_data: dict[str, object] | None = None,
    auth_source: str | None = None,
) -> str:
    """Add the historical reconciliation and any separate JSON forecast."""
    if as_json:
        payload = json.loads(static)
        payload["cost_analysis"] = _to_json_compatible(costs)
        if auth_source is not None:
            payload["cost_analysis"]["auth_source"] = auth_source
        if forecast_data is not None:
            payload["forecast"] = forecast_data
        return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)

    term = _Terminal(no_color)
    paint = term.paint
    lines = [
        static,
        "",
        paint(
            tr("GitHub Actions | History and costs", "GitHub Actions | Histórico e custos"), "gold"
        ),
    ]
    obs, est, bill = costs.observed, costs.estimated, costs.billed

    def row(label, value, tone=""):
        lines.extend(term.row(label, value, cost=True, tone=tone))

    def money(value, currency):
        return f"{currency} {value}" if value is not None else tr("not reported", "não informado")

    def seconds(value):
        return f"{Decimal(value).normalize():f} s"

    lines.append("")
    if auth_source is not None:
        row(tr("Authentication", "Autenticação"), auth_source)
    if obs:
        row("ObservedUsage", obs.repository, "path")
        row(tr("UTC window", "Período UTC"), f"[{obs.period.start}, {obs.period.end})")
        attempts = (
            tr("1 attempt", "1 tentativa")
            if obs.total_runs == 1
            else tr(f"{obs.total_runs} attempts", f"{obs.total_runs} tentativas")
        )
        cancelled = (
            tr("1 cancelled", "1 cancelada")
            if obs.cancelled_runs == 1
            else tr(f"{obs.cancelled_runs} cancelled", f"{obs.cancelled_runs} canceladas")
        )
        jobs = "1 job" if obs.total_jobs == 1 else f"{obs.total_jobs} jobs"
        row(tr("Runs", "Execuções"), f"{attempts}  ·  {cancelled}  ·  {jobs}")
        row(tr("Wall time", "Tempo de parede"), seconds(obs.wall_clock_seconds))
        row(
            tr("Job time", "Tempo dos jobs"),
            tr(
                f"{seconds(obs.total_job_seconds)}  ·  {obs.total_rounded_minutes} min after rounding",
                f"{seconds(obs.total_job_seconds)}  ·  {obs.total_rounded_minutes} min após arredondamento",
            ),
        )
        for runner in obs.by_runner:
            row(
                "Runner",
                f"{runner.runner_label} ({runner.runner_category})  ·  {runner.rounded_billable_minutes} min",
            )
    else:
        row("ObservedUsage", tr("unavailable", "indisponível"))

    lines.append("")
    if est:
        row("EstimatedCost", money(est.estimated_amount, est.currency), "gold")
        row(tr("Catalog", "Catálogo"), est.pricing_catalog_version)
        for assumption in est.evidence.assumptions:
            row(tr("Assumption", "Premissa"), assumption)
        for missing in est.evidence.missing_data:
            row(tr("Missing data", "Dado ausente"), missing)
    else:
        row("EstimatedCost", tr("unavailable", "indisponível"))

    lines.append("")
    if bill:
        row(
            "BilledCost",
            tr(
                f"{bill.status}  ·  repository compute",
                f"{bill.status}  ·  computação do repositório",
            ),
        )
        if bill.status == "partial":
            row(
                tr("Warning", "Atenção"),
                tr("Incomplete subtotals.", "Subtotais incompletos."),
                "medium",
            )
        if bill.unavailable_reason and bill.status != "unavailable":
            row(tr("Reason", "Motivo"), bill.unavailable_reason)
        row(tr("Gross", "Bruto"), money(bill.gross_amount, bill.currency))
        row(tr("Discount", "Desconto"), money(bill.discount_amount, bill.currency))
        row(
            tr("Billing API", "API de cobrança"),
            tr(
                f"net {money(bill.net_amount, bill.currency)}",
                f"líquido {money(bill.net_amount, bill.currency)}",
            ),
        )
    else:
        row(
            "BilledCost",
            tr("unavailable", "indisponível")
            if billing_requested
            else tr("not requested", "não solicitado"),
        )
    if bill or billing_requested:
        paid = (
            money(bill.effective_paid_amount, bill.currency)
            if bill
            else tr("not reported", "não informado")
        )
        row("effective_paid_amount", tr(f"Amount paid — {paid}", f"Efetivamente pago — {paid}"))
        if not bill or bill.effective_paid_amount is None:
            row(
                "",
                tr(
                    "The API net amount does not prove payment.",
                    "O líquido da API não comprova pagamento.",
                ),
                "muted",
            )

    lines.append("")
    row(
        tr("Differences", "Divergências"),
        str(len(costs.divergences))
        if costs.divergences
        else tr("none recorded", "nenhuma registrada"),
    )
    for reason in costs.divergences:
        description = reason.description
        if reason.code == "BILLING_UNAVAILABLE" and not bill and billing_requested:
            description = tr(
                "The billing query returned no usable response.",
                "Consulta de faturamento sem resposta utilizável.",
            )
        if len(reason.code) <= 21:
            row(reason.code, description)
        else:
            row("", f"{reason.code}  ·  {description}")
    return "\n".join(lines)
