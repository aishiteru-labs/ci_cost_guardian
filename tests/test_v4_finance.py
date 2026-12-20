"""Offline tests for the distinction between measurements, predictions, and billing."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

import pytest
from jsonschema import Draft4Validator

from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import CostReconciliation
from ci_cost_guardian.forecast import build_forecast, evaluate_budget
from ci_cost_guardian.ledger import compare_saved
from ci_cost_guardian.providers.base import (
    BillingFetchResult,
    FetchMetadata,
    ProviderPermissionError,
    RawBillingUsageItem,
    RawWorkflowJob,
    RawWorkflowRun,
    UsageFetchResult,
)
from ci_cost_guardian.providers.github.billing import _item
from ci_cost_guardian.reconciliation import backtest, compare

FLAGS = ["--with-usage", "--repo", "org/repo", "--forecast-days", "28"]


def fixtures(period):
    runs, jobs, items = [], [], []
    first = period.start
    for n in range((period.end - period.start).days):
        day = first + timedelta(days=n)
        done = day + timedelta(minutes=10)
        runs.append(
            RawWorkflowRun(n + 1, 1, 1, None, "ci", "push", "completed", "success", day, day, done)
        )
        jobs.append(
            RawWorkflowJob(
                n + 1,
                n + 1,
                1,
                "test",
                "completed",
                "failure" if n == 1 else "success",
                day,
                done,
                labels=("ubuntu-latest",),
            )
        )
        for sku, unit, cost in [
            ("Linux", "minutes", "0.06"),
            ("Actions artifacts", "GB-hours", "0.02"),
            ("Actions cache", "GB-hours", "0.01"),
        ]:
            items.append(
                RawBillingUsageItem(
                    day.date().isoformat(),
                    "Actions",
                    sku,
                    D(10),
                    unit,
                    D(cost) / 10,
                    D(cost),
                    D(0),
                    D(cost),
                    "org",
                    "org/repo",
                )
            )
    meta = FetchMetadata(period.end)
    return UsageFetchResult(runs, jobs, (), meta), BillingFetchResult(
        "available", "organization", items, meta
    )


@pytest.fixture
def api():
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory:
        provider = factory.return_value
        provider.client.auth_source = "env:GITHUB_TOKEN"
        provider.fetch_workflow_usage.side_effect = lambda o, r, p, **kw: fixtures(p)[0]
        provider.fetch_billing_usage.side_effect = lambda s, a, p: fixtures(p)[1]
        yield provider


@pytest.mark.parametrize(
    ("value", "status"), [("110", "high"), ("110.01", "medium"), ("120", "medium"), ("121", "low")]
)
def test_daily_error(value, status):
    rows = [
        {
            "date": (datetime(2025, 1, 1) + timedelta(days=i)).date().isoformat(),
            "estimate": D(value),
            "net_amount": D(100),
        }
        for i in range(21)
    ]
    result = backtest(rows)
    assert result["confidence"] == status and result["mape"] == D(value) - 100
    assert backtest(rows[:-1])["confidence"] == "low"
    assert backtest(rows, False)["confidence"] == "low"
    rows[14]["estimate"] = D(999)
    assert backtest(rows)["backtest"][0]["prediction"] == D(value)
    rows[-1]["net_amount"] = None
    assert backtest(rows)["confidence"] == "low"


def test_error_scope():
    r = compare(D(100), D("96.40"))
    assert r["difference"] == D("3.60") and r["error_percentage"] == D("3.6") / D("96.4") * 100
    assert compare(D(1), D(0))["error_percentage"] is None
    assert compare(D(1), D(2), actual_currency="BRL")["status"] == "UNAVAILABLE"
    assert compare(D(1), None)["status"] == "UNAVAILABLE"
    assert compare(D(1), D(2), status="PARTIAL")["difference"] is None
    with pytest.raises(ValueError):
        _item({"currency": "EUR"})


@pytest.mark.parametrize("invalid", [D("NaN"), D("Infinity"), D("-Infinity"), D(-1), 1.5])
def test_numbers(invalid):
    with pytest.raises(ValueError):
        compare(invalid, D(1))
    with pytest.raises(ValueError):
        evaluate_budget(build_forecast(CostReconciliation(), 5), limits={"billed_amount": invalid})


def test_full_window_and_zero_budget(api, tmp_path, capsys):
    limits = [
        "--max-total-usd",
        "0",
        "--max-storage-usd",
        "0.84",
        "--max-billed-usd",
        "2",
        "--max-observed-minutes",
        "300",
    ]
    assert (
        main(
            [
                str(tmp_path),
                *FLAGS,
                "--format",
                "json",
                *limits,
                "--fail-on-budget",
                "--save-forecast",
                "forecast.json",
            ]
        )
        == 1
    )
    doc = json.loads(capsys.readouterr().out)
    d = doc["cost_analysis"]["evidence"]
    assert d == json.loads((tmp_path / "forecast.json").read_text())
    assert D(d["billed_amount"]) == D("1.68") and D(d["storage_amount"]) == D(".84")
    assert D(d["total_amount"]) == D("2.52") and d["effective_paid_amount"] is None
    assert d["observed_cost"] is None and d["potential_savings"] is None
    assert len(d["items"]) == 84 and d["confidence"] == "high" and d["days_tested"] == 14
    assert D(d["mape"]) == 0 and D(d["prediction"]) == D("1.8")
    assert D(d["seasonal"]["projected_total"]) == D("2.7")
    assert D(d["daily"][1]["failed_minutes"]) == 10
    assert doc["forecast"]["model"] == "weekday"
    checks = {c["metric"]: c for c in doc["forecast"]["budget_checks"]}
    assert (
        checks["total_amount"]["ratio_pct"] is None and checks["total_amount"]["status"] == "fail"
    )
    assert (
        checks["storage_amount"]["status"] == "warn" and checks["billed_amount"]["gate"] == "fail"
    )
    assert checks["observed_minutes"]["source"] == "github_actions_jobs"
    assert main([str(tmp_path), "--history", "--format", "json"]) == 0
    records = json.loads(capsys.readouterr().out)["history"]
    assert len([r for r in records if "days" not in r]) == 28
    assert main([str(tmp_path), "--compare", "forecast.json", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["evidence"]["comparison"]["official"] is None
    assert main([str(tmp_path), "--reconcile", "--lang", "pt-BR"]) == 0
    assert "Reconciliação" in capsys.readouterr().out


def test_no_billing_and_partial(api, tmp_path, capsys, monkeypatch):
    secret = "example-fake-sensitive-content"
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    api.fetch_billing_usage.side_effect = ProviderPermissionError(secret)
    args = [str(tmp_path), *FLAGS, "--format", "json", "--max-total-usd", "0", "--fail-on-budget"]
    assert main(args) == 0
    out, err = capsys.readouterr()
    assert secret not in out + err
    doc = json.loads(out)
    assert doc["forecast"]["budget_checks"][0]["status"] == "unavailable"
    assert doc["cost_analysis"]["evidence"]["billed_amount"] is None
    api.fetch_billing_usage.side_effect = lambda s, a, p: replace(fixtures(p)[1], status="partial")
    assert main(args) == 0
    d = json.loads(capsys.readouterr().out)["cost_analysis"]["evidence"]
    assert d["billing_status"] == "PARTIAL" and d["confidence"] == "low"
    assert d["total_amount"] is None and d["reconciliation"]["status"] == "PARTIAL"


@pytest.mark.parametrize("fmt", ["html", "sarif", "text"])
def test_cost_outputs(api, tmp_path, capsys, fmt):
    assert main([str(tmp_path), *FLAGS, "--format", fmt, "--include-costs"]) == 0
    out = capsys.readouterr().out
    assert "RECONCILED" in out
    if fmt == "html":
        assert "<!doctype html>" in out and "GitHub API" in out
    if fmt == "sarif":
        schema = json.loads(
            (Path(__file__).parent / "fixtures/sarif-schema-2.1.0.json").read_bytes()
        )
        doc = json.loads(out)
        Draft4Validator(schema).validate(doc)
        assert (
            doc["runs"][0]["properties"]["ciCostGuardian"]["evidence"]["effective_paid_amount"]
            is None
        )


def test_saved_comparable_and_stale():
    saved = {
        "repository": "a/b",
        "currency": "USD",
        "forecast_start": "2024-01-01",
        "forecast_end": "2024-01-31",
        "prediction": "100",
        "collected_at": "2023-12-31T00:00:00+00:00",
    }
    current = {
        "repository": "a/b",
        "currency": "USD",
        "window_start": "2024-01-01T00:00:00+00:00",
        "window_end": "2024-01-31T00:00:00+00:00",
        "billed_amount": "96.4",
        "billing_status": "BILLED",
        "collected_at": datetime.now(UTC).isoformat(),
    }
    assert compare_saved(saved, [current])["difference"] == D("3.6")
    assert compare_saved(saved, [dict(current, repository="b/c")])["difference"] is None
    assert (
        compare_saved(saved, [dict(current, collected_at="2024-02-01T00:00:00+00:00")])["status"]
        == "STALE"
    )


def test_empty_export_without_network(tmp_path, capsys):
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as provider:
        assert main([str(tmp_path), "--save-forecast", "a.json"]) == 0
        assert json.loads((tmp_path / "a.json").read_bytes())["prediction"] is None
        provider.assert_not_called()
        assert main([str(tmp_path), "--save-forecast", "a.json"]) == 2


def test_seasonal_discount_and_allowances_do_not_stack():
    from ci_cost_guardian.reconciliation import predict

    start = datetime(2026, 1, 1).date()
    rows = [
        {
            "date": (start + timedelta(days=n)).isoformat(),
            "estimate": D(2) if n % 7 == 0 else D(15),
            "net_amount": D(1),
            "gross": D(2),
        }
        for n in range(14)
    ]
    assert predict(rows, start + timedelta(days=14)) == D(1)
    assert predict(rows, start + timedelta(days=15)) == D("7.5")
    assert predict([dict(r, balances=True) for r in rows], start + timedelta(days=14)) == D(2)


def test_no_false_confidence_with_missing_estimate(api, tmp_path, capsys):
    def unknown(o, r, p, **kw):
        data = fixtures(p)[0]
        return replace(data, jobs=tuple(replace(j, labels=("unknown-runner",)) for j in data.jobs))

    api.fetch_workflow_usage.side_effect = unknown
    assert main([str(tmp_path), *FLAGS, "--format", "json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    ev = doc["cost_analysis"]["evidence"]
    assert ev["prediction"] is None and ev["mape"] is None and ev["confidence"] == "low"
    assert ev["billed_amount"] is not None
    assert doc["forecast"]["estimated_amount_baseline"] is None
