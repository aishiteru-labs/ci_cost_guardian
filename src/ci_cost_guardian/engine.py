"""Motor de análise do CI Cost Guardian (independente de interface)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ci_cost_guardian.analyzers.risk import RiskAnalyzer
from ci_cost_guardian.analyzers.waste import WasteAnalyzer
from ci_cost_guardian.context import build_repository_context
from ci_cost_guardian.evidence import EvidenceEngine
from ci_cost_guardian.models import AnalysisError, AnalysisReport, Finding, Workflow
from ci_cost_guardian.parser import WorkflowParseError, parse_workflow_file
from ci_cost_guardian.rules import get_default_contextual_rules, get_default_rules
from ci_cost_guardian.rules.base import ContextualRule, Rule

WORKFLOW_EXTENSIONS = {".yml", ".yaml"}


def discover_workflow_files(target: str | Path) -> list[Path]:
    """Localiza arquivos YAML de workflows a partir de um arquivo, pasta ou raiz de repo."""
    path = Path(target)
    if not path.exists():
        raise FileNotFoundError(f"Caminho não encontrado: {target}")

    if path.is_file():
        return [path]

    workflows_dir = path / ".github" / "workflows"
    search_root = workflows_dir if workflows_dir.is_dir() else path

    files = [
        p
        for p in sorted(search_root.iterdir())
        if p.is_file() and p.suffix.lower() in WORKFLOW_EXTENSIONS
    ]
    return files


def analyze_path(
    target: str | Path,
    rules: Sequence[Rule] | None = None,
    contextual_rules: Sequence[ContextualRule] | None = None,
) -> AnalysisReport:
    """Executa o pipeline completo (Parser -> Context -> Waste -> Risk -> Evidence)."""
    active_local = list(rules) if rules is not None else get_default_rules()
    if contextual_rules is not None:
        active_contextual = list(contextual_rules)
    elif rules is not None:
        active_contextual = []
    else:
        active_contextual = get_default_contextual_rules()

    files = discover_workflow_files(target)

    workflows: list[Workflow] = []
    errors: list[AnalysisError] = []

    for wf_path in files:
        try:
            workflows.append(parse_workflow_file(wf_path))
        except WorkflowParseError as exc:
            errors.append(AnalysisError(file_path=str(wf_path), message=str(exc)))

    repo_ctx = build_repository_context(str(target), workflows, errors=errors)
    waste_analyzer = WasteAnalyzer(
        local_rules=active_local,
        contextual_rules=active_contextual,
    )
    risk_analyzer = RiskAnalyzer()
    evidence_engine = EvidenceEngine()

    findings: list[Finding] = []
    for wf_ctx in repo_ctx.workflows:
        raw_findings = waste_analyzer.analyze_workflow(wf_ctx, repo_ctx)
        for finding in raw_findings:
            assessed = risk_analyzer.assess(finding, wf_ctx, repo_ctx)
            enriched = evidence_engine.enrich(assessed, wf_ctx, repo_ctx)
            findings.append(enriched)

    return AnalysisReport(
        target=str(target),
        workflows_scanned=len(workflows),
        findings=findings,
        errors=errors,
    )
