"""Modelos financeiros imutáveis e trilha de evidências do CI Cost Guardian.

Separa estritamente:
- EstimatedCost: estimativa calculada (estática, projeção ou rateio).
- ObservedUsage: consumo efetivamente observado em execuções e jobs.
- BilledCost: valores efetivamente reportados pela API de faturamento.
- CostEvidence: origem, período, método de cálculo, catálogo e limitações.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Literal

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import freeze_value

CostConfidence = Literal["high", "medium", "low", "unavailable"]
BillingStatus = Literal["available", "partial", "unavailable"]
BillingScope = Literal["organization", "user", "enterprise", "repository", "unavailable"]
RunnerCategory = Literal["ubuntu", "windows", "macos", "larger", "self_hosted", "unknown"]
EstimationBasis = Literal["static_estimate", "observed_usage_projection", "prorated_allocation"]
DivergenceDirection = Literal["increases_billed", "decreases_billed", "neutral", "unknown"]


def ensure_utc_datetime(dt: datetime, field_name: str) -> datetime:
    """Garante que o datetime possui timezone explícito e normaliza para UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(
            tr(
                f"{field_name} requires an explicit time zone.",
                f"{field_name} deve possuir timezone explícito (UTC).",
            )
        )
    return dt.astimezone(UTC)


def _validate_non_negative(value: Decimal | int | None, field_name: str) -> None:
    """Validate counts as integers and all financial measurements as finite Decimals."""
    if value is None:
        return
    if type(value) not in (int, Decimal) or isinstance(value, Decimal) and not value.is_finite():
        raise ValueError(
            tr(
                f"Invalid numeric value for {field_name}.",
                f"Valor numérico inválido para {field_name}.",
            )
        )
    if value < 0:
        raise ValueError(
            tr(
                f"{field_name} cannot be negative ({value}).",
                f"{field_name} não pode ser negativo (recebido: {value}).",
            )
        )


def validate_decimal(value: Decimal | None, field_name: str) -> None:
    """Reject lossy float conversion and non-finite monetary amounts."""
    if value is not None and not isinstance(value, Decimal):
        raise ValueError(tr(f"{field_name} requires Decimal.", f"{field_name} exige Decimal."))
    _validate_non_negative(value, field_name)


@dataclass(frozen=True, slots=True)
class TimePeriod:
    """Intervalo temporal explícito em UTC para coleta e cálculo de custos."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        utc_start = ensure_utc_datetime(self.start, "start")
        utc_end = ensure_utc_datetime(self.end, "end")
        if utc_end < utc_start:
            raise ValueError(
                tr(
                    "The end must be at or after the start.",
                    "TimePeriod.end deve ser maior ou igual a TimePeriod.start.",
                )
            )
        object.__setattr__(self, "start", utc_start)
        object.__setattr__(self, "end", utc_end)


@dataclass(frozen=True, slots=True)
class CostEvidence:
    """Rastreabilidade completa para reprodução de cálculos de uso e custo."""

    source: str
    provider: str
    period: TimePeriod | None
    collected_at: datetime
    calculation_method: str
    confidence: CostConfidence
    pricing_catalog_version: str | None = None
    missing_data: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        utc_collected = ensure_utc_datetime(self.collected_at, "collected_at")
        object.__setattr__(self, "collected_at", utc_collected)
        object.__setattr__(self, "missing_data", tuple(self.missing_data))
        object.__setattr__(self, "limitations", tuple(self.limitations))
        object.__setattr__(self, "assumptions", tuple(self.assumptions))
        object.__setattr__(self, "source_refs", tuple(self.source_refs))
        object.__setattr__(self, "metadata", freeze_value(dict(self.metadata)))


@dataclass(frozen=True, slots=True)
class RunnerUsageBreakdown:
    """Consumo observado agregado por categoria e label de runner."""

    runner_category: RunnerCategory
    runner_label: str
    raw_duration_seconds: Decimal
    rounded_billable_minutes: int
    job_count: int
    cancelled_job_count: int = 0
    is_billable_candidate: bool = True

    def __post_init__(self) -> None:
        validate_decimal(self.raw_duration_seconds, "raw_duration_seconds")
        _validate_non_negative(self.rounded_billable_minutes, "rounded_billable_minutes")
        _validate_non_negative(self.job_count, "job_count")
        _validate_non_negative(self.cancelled_job_count, "cancelled_job_count")
        if self.cancelled_job_count > self.job_count:
            raise ValueError(
                tr(
                    "Cancelled job count exceeds total job count.",
                    "cancelled_job_count não pode exceder job_count.",
                )
            )


@dataclass(frozen=True, slots=True)
class ObservedUsage:
    """Consumo efetivamente observado via histórico de execuções e jobs."""

    provider: str
    repository: str
    period: TimePeriod
    total_runs: int
    completed_runs: int
    cancelled_runs: int
    deduplicated_runs: int
    total_jobs: int
    parallel_job_runs: int
    wall_clock_seconds: Decimal
    total_job_seconds: Decimal
    total_rounded_minutes: int
    evidence: CostEvidence
    by_runner: tuple[RunnerUsageBreakdown, ...] = ()

    def __post_init__(self) -> None:
        for name, val in (
            ("total_runs", self.total_runs),
            ("completed_runs", self.completed_runs),
            ("cancelled_runs", self.cancelled_runs),
            ("deduplicated_runs", self.deduplicated_runs),
            ("total_jobs", self.total_jobs),
            ("parallel_job_runs", self.parallel_job_runs),
            ("wall_clock_seconds", self.wall_clock_seconds),
            ("total_job_seconds", self.total_job_seconds),
            ("total_rounded_minutes", self.total_rounded_minutes),
        ):
            _validate_non_negative(val, name)
        object.__setattr__(self, "by_runner", tuple(self.by_runner))


@dataclass(frozen=True, slots=True)
class EstimatedCost:
    """Custo estimado ou projetado; nunca deve ser tratado como cobrança real."""

    provider: str
    currency: str
    estimated_amount: Decimal | None
    pricing_catalog_version: str
    basis: EstimationBasis
    evidence: CostEvidence
    estimated_minutes: Decimal | None = None
    applied_multiplier: Decimal | None = None
    unit_rate: Decimal | None = None
    is_prorated: bool = False

    def __post_init__(self) -> None:
        validate_decimal(self.estimated_amount, "estimated_amount")
        validate_decimal(self.estimated_minutes, "estimated_minutes")
        validate_decimal(self.applied_multiplier, "applied_multiplier")
        validate_decimal(self.unit_rate, "unit_rate")
        if self.basis == "prorated_allocation" and not self.is_prorated:
            object.__setattr__(self, "is_prorated", True)


@dataclass(frozen=True, slots=True)
class BilledCost:
    """Dados financeiros efetivamente reportados pela API de faturamento do provedor.

    Diferencia explicitamente `gross_amount`, `discount_amount`, `net_amount`,
    franquias incluídas (`included_allowance_*`), créditos (`credits_applied`) e
    `effective_paid_amount` (que nunca é inferido automaticamente de `net_amount`).
    """

    provider: str
    scope: BillingScope
    status: BillingStatus
    currency: str = "USD"
    gross_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    net_amount: Decimal | None = None
    included_allowance_minutes: Decimal | None = None
    included_allowance_used_minutes: Decimal | None = None
    credits_applied: Decimal | None = None
    effective_paid_amount: Decimal | None = None
    unavailable_reason: str | None = None
    evidence: CostEvidence | None = None

    def __post_init__(self) -> None:
        for name, val in (
            ("gross_amount", self.gross_amount),
            ("discount_amount", self.discount_amount),
            ("net_amount", self.net_amount),
            ("included_allowance_minutes", self.included_allowance_minutes),
            ("included_allowance_used_minutes", self.included_allowance_used_minutes),
            ("credits_applied", self.credits_applied),
            ("effective_paid_amount", self.effective_paid_amount),
        ):
            validate_decimal(val, name)

        if self.status == "available" and self.evidence is None:
            raise ValueError(
                tr(
                    "Available billing requires evidence.",
                    "BilledCost com status 'available' exige CostEvidence explícita.",
                )
            )
        if self.status == "unavailable" and not self.unavailable_reason:
            raise ValueError(
                tr(
                    "Unavailable billing requires a reason.",
                    "BilledCost com status 'unavailable' exige `unavailable_reason` explícito.",
                )
            )


@dataclass(frozen=True, slots=True)
class CostDivergenceReason:
    """Explicação objetiva de por que estimado, observado e faturado diferem."""

    code: str
    description: str
    impact_direction: DivergenceDirection = "unknown"


@dataclass(frozen=True, slots=True)
class CostReconciliation:
    """Visão consolidada que separa estimativa, consumo observado e cobrança real."""

    estimated: EstimatedCost | None = None
    observed: ObservedUsage | None = None
    billed: BilledCost | None = None
    divergences: tuple[CostDivergenceReason, ...] = ()
    evidence: CostEvidence | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "divergences", tuple(self.divergences))
