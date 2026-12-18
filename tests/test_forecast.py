"""Offline forecast contracts using the v2 analyzer, pricing and billing adapters."""

import json
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from io import BytesIO
from unittest.mock import call, patch
from urllib.error import HTTPError

import pytest

from ci_cost_guardian.analyzers.usage import GitHubUsageAnalyzer
from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import CostReconciliation, TimePeriod
from ci_cost_guardian.forecast import (
    BudgetCheck,
    build_forecast,
    evaluate_budget,
    forecast_to_dict,
    format_forecast_text,
)
from ci_cost_guardian.i18n import language
from ci_cost_guardian.pricing import CostCalculator, reconcile
from ci_cost_guardian.providers.base import (
    BillingFetchResult,
    FetchMetadata,
    ProviderAuthError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderUnavailableError,
    RawBillingUsageItem,
    RawWorkflowJob,
    RawWorkflowRun,
    UsageFetchResult,
)
from ci_cost_guardian.providers.github import GitHubActionsProvider
from ci_cost_guardian.providers.github.billing import repository_billing
from ci_cost_guardian.providers.github.client import Client, resolve_github_token

END = datetime(2026, 3, 4, tzinfo=UTC)
START = END - timedelta(days=14)
PERIOD = TimePeriod(START, END)
ARGS = ["--with-usage", "--repo", "a/b", "--forecast-days", "14"]


def history(*jobs, truncated=False):
    run = RawWorkflowRun(1, 1, 1, None, "ci", "push", "completed", "success", START, START, END)
    rows = tuple(
        RawWorkflowJob(
            i,
            1,
            1,
            "build",
            "completed",
            "success",
            START,
            START + timedelta(minutes=minutes),
            labels=(label,),
        )
        for i, (label, minutes) in enumerate(jobs, 1)
    )
    return UsageFetchResult(
        (run,) if rows else (), rows, (), FetchMetadata(END, truncated=truncated)
    )


DATA = history(("ubuntu-latest", 50), ("windows-2025", 70), ("ubuntu-24.04", 20))
BILLING = BillingFetchResult(
    "available",
    "organization",
    (
        RawBillingUsageItem(
            "2026-02-18",
            "Actions",
            "compute",
            D(140),
            "minutes",
            gross_amount=D("1.40"),
            discount_amount=D(".40"),
            net_amount=D("1.00"),
            repository_name="a/b",
        ),
    ),
    FetchMetadata(END),
)


def costs(data=DATA, **balances):
    obs = GitHubUsageAnalyzer().analyze(data, "a/b", PERIOD)
    estimate = CostCalculator().estimate(obs, **balances)
    return reconcile(obs, estimate, repository_billing(BILLING, "a/b", PERIOD))


def test_forecast_table_and_runner_shares():
    with language("en"):
        forecast = build_forecast(costs(history(("ubuntu-latest", 105), ("windows-2025", 35))), 14)
        before = forecast_to_dict(forecast)
        text = format_forecast_text(forecast, no_color=True)
    assert before == forecast_to_dict(forecast)
    lines = [" ".join(row.split()) for row in text.splitlines()]
    assert "Scenario Low (80%) Baseline (100%) High (125%)" in lines
    assert "Minutes 240.00 300.00 375.00" in lines
    assert "Estimate (USD) 1.6800 2.1000 2.6250" in lines
    assert "ubuntu 105 225.00 75.00% " + "█" * 15 + "░" * 5 in lines
    assert "windows 35 75.00 25.00% " + "█" * 5 + "░" * 15 in lines
    assert "[AVAILABLE]" in text and "Calibration error" in text


@pytest.mark.parametrize("lang,missing", [("en", "unavailable"), ("pt-BR", "indisponível")])
def test_no_history_or_price(lang, missing):
    with language(lang):
        empty = format_forecast_text(build_forecast(CostReconciliation(), 14))
        unpriced = format_forecast_text(build_forecast(replace(costs(), estimated=None), 14))
    assert "█" not in empty and "░" not in empty and "None" not in empty
    assert missing.upper() in empty and "• " in empty
    assert empty.count(missing) >= 7
    assert "█" in unpriced and "300.00" in unpriced and "None" not in unpriced
    assert (
        next(row for row in unpriced.splitlines() if row.startswith("Estimat")).count(missing) == 3
    )


@pytest.mark.parametrize("policy", ["--no-color", "NO_COLOR", "pipe", "color"])
def test_forecast_terminal_policy(monkeypatch, policy, capsys, tmp_path):
    for name in (
        "NO_COLOR",
        "CI",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "GITEA_ACTIONS",
        "FORGEJO_ACTIONS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: policy != "pipe")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "80")
    if policy == "NO_COLOR":
        monkeypatch.setenv("NO_COLOR", "1")
    rec = costs()
    partial = replace(rec, billed=replace(rec.billed, status="partial"))
    monkeypatch.setattr("ci_cost_guardian.cli._collect", lambda args: partial)
    flags = ["--no-color"] if policy == "--no-color" else []
    assert main([str(tmp_path), *ARGS, *flags]) == 0
    out = capsys.readouterr().out
    section = out.split("Forecast |", 1)[1]
    assert "PARTIAL" in section and "• " in section
    if policy == "color":
        assert "\x1b[" in section
    else:
        assert "\x1b" not in out
        assert max(map(len, section.splitlines())) <= 80


def test_long_runner_and_warning_use_wrapped_safe_text(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    for name in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "GITEA_ACTIONS", "FORGEJO_ACTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COLUMNS", "80")
    with language("en"):
        f = build_forecast(costs(), 14)
        sku = "runner-" * 12
        text = format_forecast_text(
            replace(
                f,
                by_runner=((sku, D(140), D(300), D(100)),),
                warnings=("warning\x1b[2J " + "detail " * 20,),
            ),
            no_color=True,
        )
    assert "\x1b" not in text and "warning\\x1b[2J" in text
    assert max(map(len, text.splitlines())) <= 80
    assert sku in text.replace("\n", "") and "█" * 20 in text
    assert "Projected  300.00" in text and text.count("• ") == 1


def test_exact_decimal_projection_and_gross_comparison():
    rec = costs(allowance_usd=D(".20"), credits=D(".08"))
    # 70 * .006 + 70 * .010 = 1.12 gross, .84 after balances.
    f = build_forecast(rec, 14)
    assert f.window_days == 14 and f.horizon_days == 30
    assert f.scale_factor == D(30) / D(14)
    assert isinstance(f.observed_minutes, D) and f.observed_minutes == 140
    assert (f.projected_minutes_low, f.projected_minutes_baseline, f.projected_minutes_high) == (
        D(240),
        D(300),
        D(375),
    )
    assert (f.estimated_amount_low, f.estimated_amount_baseline, f.estimated_amount_high) == (
        D("1.44"),
        D("1.8"),
        D("2.25"),
    )
    assert f.billing_status == "available" and f.calibration_error_pct == D(-20)
    assert f.by_runner == (("ubuntu", D(70), D(150), D(50)), ("windows", D(70), D(150), D(50)))
    assert rec.billed.effective_paid_amount is None
    assert build_forecast(rec, 14, 7).estimated_amount_baseline == D(".42")
    with pytest.raises(FrozenInstanceError):
        f.horizon_days = 28


@pytest.mark.parametrize(
    "status,gross",
    [("partial", D(2)), ("unavailable", D(2)), ("available", D(0)), ("available", None)],
)
def test_no_calibration_for_missing_or_incomplete_billing(status, gross):
    rec = costs()
    bill = replace(rec.billed, status=status, gross_amount=gross, unavailable_reason="fixture")
    f = build_forecast(replace(rec, billed=bill), 14)
    assert f.billing_status == status and f.calibration_error_pct is None
    assert f.estimated_amount_baseline == D("2.4")
    assert f.warnings


def test_no_calibration_for_missing_subtotal_or_unrelated_scope():
    rec = costs()
    evidence = replace(rec.estimated.evidence, metadata={})
    estimate = replace(rec.estimated, evidence=evidence)
    assert build_forecast(replace(rec, estimated=estimate), 14).calibration_error_pct is None
    mismatch = reconcile(rec.observed, rec.estimated, replace(rec.billed, scope="organization"))
    assert build_forecast(mismatch, 14).calibration_error_pct is None
    positive = replace(rec, billed=replace(rec.billed, gross_amount=D("1.00")))
    assert build_forecast(positive, 14).calibration_error_pct == D(12)


def test_sorted_shares_include_unpriced_minutes_without_fabricating_cost():
    rec = costs(history(("unknown-x", 1), ("windows-latest", 1), ("ubuntu-latest", 4)))
    with language("en"):
        f = build_forecast(rec, 14)
        assert "Unpriced runners" in format_forecast_text(f)
    assert [row[0] for row in f.by_runner] == ["ubuntu", "unknown", "windows"]
    assert sum(row[3] for row in f.by_runner) == D(100)
    assert f.observed_minutes == D(6)
    assert f.calibration_error_pct is None
    payload = json.loads(json.dumps(forecast_to_dict(f)))
    assert all(payload["estimated_amount_" + key] is None for key in ("low", "baseline", "high"))
    assert payload["by_runner"][0]["observed_minutes"] == "4"


def test_partial_usage_short_window_and_missing_billing():
    rec = costs(history(("ubuntu-latest", 7), truncated=True))
    with language("en"):
        f = build_forecast(replace(rec, billed=None), 7)
        warnings = " ".join(f.warnings)
        assert "Partial usage" in warnings and "Short window" in warnings
        assert "Billing unavailable" in warnings
        assert f.projected_minutes_baseline == D(30)
        assert f.estimated_amount_baseline is None
        assert "Short window" not in " ".join(build_forecast(rec, 14).warnings)


def test_no_runs_is_distinct_from_failed_collection():
    empty = build_forecast(costs(history()), 14)
    assert empty.by_runner == () and empty.projected_minutes_high == D(0)
    assert empty.estimated_amount_baseline == D(0)
    failed = build_forecast(CostReconciliation(), 14)
    assert failed.observed_minutes is failed.projected_minutes_baseline is None
    assert failed.estimated_amount_baseline is None and failed.warnings


@pytest.mark.parametrize("window,horizon", [(0, 30), (True, 30), (14, 0), (14, D("1.5"))])
def test_invalid_days(window, horizon):
    with pytest.raises(ValueError):
        build_forecast(costs(), window, horizon)


@pytest.mark.parametrize(
    "args",
    [
        ["--forecast-days", "14"],
        ["--with-usage", "--forecast-days", "14"],
        [*ARGS, "--since", "2026-01-01"],
        [*ARGS, "--until", "2026-02-01"],
        [*ARGS[:-1], "0"],
        [*ARGS[:-1], "91"],
        [*ARGS[:-1], "1.5"],
        ["demo", *ARGS],
        [*ARGS, "--plain"],
        [*ARGS, "--format", "sarif"],
    ],
)
def test_invalid_cli_rejected_before_collection(args):
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory:
        with pytest.raises(SystemExit) as exc:
            main(args)
        assert exc.value.code == 2
        factory.assert_not_called()


@pytest.mark.parametrize(
    "amount,status",
    [
        ("79.99", "pass"),
        ("80.00", "warn"),
        ("100.00", "warn"),
        ("100.01", "fail"),
        ("79.999999999999999999999999999999", "pass"),
    ],
)
def test_budget_boundaries(amount, status):
    f = replace(build_forecast(costs(), 14), estimated_amount_baseline=D(amount))
    with language("en"):
        (check,) = evaluate_budget(f, max_usd=D(100))
        rendered = format_forecast_text(f, no_color=True, budget_checks=(check,))
    assert isinstance(check, BudgetCheck)
    assert check.metric == "estimated_amount_baseline"
    assert check.actual == check.ratio_pct == D(amount)
    assert check.limit == D(100) and check.status == status
    assert f"[{status.upper()}]" in rendered and "Estimated USD" in rendered
    assert "\x1b" not in rendered
    with pytest.raises(FrozenInstanceError):
        check.limit = D(1)


def test_budget_opt_in_and_zero_limits():
    f = build_forecast(costs(), 14)
    assert evaluate_budget(f) == ()
    assert "budget_checks" not in forecast_to_dict(f)
    checks = evaluate_budget(f, max_minutes=D(0), max_usd=D(0))
    assert all(c.status == "fail" and c.ratio_pct is None for c in checks)
    empty = build_forecast(costs(history()), 14)
    checks = evaluate_budget(empty, max_minutes=D(0), max_usd=D(0))
    assert len(checks) == 2
    assert all(c.status == "pass" and c.actual == 0 and c.ratio_pct is None for c in checks)
    missing = build_forecast(CostReconciliation(), 14)
    checks = evaluate_budget(missing, max_minutes=D(0), max_usd=D(0))
    assert all(c.status == "unavailable" and c.actual is c.ratio_pct is None for c in checks)
    (other,) = evaluate_budget(replace(f, currency="EUR"), max_usd=D(10))
    assert other.status == "unavailable" and other.actual is None


@pytest.mark.parametrize(
    "opts",
    [
        ["--max-projected-minutes", "1"],
        ["--max-projected-usd", "0"],
        [*ARGS, "--max-projected-minutes", "-1"],
        [*ARGS, "--max-projected-usd", "-.01"],
        [*ARGS, "--max-projected-usd", "NaN"],
        [*ARGS, "--max-projected-minutes", "Infinity"],
        [*ARGS, "--max-projected-usd", "bad-input"],
        [*ARGS, "--budget-warn-pct", "80"],
        [*ARGS, "--fail-on-budget"],
        *[
            [*ARGS, "--max-projected-usd", "3", "--budget-warn-pct", pct]
            for pct in ("0.99", "100.01", "NaN", "Infinity")
        ],
    ],
)
def test_budget_invalid_options(opts, capsys):
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory:
        with pytest.raises(SystemExit) as exc:
            main(opts)
        assert exc.value.code == 2
        factory.assert_not_called()
    assert "bad-input" not in capsys.readouterr().err


@pytest.fixture
def provider():
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == UTC
            return END + timedelta(hours=19, minutes=5)

    with (
        patch("ci_cost_guardian.cli.datetime", Clock),
        patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory,
    ):
        instance = factory.return_value
        instance.client.auth_source = "env:GITHUB_TOKEN"
        instance.fetch_workflow_usage.return_value = DATA
        instance.fetch_billing_usage.return_value = BILLING
        yield instance


@pytest.mark.parametrize("enforce", [False, True])
def test_budget_cli_exit_json_and_summary(provider, tmp_path, capsys, monkeypatch, enforce):
    summary = tmp_path / "summary.md"
    summary.write_text("Existing summary\n")
    monkeypatch.setenv("CCG_ACTION_SUMMARY", "1")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = [
        str(tmp_path),
        *ARGS,
        "--format",
        "json",
        "--max-projected-minutes",
        "375",
        "--max-projected-usd",
        "2.39",
        "--fail-on",
        "none",
    ]
    if enforce:
        args.append("--fail-on-budget")
    assert main(args) == (1 if enforce else 0)
    out, err = capsys.readouterr()
    assert not err and "\x1b" not in out
    report = json.loads(out)
    assert "budget_checks" not in report["cost_analysis"]
    minutes, usd = report["forecast"]["budget_checks"]
    assert minutes["metric"] == "projected_minutes_baseline"
    assert D(minutes["actual"]) == 300 and D(minutes["ratio_pct"]) == 80
    assert minutes["status"] == "warn" and usd["status"] == "fail"
    assert D(usd["actual"]) == D("2.40") and usd["limit"] == "2.39"
    assert "exceeded" in usd["message"]
    md = summary.read_text()
    assert md.startswith("Existing summary\n### CI Cost Guardian")
    assert "**WARN**" in md and "**FAIL**" in md and "GITHUB_TOKEN" not in md
    provider.fetch_workflow_usage.assert_called_once()


@pytest.mark.parametrize("lang,word", [("en", "unavailable"), ("pt-BR", "indisponível")])
def test_budget_unavailable_is_not_a_pass(provider, tmp_path, capsys, lang, word):
    provider.fetch_workflow_usage.return_value = history(("unknown-runner", 7))
    args = [str(tmp_path), *ARGS, "--lang", lang, "--max-projected-usd", "0", "--fail-on-budget"]
    assert main([*args, "--format", "json"]) == 0
    out, err = capsys.readouterr()
    (check,) = json.loads(out)["forecast"]["budget_checks"]
    assert check["status"] == "unavailable" and check["actual"] is check["ratio_pct"] is None
    assert word in err and word in check["message"]
    assert main([*args, "--no-color"]) == 0
    out, err = capsys.readouterr()
    assert "[UNAVAILABLE]" in out and "[PASS]" not in out and word in err


@pytest.mark.parametrize("mode", ["--no-color", "NO_COLOR", "pipe", "color"])
def test_budget_badges_color_and_custom_warning(provider, tmp_path, capsys, monkeypatch, mode):
    for name in (
        "NO_COLOR",
        "CI",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "GITEA_ACTIONS",
        "FORGEJO_ACTIONS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: mode != "pipe")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "80")
    if mode == "NO_COLOR":
        monkeypatch.setenv("NO_COLOR", "1")
    flags = ["--no-color"] if mode == "--no-color" else []
    args = [
        str(tmp_path),
        *ARGS,
        "--max-projected-minutes",
        "375",
        "--max-projected-usd",
        "2.4",
        "--budget-warn-pct",
        "80.01",
        "--fail-on-budget",
        *flags,
    ]
    assert main(args) == 0
    out = capsys.readouterr().out
    budget = out.split("Budget · projected / limit")[1]
    assert "[PASS]" in budget and "[WARN]" in budget and "100.00%" in budget
    if mode == "color":
        assert "\x1b[" in budget
    else:
        assert "\x1b" not in out and max(map(len, budget.splitlines())) <= 80


def test_forecast_summary_requires_action_context(provider, tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.delenv("CCG_ACTION_SUMMARY", raising=False)
    args = [str(tmp_path), *ARGS, "--format", "json"]
    assert main(args) == 0
    before = capsys.readouterr()
    assert not summary.exists()
    monkeypatch.setenv("CCG_ACTION_SUMMARY", "1")
    assert main(args) == 0
    assert capsys.readouterr() == before
    md = summary.read_text()
    assert "300.00 min" in md and "USD 2.4000" in md and "Budget" not in md


def test_static_gate_is_independent_of_budget(provider, tmp_path, capsys):
    workflow = tmp_path / "job.yml"
    original = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
    workflow.write_text(original)
    args = [str(workflow), *ARGS, "--max-projected-minutes", "500", "--fail-on-budget"]
    assert main([*args, "--fail-on", "low"]) == 1
    assert "[PASS]" in capsys.readouterr().out
    assert workflow.read_text() == original


def test_cli_shared_utc_boundaries_and_separate_json(provider, tmp_path, capsys):
    args = [
        str(tmp_path),
        *ARGS,
        "--format",
        "json",
        "--billing-scope",
        "organization",
        "--allowance-usd",
        "0.20",
        "--credits",
        ".08",
    ]
    assert main(args) == 0
    provider.fetch_workflow_usage.assert_called_once_with("a", "b", PERIOD, max_pages=10)
    provider.fetch_billing_usage.assert_called_once_with("organization", "a", PERIOD)
    payload = json.loads(capsys.readouterr().out)
    hist, f = payload["cost_analysis"], payload["forecast"]
    assert "budget_checks" not in f
    assert "forecast" not in hist and "billed" not in f
    assert D(f["estimated_amount_baseline"]) == D("1.80")
    assert D(f["calibration_error_pct"]) == D(-20)
    assert hist["observed"]["total_rounded_minutes"] == 140
    assert D(hist["estimated"]["estimated_amount"]) == D(".84")
    assert hist["billed"]["net_amount"] == "1.00"
    assert hist["billed"]["effective_paid_amount"] is None


@pytest.mark.parametrize("days,lang,title", [("1", "en", "Forecast"), ("90", "pt-BR", "Previsão")])
def test_text_and_no_implicit_billing(days, lang, title, provider, tmp_path, capsys):
    provider.client.auth_source = "unauthenticated"
    assert main([str(tmp_path), *ARGS[:-1], days, "--no-color", "--lang", lang]) == 0
    output = capsys.readouterr().out
    assert title + " | " in output and "\x1b" not in output
    assert ("Sem calibração" if lang == "pt-BR" else "No calibration") in output
    assert provider.fetch_workflow_usage.call_args.args[2] == TimePeriod(
        END - timedelta(days=int(days)), END
    )
    provider.fetch_billing_usage.assert_not_called()


def test_provider_failure_and_ordinary_history_contract(provider, tmp_path, capsys):
    provider.fetch_workflow_usage.side_effect = ProviderUnavailableError("offline")
    base = [str(tmp_path), "--format", "json"]
    assert main([*base, *ARGS]) == 0
    forecast = json.loads(capsys.readouterr().out)["forecast"]
    assert forecast["projected_minutes_baseline"] is None
    assert forecast["estimated_amount_baseline"] is None
    assert main([*base, *ARGS[:-2], "--since", "2026-02-18", "--until", "2026-03-04"]) == 0
    assert "forecast" not in json.loads(capsys.readouterr().out)


def test_billing_failure_preserves_forecast_in_portuguese(provider, tmp_path, capsys):
    provider.fetch_billing_usage.side_effect = ProviderUnavailableError("offline")
    assert (
        main(
            [
                str(tmp_path),
                *ARGS,
                "--lang",
                "pt-BR",
                "--format",
                "json",
                "--billing-scope",
                "organization",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    forecast = report["forecast"]
    assert D(forecast["estimated_amount_baseline"]) == D("2.4")
    assert forecast["calibration_error_pct"] is None
    assert forecast["billing_status"] == "unavailable"
    assert "Sem calibração" in " ".join(forecast["warnings"])
    assert report["cost_analysis"]["billed"] is None


def test_allowance_minutes_and_credits_can_zero_estimate_without_zeroing_minutes():
    rec = costs(allowance_minutes=D(70), credits=D(5))
    f = build_forecast(rec, 14)
    # In job order, 50 Ubuntu minutes and 10 Windows minutes consume 70 units.
    subtotal = D(60) * D("0.010") + D(20) * D("0.006")
    assert rec.estimated.evidence.metadata["priced_subtotal"] == subtotal == D(".72")
    assert f.estimated_amount_high == 0 and f.projected_minutes_high == 375
    assert f.calibration_error_pct == (subtotal - D("1.40")) / D("1.40") * 100


def test_no_network_or_forecast_in_default_modes(provider, tmp_path, capsys):
    for target in ("demo", str(tmp_path)):
        assert main([target, "--format", "json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert "forecast" not in payload and "cost_analysis" not in payload
    provider.fetch_workflow_usage.assert_not_called()
    provider.fetch_billing_usage.assert_not_called()


@pytest.fixture
def clean_auth(monkeypatch):
    """Never consult an actual credential store or inherit the developer's token."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with patch("ci_cost_guardian.providers.github.client.subprocess.run") as run:
        run.side_effect = FileNotFoundError
        yield run


def test_resolver_order(monkeypatch, clean_auth):
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-primary")
    monkeypatch.setenv("GH_TOKEN", "fixture-secondary")
    assert resolve_github_token("fixture-direct") == ("fixture-direct", "explicit")
    assert resolve_github_token() == ("fixture-primary", "env:GITHUB_TOKEN")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    assert resolve_github_token() == ("fixture-secondary", "env:GH_TOKEN")
    clean_auth.assert_not_called()
    monkeypatch.setenv("GH_TOKEN", "")
    clean_auth.side_effect = None
    clean_auth.return_value = subprocess.CompletedProcess([], 0, "fixture-cli\n", "")
    assert resolve_github_token() == ("fixture-cli", "gh_cli")
    clean_auth.assert_called_once_with(
        ["gh", "auth", "token"], capture_output=True, text=True, timeout=3, check=False
    )


@pytest.mark.parametrize(
    "failure",
    [FileNotFoundError(), subprocess.TimeoutExpired("gh", 3), PermissionError(), UnicodeError()],
)
def test_local_auth_error_is_anonymous(clean_auth, failure):
    clean_auth.side_effect = failure
    assert resolve_github_token() == (None, "unauthenticated")


@pytest.mark.parametrize(
    "code,stdout", [(1, "unused"), (0, ""), (0, "two words"), (0, "bad\nheader"), (0, "é")]
)
def test_bad_gh_response_is_silent(clean_auth, code, stdout, capsys):
    clean_auth.side_effect = None
    clean_auth.return_value = subprocess.CompletedProcess([], code, stdout, "private-error")
    assert resolve_github_token() == (None, "unauthenticated")
    assert capsys.readouterr() == ("", "")


def test_anonymous_get_and_no_credentials_in_offline_modes(clean_auth, tmp_path, capsys):
    for target in ("demo", str(tmp_path)):
        assert main([target]) == 0
    clean_auth.assert_not_called()

    def open_get(request, timeout):
        assert request.get_method() == "GET" and request.full_url.startswith(
            "https://api.github.com/"
        )
        assert request.get_header("Authorization") is None
        response = BytesIO(b'{"ok": true}')
        response.status, response.headers = 200, {}
        return response

    client = Client(opener=open_get)
    assert client.auth_source == "unauthenticated"
    assert client.get("/repos/a/b", {}) == ({"ok": True}, False)
    with pytest.raises(ValueError):
        client.get("//outside.invalid", {})


@pytest.mark.parametrize(
    "code,expected",
    [(401, ProviderAuthError), (403, ProviderPermissionError), (404, ProviderPermissionError)],
)
def test_anonymous_access_guidance(clean_auth, code, expected):
    def denied(request, timeout):
        raise HTTPError(request.full_url, code, "ignored", {}, BytesIO())

    with (
        language("en"),
        pytest.raises(expected, match="60 requests/hour.*GITHUB_TOKEN.*gh auth login"),
    ):
        Client(opener=denied).get("/repos/a/b", {})


def test_anonymous_rate_limit_is_preserved(clean_auth):
    def limited(request, timeout):
        raise HTTPError(request.full_url, 403, "", {"Retry-After": "17"}, BytesIO())

    with pytest.raises(ProviderRateLimitError) as error:
        Client(opener=limited).get("/repos/a/b", {})
    assert error.value.retry_after_seconds == 17


def test_automatic_scope_and_calibration(provider, tmp_path, capsys):
    assert main([str(tmp_path), *ARGS, "--format", "json"]) == 0
    result = json.loads(capsys.readouterr().out)
    provider.fetch_billing_usage.assert_called_once_with("organization", "a", PERIOD)
    costs = result["cost_analysis"]
    assert costs["auth_source"] == "env:GITHUB_TOKEN"
    billed = costs["billed"]
    assert [D(billed[key]) for key in ("gross_amount", "discount_amount", "net_amount")] == [
        D("1.40"),
        D(".40"),
        D(1),
    ]
    assert billed["effective_paid_amount"] is None
    assert D(result["forecast"]["calibration_error_pct"]) == -20


def test_fallback_only_for_same_owner(provider, tmp_path, capsys):
    provider.fetch_billing_usage.side_effect = [
        ProviderPermissionError(),
        replace(BILLING, scope="user"),
    ]
    assert main([str(tmp_path), *ARGS, "--format", "json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert provider.fetch_billing_usage.call_args_list == [
        call("organization", "a", PERIOD),
        call("user", "a", PERIOD),
    ]
    assert result["forecast"]["billing_status"] == "available"
    assert result["forecast"]["warnings"] == []
    assert D(result["forecast"]["calibration_error_pct"]) == -20


@pytest.mark.parametrize("code", [403, 404])
def test_http_denial_through_real_billing_adapter(provider, code, tmp_path, capsys):
    paths = []

    def deny(request, timeout):
        paths.append(request.full_url)
        raise HTTPError(request.full_url, code, "fixture-hidden", {}, BytesIO())

    client_provider = GitHubActionsProvider("fixture-hidden", opener=deny)
    provider.fetch_billing_usage.side_effect = client_provider.fetch_billing_usage
    assert main([str(tmp_path), *ARGS, "--format", "json"]) == 0
    captured = capsys.readouterr()
    assert "fixture-hidden" not in captured.out + captured.err
    assert len(paths) == 2 and "/organizations/a/" in paths[0] and "/users/a/" in paths[1]
    result = json.loads(captured.out)
    assert result["cost_analysis"]["observed"]["total_rounded_minutes"] == 140
    assert result["cost_analysis"]["billed"]["status"] == "unavailable"
    assert result["cost_analysis"]["billed"]["gross_amount"] is None
    assert "not requested" not in captured.out
    f = result["forecast"]
    assert f["billing_status"] == "unavailable" and f["calibration_error_pct"] is None
    assert D(f["estimated_amount_baseline"]) == D("2.4")
    assert len(f["warnings"]) == 1 and "Billing read" in f["warnings"][0]


def test_explicit_scope_does_not_fall_back(provider, tmp_path, capsys):
    provider.fetch_billing_usage.side_effect = ProviderPermissionError("private-error")
    assert main([str(tmp_path), *ARGS, "--billing-scope", "organization", "--lang", "pt-BR"]) == 0
    provider.fetch_billing_usage.assert_called_once_with("organization", "a", PERIOD)
    text = capsys.readouterr().out
    assert "private-error" not in text and "env:GITHUB_TOKEN" in text
    assert text.count("permissão de leitura") == 1


@pytest.mark.parametrize("anonymous", [False, True])
def test_skip_auto_billing_and_warn(provider, anonymous, tmp_path, capsys):
    extra = [] if anonymous else ["--no-billing"]
    provider.client.auth_source = "unauthenticated" if anonymous else "gh_cli"
    assert main([str(tmp_path), *ARGS, "--format", "json", *extra]) == 0
    provider.fetch_billing_usage.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    assert data["cost_analysis"]["auth_source"] == provider.client.auth_source
    expected = "60 requests/hour" if anonymous else "Billing disabled"
    assert expected in " ".join(data["forecast"]["warnings"])
    assert D(data["forecast"]["estimated_amount_baseline"]) == D("2.4")


def test_partial_billing_remains_a_subtotal(provider, tmp_path, capsys):
    provider.fetch_billing_usage.return_value = replace(
        BILLING, status="partial", access_denied=True
    )
    assert main([str(tmp_path), *ARGS, "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["forecast"]["billing_status"] == "partial"
    assert data["forecast"]["calibration_error_pct"] is None
    provider.fetch_billing_usage.assert_called_once()


def test_billing_opt_out_conflict(provider, tmp_path):
    with pytest.raises(SystemExit) as exc:
        main([str(tmp_path), *ARGS, "--billing-scope", "user", "--no-billing"])
    assert exc.value.code == 2
    provider.fetch_workflow_usage.assert_not_called()


@pytest.mark.parametrize("mode", ["text", "json"])
def test_gh_to_forecast_with_mock_http(clean_auth, tmp_path, capsys, mode):
    """Exercise CLI, real provider, catalog, fallback and calibration without HTTP."""
    clean_auth.side_effect = None
    clean_auth.return_value = subprocess.CompletedProcess([], 0, "fixture-only-key\n", "")
    start = "2026-02-18T00:00:00Z"
    run = {"id": 1, "run_attempt": 1, "created_at": start, "status": "completed"}
    job = {
        "id": 2,
        "run_id": 1,
        "status": "completed",
        "started_at": start,
        "completed_at": "2026-02-18T00:10:00Z",
        "labels": ["ubuntu-latest"],
    }
    item = {
        "date": "2026-02-18",
        "product": "Actions",
        "sku": "Actions Linux",
        "quantity": 10,
        "unitType": "minutes",
        "repositoryName": "a/b",
        "grossAmount": "0.05",
        "netAmount": "0.03",
        "discountAmount": "0.02",
    }
    responses = iter(
        [
            {"workflow_runs": [run]},
            {"jobs": [job]},
            {"billable": {}},
            404,
            {"usageItems": [item]},
            {"usageItems": []},
        ]
    )
    urls = []

    def fake_open(request, timeout):
        assert request.get_header("Authorization") == "Bearer fixture-only-key"
        urls.append(request.full_url)
        data = next(responses)
        if data == 404:
            raise HTTPError(request.full_url, 404, "", {}, BytesIO())
        result = BytesIO(json.dumps(data).encode())
        result.status, result.headers = 200, {}
        return result

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return END

    with (
        patch("ci_cost_guardian.cli.datetime", Clock),
        patch("ci_cost_guardian.providers.github.client.build_opener") as factory,
    ):
        factory.return_value.open = fake_open
        assert main([str(tmp_path), *ARGS, "--format", mode]) == 0
    clean_auth.assert_called_once()
    captured = capsys.readouterr()
    assert "fixture-only-key" not in captured.out + captured.err + repr(urls)
    assert len(urls) == 6 and "/organizations/a/" in urls[3]
    assert all("/users/a/" in url for url in urls[4:])
    if mode == "json":
        data = json.loads(captured.out)
        assert data["cost_analysis"]["auth_source"] == "gh_cli"
        assert data["cost_analysis"]["billed"]["effective_paid_amount"] is None
        assert D(data["forecast"]["calibration_error_pct"]) == 20
        assert D(data["forecast"]["estimated_amount_baseline"]) == D("1.8") / 14
    else:
        assert "gh_cli" in captured.out and "+20.00%" in captured.out
