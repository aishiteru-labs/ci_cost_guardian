"""Testes dos modelos financeiros imutáveis e do protocolo UsageProvider."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

import pytest

from ci_cost_guardian.cost_models import (
    BilledCost,
    CostDivergenceReason,
    CostEvidence,
    CostReconciliation,
    EstimatedCost,
    ObservedUsage,
    RunnerUsageBreakdown,
    TimePeriod,
)
from ci_cost_guardian.providers.base import (
    BillingFetchResult,
    FetchMetadata,
    ProviderAuthError,
    ProviderPermissionError,
    ProviderRateLimitError,
    RateLimitInfo,
    RawBillingUsageItem,
    RawRunTiming,
    RawWorkflowJob,
    RawWorkflowRun,
    UsageFetchResult,
    UsageProvider,
)


def _utc(year: int, month: int, day: int, hour: int = 0) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


def test_time_period_exige_timezone_e_normaliza_para_utc() -> None:
    naive = datetime(2026, 12, 1, 10, 0)
    aware = _utc(2026, 12, 2, 10)
    with pytest.raises(ValueError, match="timezone"):
        TimePeriod(start=naive, end=aware)

    brt = timezone(timedelta(hours=-3))
    start_brt = datetime(2026, 12, 1, 9, 0, tzinfo=brt)
    end_brt = datetime(2026, 12, 1, 12, 0, tzinfo=brt)
    period = TimePeriod(start=start_brt, end=end_brt)
    assert period.start == _utc(2026, 12, 1, 12)
    assert period.end == _utc(2026, 12, 1, 15)

    with pytest.raises(ValueError, match="maior ou igual"):
        TimePeriod(start=end_brt, end=start_brt)


def test_cost_evidence_e_modelos_sao_realmente_imutaveis() -> None:
    period = TimePeriod(start=_utc(2026, 12, 1), end=_utc(2026, 12, 15))
    evidence = CostEvidence(
        source="github_billing_usage_api",
        provider="github",
        period=period,
        collected_at=_utc(2026, 12, 15, 18),
        calculation_method="direct_billing_api_aggregation",
        confidence="high",
        pricing_catalog_version="github-actions-2026.12",
        missing_data=(),
        limitations=("Enhanced Billing Platform required",),
        assumptions=("Net amount does not reflect organization-level invoice credits.",),
        source_refs=("/organizations/example/settings/billing/usage",),
        metadata={"api_version": "2026-03-10"},
    )

    with pytest.raises(FrozenInstanceError):
        evidence.confidence = "low"  # type: ignore[misc]

    with pytest.raises(TypeError):
        evidence.metadata["extra"] = "mutated"  # type: ignore[index]


def test_estimated_observed_e_billed_nao_misturam_estimativa_com_cobranca() -> None:
    period = TimePeriod(start=_utc(2026, 12, 1), end=_utc(2026, 12, 15))
    est_ev = CostEvidence(
        source="static_yaml_and_usage_projection",
        provider="github",
        period=period,
        collected_at=_utc(2026, 12, 15, 18),
        calculation_method="prorated_by_observed_billable_minutes",
        confidence="medium",
        pricing_catalog_version="github-actions-2026.12",
    )
    est = EstimatedCost(
        provider="github",
        currency="USD",
        estimated_amount=Decimal("1.60"),
        pricing_catalog_version="github-actions-2026.12",
        basis="prorated_allocation",
        estimated_minutes=Decimal(200),
        applied_multiplier=Decimal(1),
        unit_rate=Decimal("0.008"),
        evidence=est_ev,
    )
    assert est.is_prorated is True

    obs = ObservedUsage(
        provider="github",
        repository="aishiteru-labs/ci_cost_guardian",
        period=period,
        total_runs=10,
        completed_runs=9,
        cancelled_runs=1,
        deduplicated_runs=1,
        total_jobs=22,
        parallel_job_runs=4,
        wall_clock_seconds=Decimal(1800),
        total_job_seconds=Decimal(4200),
        total_rounded_minutes=80,
        by_runner=(
            RunnerUsageBreakdown(
                runner_category="ubuntu",
                runner_label="ubuntu-latest",
                raw_duration_seconds=Decimal(4200),
                rounded_billable_minutes=80,
                job_count=22,
                cancelled_job_count=2,
                is_billable_candidate=False,
            ),
        ),
        evidence=est_ev,
    )
    assert obs.by_runner[0].is_billable_candidate is False

    # BilledCost diferencia gross, discount, net, franquia e créditos,
    # sem preencher effective_paid_amount automaticamente com net_amount.
    billed = BilledCost(
        provider="github",
        scope="organization",
        status="available",
        currency="USD",
        gross_amount=Decimal("12.00"),
        discount_amount=Decimal("4.00"),
        net_amount=Decimal("8.00"),
        included_allowance_minutes=Decimal(2000),
        included_allowance_used_minutes=Decimal(500),
        credits_applied=Decimal("3.00"),
        effective_paid_amount=None,
        evidence=est_ev,
    )
    assert billed.net_amount == Decimal("8.00")
    assert billed.effective_paid_amount is None

    reconciliation = CostReconciliation(
        estimated=est,
        observed=obs,
        billed=billed,
        divergences=(
            CostDivergenceReason(
                code="PARALLEL_JOBS",
                description="Soma da duração dos jobs supera o tempo de parede.",
                impact_direction="increases_billed",
            ),
        ),
        evidence=est_ev,
    )
    assert len(reconciliation.divergences) == 1


def test_billed_cost_validacoes_de_status_e_negativos() -> None:
    with pytest.raises(ValueError, match="unavailable_reason"):
        BilledCost(provider="github", scope="unavailable", status="unavailable")

    with pytest.raises(ValueError, match="CostEvidence"):
        BilledCost(provider="github", scope="organization", status="available")

    with pytest.raises(ValueError, match="negativo"):
        BilledCost(
            provider="github",
            scope="unavailable",
            status="unavailable",
            unavailable_reason="403 Forbidden",
            net_amount=Decimal("-1.00"),
        )


def test_protocolo_usage_provider_com_cliente_simulado_offline() -> None:
    class FakeGitHubProvider:
        provider_name = "github"

        def fetch_workflow_usage(
            self,
            owner: str,
            repo: str,
            period: TimePeriod,
            *,
            max_pages: int = 10,
        ) -> UsageFetchResult:
            run = RawWorkflowRun(
                run_id=101,
                run_attempt=1,
                workflow_id=1,
                workflow_path=".github/workflows/ci.yml",
                name="CI",
                event="pull_request",
                status="completed",
                conclusion="success",
                created_at=period.start,
                run_started_at=period.start,
                updated_at=period.end,
            )
            job = RawWorkflowJob(
                job_id=501,
                run_id=101,
                run_attempt=1,
                name="test",
                status="completed",
                conclusion="success",
                started_at=period.start,
                completed_at=period.end,
                runner_name="GitHub Actions 2",
                labels=("ubuntu-latest",),
            )
            timing = RawRunTiming(run_id=101, run_duration_ms=60_000, billable_ms_by_os={"UBUNTU": 60_000})
            meta = FetchMetadata(
                collected_at=period.end,
                pages_fetched=1,
                truncated=False,
                rate_limit=RateLimitInfo(limit=5000, remaining=4997, reset_at=period.end),
                endpoints_called=(f"/repos/{owner}/{repo}/actions/runs",),
            )
            return UsageFetchResult(
                runs=(run,),
                jobs=(job,),
                timings=(timing,),
                metadata=meta,
            )

        def fetch_billing_usage(
            self,
            scope: Literal["organization", "user", "enterprise"],
            account: str,
            period: TimePeriod,
        ) -> BillingFetchResult:
            item = RawBillingUsageItem(
                date="2026-12-10",
                product="Actions",
                sku="Actions Linux",
                quantity=Decimal(100),
                unit_type="minutes",
                price_per_unit=Decimal("0.008"),
                gross_amount=Decimal("0.80"),
                discount_amount=Decimal("0.00"),
                net_amount=Decimal("0.80"),
                organization_name=account,
                repository_name=f"{account}/ci_cost_guardian",
            )
            return BillingFetchResult(
                status="available",
                scope=scope,
                items=(item,),
                metadata=FetchMetadata(collected_at=period.end, pages_fetched=1),
            )

    provider: UsageProvider = FakeGitHubProvider()
    assert isinstance(provider, UsageProvider)

    period = TimePeriod(start=_utc(2026, 12, 1), end=_utc(2026, 12, 15))
    usage = provider.fetch_workflow_usage("aishiteru-labs", "ci_cost_guardian", period)
    billing = provider.fetch_billing_usage("organization", "aishiteru-labs", period)

    assert len(usage.runs) == 1
    assert usage.timings[0].billable_ms_by_os["UBUNTU"] == 60_000
    assert billing.items[0].net_amount == Decimal("0.80")

    # Garante que a hierarquia de exceções preserva atributos de rate limit e herança
    rate_err = ProviderRateLimitError("429", retry_after_seconds=30)
    assert rate_err.retry_after_seconds == 30
    assert isinstance(ProviderAuthError("401"), Exception)
    assert isinstance(ProviderPermissionError("403"), Exception)
