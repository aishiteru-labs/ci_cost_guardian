"""Motor de análise do CI Cost Guardian (independente de interface)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from time import perf_counter

from ci_cost_guardian.analyzers.circle import analyze_circle
from ci_cost_guardian.analyzers.gitlab import analyze_gitlab
from ci_cost_guardian.analyzers.risk import RiskAnalyzer
from ci_cost_guardian.analyzers.waste import WasteAnalyzer
from ci_cost_guardian.context import WORKFLOW_ROOTS, build_repository_context
from ci_cost_guardian.evidence import EvidenceEngine
from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import AnalysisError, AnalysisReport, Finding, Workflow
from ci_cost_guardian.parser import WorkflowParseError, is_circle, read_workflow
from ci_cost_guardian.rules import get_default_contextual_rules, get_default_rules
from ci_cost_guardian.rules.base import ContextualRule, Rule

WORKFLOW_EXTENSIONS = {".yml", ".yaml"}


def discover_workflow_files(target: str | Path) -> list[Path]:
    """Localiza arquivos YAML de workflows a partir de um arquivo, pasta ou raiz de repo."""
    path = Path(target)
    if not path.exists() or path.is_symlink() or not (path.is_dir() or path.is_file()):
        raise FileNotFoundError(
            tr(f"Invalid or missing target: {target}", f"Caminho inválido ou inexistente: {target}")
        )
    if path.is_file():
        return [path]

    roots = [path / forge / "workflows" for forge in WORKFLOW_ROOTS]
    gitlab = path / ".gitlab-ci.yml"
    circle = path / ".circleci" / "config.yml"
    files = [
        p
        for p in (gitlab, circle)
        if not p.parent.is_symlink() and not p.is_symlink() and p.is_file()
    ]
    directories = [
        p for p in roots if not p.parent.is_symlink() and not p.is_symlink() and p.is_dir()
    ]
    if (
        not files
        and not directories
        and not any(p.is_symlink() or p.parent.is_symlink() for p in [*roots, gitlab, circle])
    ):
        directories = [path]
    for directory in directories:
        for candidate in sorted(directory.iterdir()):
            if (
                candidate.suffix.lower() in WORKFLOW_EXTENSIONS
                and not candidate.is_symlink()
                and candidate.is_file()
            ):
                files.append(candidate)
    return files


def analyze_path(
    target: str | Path,
    rules: Sequence[Rule] | None = None,
    contextual_rules: Sequence[ContextualRule] | None = None,
    *,
    repository: str | None = None,
    parse_times: list[float] | None = None,
    sources: dict[str, tuple[Workflow, str]] | None = None,
) -> AnalysisReport:
    """Analyze each forge in isolation. Optional collectors retain parse times and source snapshots for local reports."""
    active_local = list(rules) if rules is not None else get_default_rules(repository)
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

    isolated: list[Workflow] = []
    for wf_path in files:
        started = perf_counter()
        try:
            parsed, source = read_workflow(wf_path)
            if sources is not None:
                sources[str(wf_path)] = (parsed, source)
            if wf_path.name == ".gitlab-ci.yml" or is_circle(wf_path):
                isolated.append(parsed)
            else:
                groups.setdefault(wf_path.parent, []).append(parsed)
        except WorkflowParseError as exc:
            error = AnalysisError(file_path=str(wf_path), message=str(exc))
            errors.append(error)
            group_errors.setdefault(wf_path.parent, []).append(error)
        finally:
            if parse_times is not None:
                parse_times.append((perf_counter() - started) * 1000)

    waste_analyzer = WasteAnalyzer(
        local_rules=active_local,
        contextual_rules=active_contextual,
    )
    risk_analyzer = RiskAnalyzer()
    evidence_engine = EvidenceEngine()

    findings: list[Finding] = []
    if rules is None and contextual_rules is None:
        for workflow in isolated:
            analyze = analyze_circle if is_circle(workflow.file_path) else analyze_gitlab
            findings.extend(analyze(workflow))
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
        workflows_scanned=len(isolated) + sum(map(len, groups.values())),
        findings=findings,
        errors=errors,
    )
