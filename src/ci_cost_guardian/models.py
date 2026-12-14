"""Modelos de dados e contratos imutáveis do CI Cost Guardian (v0.2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

Category = Literal[
    "config_verifiable",
    "contextual_heuristic",
    "preventive",
    "informational",
]
Severity = Literal["high", "medium", "low", "info"]
Confidence = Literal["high", "medium", "low"]
ChangeRisk = Literal["safe", "moderate", "high"]


def freeze_value(value: Any) -> Any:
    """Congela recursivamente dicionários e listas em MappingProxyType e tuplas."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: freeze_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, set):
        return frozenset(freeze_value(item) for item in value)
    return value


@dataclass(slots=True)
class ConcurrencyConfig:
    """Representa um bloco `concurrency` no nível do workflow ou do job."""

    group: str | None = None
    cancel_in_progress: bool | str | None = None
    line_number: int | None = None
    raw: dict[str, Any] | str | None = None


@dataclass(slots=True)
class TriggerConfig:
    """Representa um evento em `on:` preservando seus filtros."""

    event: str
    branches: list[str] | None = None
    branches_ignore: list[str] | None = None
    tags: list[str] | None = None
    tags_ignore: list[str] | None = None
    paths: list[str] | None = None
    paths_ignore: list[str] | None = None
    types: list[str] | None = None
    line_number: int | None = None
    raw: Any = None


@dataclass(slots=True)
class Step:
    """Representa um step individual dentro de um job."""

    name: str | None = None
    uses: str | None = None
    run: str | None = None
    with_args: dict[str, Any] = field(default_factory=dict)
    line_number: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Job:
    """Representa um job de GitHub Actions preservando contexto completo."""

    id: str
    name: str | None = None
    runs_on: str | list[str] | dict[str, Any] | None = None
    uses: str | None = None
    if_condition: str | bool | None = None
    steps: list[Step] = field(default_factory=list)
    strategy_matrix: dict[str, Any] | None = None
    concurrency: ConcurrencyConfig | None = None
    timeout_minutes: int | float | str | None = None
    container: str | dict[str, Any] | None = None
    services: dict[str, Any] = field(default_factory=dict)
    line_number: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    needs: list[str] = field(default_factory=list)
    environment: str | dict[str, Any] | None = None
    strategy_fail_fast: bool | str | None = None

    @property
    def is_reusable_call(self) -> bool:
        """Indica se o job chama um workflow reutilizável (`jobs.<id>.uses`)."""
        return self.uses is not None


@dataclass(slots=True)
class Workflow:
    """Representação normalizada de um arquivo de workflow do GitHub Actions."""

    file_path: str
    name: str | None = None
    triggers: dict[str, TriggerConfig] = field(default_factory=dict)
    concurrency: ConcurrencyConfig | None = None
    jobs: dict[str, Job] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    raw_lines: tuple[str, ...] = ()
    node_spans: dict[str, tuple[int, int]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EvidenceLocation:
    """Localização verificável de uma evidência extraída do arquivo YAML."""

    file_path: str
    yaml_path: str
    line_start: int | None = None
    line_end: int | None = None
    snippet: str = ""


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """Conjunto estruturado e imutável de evidências, fatos derivados e premissas."""

    summary: str
    locations: tuple[EvidenceLocation, ...] = ()
    derived_facts: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    assumptions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "locations", tuple(self.locations))
        object.__setattr__(self, "assumptions", tuple(self.assumptions))
        object.__setattr__(self, "derived_facts", freeze_value(dict(self.derived_facts)))


@dataclass(slots=True)
class Finding:
    """Resultado auditável emitido por uma regra de análise."""

    rule_id: str
    category: Category
    severity: Severity
    confidence: Confidence
    file_path: str
    location: str
    line_number: int | None
    evidence: str
    title: str
    explanation: str
    suggestion: str
    change_risk: ChangeRisk = "safe"
    risk_notes: str = ""
    expected_impact: str = ""
    validation_steps: tuple[str, ...] = ()
    evidence_bundle: EvidenceBundle | None = None


@dataclass(frozen=True, slots=True)
class TriggerProfile:
    """Perfil imutável de gatilhos normalizados de um workflow."""

    events: tuple[str, ...] = ()
    has_push: bool = False
    has_pull_request: bool = False
    has_pull_request_target: bool = False
    has_schedule: bool = False
    has_workflow_dispatch: bool = False
    has_release: bool = False
    has_workflow_call: bool = False
    push_branches: tuple[str, ...] = ()
    push_branches_ignore: tuple[str, ...] = ()
    push_tags: tuple[str, ...] = ()
    push_tags_ignore: tuple[str, ...] = ()
    push_paths: tuple[str, ...] = ()
    push_paths_ignore: tuple[str, ...] = ()
    pr_branches: tuple[str, ...] = ()
    pr_branches_ignore: tuple[str, ...] = ()
    pr_paths: tuple[str, ...] = ()
    pr_paths_ignore: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MatrixProfile:
    """Perfil imutável de matriz de execução de um job."""

    is_matrix: bool = False
    is_dynamic: bool = False
    effective_combinations: int | None = None
    fail_fast: bool | str | None = None
    dynamic_reason: str | None = None


@dataclass(frozen=True, slots=True)
class DependencyGraph:
    """Grafo imutável de dependências `needs` entre os jobs de um workflow."""

    edges: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))
    missing_dependencies: tuple[tuple[str, str], ...] = ()
    cycles: tuple[tuple[str, ...], ...] = ()
    invalid_needs_jobs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "edges", freeze_value(dict(self.edges)))
        object.__setattr__(self, "missing_dependencies", tuple(self.missing_dependencies))
        object.__setattr__(self, "cycles", tuple(tuple(c) for c in self.cycles))
        object.__setattr__(self, "invalid_needs_jobs", tuple(self.invalid_needs_jobs))

    @property
    def is_valid(self) -> bool:
        """Indica se todas as referências `needs` são válidas e acíclicas."""
        return (
            not self.missing_dependencies
            and not self.cycles
            and not self.invalid_needs_jobs
        )


@dataclass(frozen=True, slots=True)
class JobContext:
    """Contexto imutável derivado de um job individual."""

    job: Job
    needs: tuple[str, ...] = ()
    has_environment: bool = False
    environment_name: str | None = None
    is_deploy_like: bool = False
    matrix: MatrixProfile = field(default_factory=MatrixProfile)
    ecosystems: tuple[str, ...] = ()
    has_cache: bool = False
    has_path_filter_step: bool = False
    uses_event_name_condition: bool = False


@dataclass(frozen=True, slots=True)
class WorkflowContext:
    """Contexto imutável derivado de um workflow completo."""

    workflow: Workflow
    triggers: TriggerProfile = field(default_factory=TriggerProfile)
    jobs: Mapping[str, JobContext] = field(default_factory=lambda: MappingProxyType({}))
    dependency_graph: DependencyGraph = field(default_factory=DependencyGraph)
    has_environment: bool = False
    is_deploy_like: bool = False
    reusable_calls: tuple[str, ...] = ()
    has_path_filter_step: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "reusable_calls", tuple(self.reusable_calls))
        if not isinstance(self.jobs, MappingProxyType):
            object.__setattr__(self, "jobs", MappingProxyType(dict(self.jobs)))


@dataclass(frozen=True, slots=True)
class RepositoryContext:
    """Visão imutável consolidada de todos os workflows válidos do repositório."""

    target: str
    workflows: tuple[WorkflowContext, ...] = ()
    workflows_by_path: Mapping[str, WorkflowContext] = field(
        default_factory=lambda: MappingProxyType({})
    )
    reusable_targets: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    unresolved_reusable_calls: tuple[tuple[str, str], ...] = ()
    parse_error_count: int = 0
    is_partial: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "workflows", tuple(self.workflows))
        object.__setattr__(
            self, "unresolved_reusable_calls", tuple(self.unresolved_reusable_calls)
        )
        if not isinstance(self.workflows_by_path, MappingProxyType):
            object.__setattr__(
                self,
                "workflows_by_path",
                MappingProxyType(dict(self.workflows_by_path)),
            )
        if not isinstance(self.reusable_targets, MappingProxyType):
            frozen_targets = {k: tuple(v) for k, v in self.reusable_targets.items()}
            object.__setattr__(
                self,
                "reusable_targets",
                MappingProxyType(frozen_targets),
            )


@dataclass(slots=True)
class AnalysisError:
    """Erro não-fatal ocorrido ao ler ou interpretar um arquivo de workflow."""

    file_path: str
    message: str


@dataclass(slots=True)
class AnalysisReport:
    """Resultado agregado da execução do motor sobre um ou mais workflows."""

    target: str
    workflows_scanned: int
    findings: list[Finding] = field(default_factory=list)
    errors: list[AnalysisError] = field(default_factory=list)
