"""Formatadores de relatório (texto de terminal e JSON estruturado)."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from typing import Any

from ci_cost_guardian.models import AnalysisReport


def _to_json_compatible(value: Any) -> Any:
    """Converte dataclasses, MappingProxyType e tuplas para tipos JSON nativos."""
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
        loc = f"{finding.file_path}:{finding.line_number}" if finding.line_number else finding.file_path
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
