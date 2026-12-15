from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from ci_cost_guardian.analyzers.usage import GitHubUsageAnalyzer, classify_runner
from ci_cost_guardian.cost_models import BilledCost, TimePeriod
from ci_cost_guardian.pricing import CostCalculator, PricingCatalog, Rate, reconcile
from ci_cost_guardian.providers.base import (
    FetchMetadata,
    RawWorkflowJob,
    RawWorkflowRun,
    UsageFetchResult,
)

T = datetime(2026, 1, 1, tzinfo=UTC)
P = TimePeriod(T - timedelta(days=1), T + timedelta(days=1))


@pytest.fixture
def batch():
    run = RawWorkflowRun(1, 1, 2, None, "ci", "push", "completed", "success", P.start, P.start, T)
    retry = replace(run, run_attempt=2, run_started_at=T, conclusion="cancelled")
    a = RawWorkflowJob(
        11,
        1,
        1,
        "a",
        "completed",
        "success",
        P.start,
        P.start + timedelta(seconds=60),
        labels=("ubuntu-latest",),
    )
    b = replace(
        a,
        job_id=12,
        completed_at=a.completed_at + timedelta(microseconds=1),
        labels=("windows-2025",),
    )
    c = replace(
        a,
        run_attempt=2,
        started_at=T,
        completed_at=T + timedelta(seconds=3),
        conclusion="cancelled",
    )
    return UsageFetchResult((run, retry, run), (a, b, c, a), (), FetchMetadata(P.end))


def analyze(data):
    return GitHubUsageAnalyzer().analyze(data, "a/b", P)


def test_parallel_and_retries(batch):
    obs = analyze(batch)
    assert (obs.total_runs, obs.completed_runs, obs.cancelled_runs, obs.deduplicated_runs) == (
        2,
        1,
        1,
        1,
    )
    assert obs.parallel_job_runs == 1 and obs.total_jobs == 3
    assert obs.total_job_seconds == D("123.000001") and obs.wall_clock_seconds == D("63.000001")
    assert obs.total_rounded_minutes == 4 and obs.by_runner[0].cancelled_job_count == 1
    assert obs.evidence.metadata["duplicate_jobs"] == 1
    assert analyze(replace(batch, jobs=batch.jobs[::-1])) == obs


@pytest.mark.parametrize(
    "labels,expected",
    [
        (("self-hosted", "windows-latest"), "self_hosted"),
        (("ubuntu-24.04-arm",), "ubuntu"),
        (("windows-latest",), "windows"),
        (("macos-15",), "macos"),
        (("macos-15-xlarge",), "larger"),
        (("linux_8_core",), "larger"),
        (("custom",), "unknown"),
        ((), "unknown"),
    ],
)
def test_labels(labels, expected):
    assert classify_runner(labels)[0] == expected


def test_tariff_change_allowance_credits(batch):
    obs = analyze(batch)
    calc = CostCalculator()
    assert calc.estimate(obs).estimated_amount == D(".046")
    assert calc.estimate(obs, allowance_minutes=D(3), credits=D(".005")).estimated_amount == D(
        ".017"
    )
    assert calc.estimate(obs, credits=D(100)).estimated_amount == 0
    assert calc.estimate(obs, public=True).estimated_amount == 0
    estimate = calc.estimate(obs, allowance_usd=D(".025"), credits=D(".004"))
    assert estimate.estimated_amount == D(".017")
    assert estimate.evidence.metadata["allowance_usd_used"] == D(".025")
    with pytest.raises(ValueError):
        calc.estimate(obs, allowance_usd=D(1), allowance_minutes=D(2))
    with pytest.raises(ValueError):
        calc.estimate(obs, credits=0.1)
    r = Rate("ubuntu", T, D(".003"), multiplier=D(2))
    with pytest.raises(ValueError):
        PricingCatalog("a", (r, r))
    assert CostCalculator(PricingCatalog("b", (r,))).estimate(obs).estimated_amount is None


def test_mixed_skus(batch):
    a, b, c, _ = batch.jobs
    data = replace(
        batch, jobs=(replace(a, labels=("self-hosted",)), b, replace(c, labels=("macos-15-large",)))
    )
    obs = analyze(data)
    assert CostCalculator().estimate(obs, allowance_minutes=D(1000)).estimated_amount == D(".077")
    assert obs.total_rounded_minutes == 4


@pytest.mark.parametrize("problem", ["incomplete", "negative", "unknown", "truncated", "nojobs"])
def test_partial(batch, problem):
    a, b, c, _ = batch.jobs
    if problem == "incomplete":
        c = replace(c, completed_at=None)
    if problem == "negative":
        c = replace(c, completed_at=P.start)
    if problem == "unknown":
        c = replace(c, labels=())
    data = replace(
        batch,
        jobs=() if problem == "nojobs" else (a, b, c),
        metadata=FetchMetadata(P.end, truncated=problem == "truncated"),
    )
    estimate = CostCalculator().estimate(analyze(data))
    assert estimate.estimated_amount is None and estimate.evidence.missing_data


def test_comparable_net_only(batch):
    obs = analyze(batch)
    est = CostCalculator().estimate(obs)
    billed = BilledCost(
        "github",
        "repository",
        "available",
        net_amount=D(".005"),
        evidence=replace(obs.evidence, metadata={"repository": "a/b"}),
    )
    rec = reconcile(obs, est, billed)
    assert rec.billed is billed and billed.effective_paid_amount is None
    assert {"NET_DELTA", "ROUNDING", "CANCELLED", "PARALLEL_JOBS"} <= {
        r.code for r in rec.divergences
    }
    other = reconcile(obs, est, replace(billed, scope="organization"))
    assert "NET_DELTA" not in {r.code for r in other.divergences}
    assert reconcile(obs, est, None).billed is None


def test_adjacent_jobs_and_skipped_jobs(batch):
    a, b, c, _ = batch.jobs
    b = replace(b, started_at=a.completed_at, completed_at=a.completed_at + timedelta(seconds=60))
    skipped = replace(c, job_id=14, conclusion="skipped", started_at=None, completed_at=None)
    obs = analyze(replace(batch, jobs=(a, b, c, skipped)))
    assert obs.parallel_job_runs == 0 and obs.total_jobs == 3
    assert obs.total_job_seconds == obs.wall_clock_seconds == 123
    assert not obs.evidence.missing_data


def test_custom_larger_runner_multiplier(batch):
    jobs = tuple(replace(job, labels=("linux_8_core",)) for job in batch.jobs)
    obs = analyze(replace(batch, jobs=jobs))
    catalog = PricingCatalog("test-rate", (Rate("linux_8_core", P.start, D(".004"), D(0), D(5)),))
    result = CostCalculator(catalog).estimate(obs, allowance_minutes=D(100))
    assert result.estimated_amount == D(".080")
    assert result.evidence.metadata["lines"][0]["multiplier"] == D(5)
