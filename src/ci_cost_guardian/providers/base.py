"""Contratos base, DTOs imutáveis e exceções para provedores de uso e faturamento."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Literal, Protocol, runtime_checkable

from ci_cost_guardian.cost_models import (
    BillingStatus,
    TimePeriod,
    ensure_utc_datetime,
    validate_decimal,
)
from ci_cost_guardian.models import freeze_value


class ProviderError(RuntimeError):
    """Erro base para falhas na consulta a provedores externos."""


class ProviderAuthError(ProviderError):
    """Falha de autenticação (ex.: HTTP 401 ou token inválido/ausente)."""


class ProviderPermissionError(ProviderError):
    """Ausência de permissão necessária (ex.: HTTP 403 em Billing API)."""


class ProviderRateLimitError(ProviderError):
    """Limite de requisições excedido (HTTP 429 ou X-RateLimit-Remaining == 0)."""

    def __init__(self, message: str, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ProviderUnavailableError(ProviderError):
    """API ou recurso indisponível (HTTP 404/5xx ou falha de rede)."""


@dataclass(frozen=True, slots=True)
class RateLimitInfo:
    """Metadados de rate limit retornados pelo provedor."""

    limit: int | None = None
    remaining: int | None = None
    reset_at: datetime | None = None
    retry_after_seconds: int | None = None

    def __post_init__(self) -> None:
        if self.reset_at is not None:
            object.__setattr__(self, "reset_at", ensure_utc_datetime(self.reset_at, "reset_at"))


@dataclass(frozen=True, slots=True)
class FetchMetadata:
    """Metadados operacionais da coleta para auditoria e controle de paginação."""

    collected_at: datetime
    pages_fetched: int = 0
    truncated: bool = False
    rate_limit: RateLimitInfo | None = None
    endpoints_called: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "collected_at", ensure_utc_datetime(self.collected_at, "collected_at")
        )
        object.__setattr__(self, "endpoints_called", tuple(self.endpoints_called))


@dataclass(frozen=True, slots=True)
class RawWorkflowRun:
    """Representação normalizada de uma execução de workflow retornada pela API."""

    run_id: int
    run_attempt: int
    workflow_id: int | None
    workflow_path: str | None
    name: str | None
    event: str
    status: str
    conclusion: str | None
    created_at: datetime
    run_started_at: datetime | None
    updated_at: datetime | None
    html_url: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "created_at", ensure_utc_datetime(self.created_at, "created_at"))
        if self.run_started_at is not None:
            object.__setattr__(
                self,
                "run_started_at",
                ensure_utc_datetime(self.run_started_at, "run_started_at"),
            )
        if self.updated_at is not None:
            object.__setattr__(
                self, "updated_at", ensure_utc_datetime(self.updated_at, "updated_at")
            )


@dataclass(frozen=True, slots=True)
class RawWorkflowJob:
    """Representação normalizada de um job pertencente a um workflow run."""

    job_id: int
    run_id: int
    run_attempt: int
    name: str
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None
    runner_name: str | None = None
    runner_group_name: str | None = None
    labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.started_at is not None:
            object.__setattr__(
                self, "started_at", ensure_utc_datetime(self.started_at, "started_at")
            )
        if self.completed_at is not None:
            object.__setattr__(
                self,
                "completed_at",
                ensure_utc_datetime(self.completed_at, "completed_at"),
            )
        object.__setattr__(self, "labels", tuple(self.labels))


@dataclass(frozen=True, slots=True)
class RawRunTiming:
    """Tempo de execução e milissegundos faturáveis por SO (sem multiplicadores)."""

    run_id: int
    run_duration_ms: int | None = None
    billable_ms_by_os: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "billable_ms_by_os", freeze_value(dict(self.billable_ms_by_os)))


@dataclass(frozen=True, slots=True)
class RawBillingUsageItem:
    """Item bruto retornado pela API de uso de faturamento do provedor."""

    date: str
    product: str
    sku: str
    quantity: Decimal
    unit_type: str
    price_per_unit: Decimal | None = None
    gross_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    net_amount: Decimal | None = None
    organization_name: str | None = None
    repository_name: str | None = None

    def __post_init__(self) -> None:
        """Require exact nonnegative API quantities and amounts."""
        for key in ("quantity", "price_per_unit", "gross_amount", "discount_amount", "net_amount"):
            validate_decimal(getattr(self, key), key)


@dataclass(frozen=True, slots=True)
class UsageFetchResult:
    """Resultado consolidado da coleta de execuções, jobs e timings."""

    runs: tuple[RawWorkflowRun, ...]
    jobs: tuple[RawWorkflowJob, ...]
    timings: tuple[RawRunTiming, ...]
    metadata: FetchMetadata

    def __post_init__(self) -> None:
        object.__setattr__(self, "runs", tuple(self.runs))
        object.__setattr__(self, "jobs", tuple(self.jobs))
        object.__setattr__(self, "timings", tuple(self.timings))


@dataclass(frozen=True, slots=True)
class BillingFetchResult:
    """Resultado da consulta de faturamento, com degradação explícita se indisponível."""

    status: BillingStatus
    scope: Literal["organization", "user", "enterprise"]
    items: tuple[RawBillingUsageItem, ...]
    metadata: FetchMetadata
    unavailable_reason: str | None = None
    access_denied: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))


@runtime_checkable
class UsageProvider(Protocol):
    """Protocolo para coleta somente leitura de uso observado e faturamento."""

    provider_name: str

    def fetch_workflow_usage(
        self,
        owner: str,
        repo: str,
        period: TimePeriod,
        *,
        max_pages: int = 10,
    ) -> UsageFetchResult:
        """Coleta runs, jobs e timings no período informado."""
        ...

    def fetch_billing_usage(
        self,
        scope: Literal["organization", "user", "enterprise"],
        account: str,
        period: TimePeriod,
    ) -> BillingFetchResult:
        """Coleta itens de faturamento do provedor no escopo informado."""
        ...
