"""Motor de análise do CI Cost Guardian (independente de interface)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ci_cost_guardian.analyzers.risk import RiskAnalyzer
from ci_cost_guardian.analyzers.waste import WasteAnalyzer
from ci_cost_guardian.context import WORKFLOW_ROOTS, build_repository_context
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

    roots = [path / forge / "workflows" for forge in WORKFLOW_ROOTS]
    directories = [root for root in roots if root.is_dir()] or [path]
    files: list[Path] = []
    seen: set[Path] = set()
    for directory in directories:
        for candidate in sorted(directory.iterdir()):
            if candidate.is_file() and candidate.suffix.lower() in WORKFLOW_EXTENSIONS:
                if len(directories) == 1:
                    files.append(candidate)
                    continue
                resolved = candidate.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    files.append(candidate)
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

    # Each forge has its own event stream and local reusable workflows.
    groups: dict[Path, list[Workflow]] = {}
    group_errors: dict[Path, list[AnalysisError]] = {}
    errors: list[AnalysisError] = []

    for wf_path in files:
        workflows = groups.setdefault(wf_path.parent, [])
        try:
            workflows.append(parse_workflow_file(wf_path))
        except WorkflowParseError as exc:
            error = AnalysisError(file_path=str(wf_path), message=str(exc))
            errors.append(error)
            group_errors.setdefault(wf_path.parent, []).append(error)

    waste_analyzer = WasteAnalyzer(
        local_rules=active_local,
        contextual_rules=active_contextual,
    )
    risk_analyzer = RiskAnalyzer()
    evidence_engine = EvidenceEngine()

    findings: list[Finding] = []
    for directory, workflows in groups.items():
        repo_ctx = build_repository_context(
            str(target), workflows, errors=group_errors.get(directory, ())
        )
        for wf_ctx in repo_ctx.workflows:
            raw_findings = waste_analyzer.analyze_workflow(wf_ctx, repo_ctx)
            for finding in raw_findings:
                assessed = risk_analyzer.assess(finding, wf_ctx, repo_ctx)
                enriched = evidence_engine.enrich(assessed, wf_ctx, repo_ctx)
                findings.append(enriched)

    return AnalysisReport(
        target=str(target),
        workflows_scanned=sum(map(len, groups.values())),
        findings=findings,
        errors=errors,
    )
