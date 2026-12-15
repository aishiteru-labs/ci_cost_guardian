"""Formatadores de relatório (texto de terminal e JSON estruturado)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ci_cost_guardian.context import WORKFLOW_ROOTS
from ci_cost_guardian.cost_models import CostReconciliation
from ci_cost_guardian.models import AnalysisReport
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


def format_text_report(report: AnalysisReport) -> str:
    """Formata o AnalysisReport para leitura humana no terminal."""
    lines: list[str] = []
    lines.append(f"CI Cost Guardian — Target: {report.target}")
    lines.append(f"Workflows analisados: {report.workflows_scanned}")
    lines.append("")

    if report.errors:
        lines.append(f"Erros de leitura/parsing ({len(report.errors)}):")
        for err in report.errors:
            lines.append(f"  [ERROR] {err.file_path}: {err.message}")
        lines.append("")

    if not report.findings:
        lines.append("Nenhum alerta encontrado pelas regras ativas.")
        return "\n".join(lines)

    severity_counts = Counter(f.severity for f in report.findings)
    summary_parts = [
        f"{sev}={severity_counts[sev]}"
        for sev in ("high", "medium", "low", "info")
        if severity_counts[sev]
    ]
    lines.append(f"Achados ({len(report.findings)}): " + ", ".join(summary_parts))
    lines.append("")

    for idx, finding in enumerate(report.findings, start=1):
        loc = (
            f"{finding.file_path}:{finding.line_number}"
            if finding.line_number
            else finding.file_path
        )
        lines.append(
            f"{idx}. [{finding.severity.upper()} | confiança: {finding.confidence} | "
            f"risco de alteração: {finding.change_risk}] {finding.rule_id} — {finding.title}"
        )
        lines.append(f"   Onde: {loc} ({finding.location})")
        lines.append(f"   Categoria: {finding.category}")
        lines.append(f"   Evidência: {finding.evidence}")
        lines.append(f"   Por quê: {finding.explanation}")
        if finding.expected_impact:
            lines.append(f"   Impacto esperado: {finding.expected_impact}")
        if finding.risk_notes:
            lines.append(f"   Risco: {finding.risk_notes}")
        suggestion_indented = finding.suggestion.replace("\n", "\n     ")
        lines.append(f"   Sugestão:\n     {suggestion_indented}")
        if finding.validation_steps:
            lines.append("   Como validar:")
            for step in finding.validation_steps:
                lines.append(f"     - {step}")
        if finding.evidence_bundle and finding.evidence_bundle.assumptions:
            lines.append("   Premissas:")
            for assumption in finding.evidence_bundle.assumptions:
                lines.append(f"     - {assumption}")
        lines.append("")

    lines.append(
        "Nota: análise estática de YAML (somente leitura). "
        "Não estima economia em dólares sem histórico de execução e cobrança."
    )
    return "\n".join(lines)


def with_costs(static: str, costs: CostReconciliation, *, as_json: bool) -> str:
    if as_json:
        payload = json.loads(static)
        payload["cost_analysis"] = _to_json_compatible(costs)
        return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)
    lines = [static, "", "GitHub Actions | Histórico e custos", "=" * 38]
    obs, est, bill = costs.observed, costs.estimated, costs.billed

    def money(value):
        return f"USD {value}" if value is not None else "não informado"

    if obs:
        lines.append(f"Repositório       {obs.repository}")
        lines.append(f"Período UTC       [{obs.period.start}, {obs.period.end})")
        lines.append(
            f"Uso observado     {obs.total_runs} tentativas | {obs.total_jobs} jobs | {obs.cancelled_runs} canceladas"
        )
        lines.append(
            f"Tempo de parede   {obs.wall_clock_seconds} s"
        )
        lines.append(
            f"Tempo dos jobs    {obs.total_job_seconds} s | {obs.total_rounded_minutes} min faturáveis arredondados"
        )
        for runner in obs.by_runner:
            lines.append(
                f"  {runner.runner_label} ({runner.runner_category}) — {runner.rounded_billable_minutes} min"
            )
    if est:
        lines.append(f"Estimativa         {money(est.estimated_amount)} | catálogo {est.pricing_catalog_version}")
        lines.extend(est.evidence.assumptions)
        lines.extend(f"  Dado ausente — {x}" for x in est.evidence.missing_data)
    if bill:
        lines.append(f"Cobrança Actions   status={bill.status} | somente computação do repositório")
        if bill.status == "partial":
            lines.append("Subtotais incompletos.")
        lines.append(f"Bruto              {money(bill.gross_amount)}")
        lines.append(f"Desconto           {money(bill.discount_amount)}")
        lines.append(f"Líquido da API     {money(bill.net_amount)}")
        paid = money(bill.effective_paid_amount)
        lines.append(f"Efetivamente pago — {paid}")
        lines.append(f"Resumo financeiro  bruto {money(bill.gross_amount)} | líquido {money(bill.net_amount)}")
        if bill.effective_paid_amount is None:
            lines.append("  O GitHub não informou o valor efetivamente pago. O líquido da API não prova pagamento.")
    if costs.divergences:
        lines.append(f"Divergências       {len(costs.divergences)} explicações registradas")
        lines.extend(f"  - {d.code}: {d.description}" for d in costs.divergences)
    else:
        lines.append("Divergências       nenhuma registrada")
    return "\n".join(lines)
