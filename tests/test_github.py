import json
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import TimePeriod
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.providers.base import (
    ProviderAuthError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderUnavailableError,
    UsageProvider,
)
from ci_cost_guardian.providers.github import GitHubActionsProvider
from ci_cost_guardian.providers.github.billing import repository_billing
from ci_cost_guardian.reporter import format_json_report

P = TimePeriod(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))
START = "2026-01-01T00:00:00Z"
RUN = {
    "id": 17,
    "run_attempt": 1,
    "created_at": START,
    "run_started_at": START,
    "status": "completed",
    "conclusion": "success",
}
JOB = {
    "id": 31,
    "run_id": 17,
    "status": "completed",
    "conclusion": "success",
    "started_at": START,
    "completed_at": "2026-01-01T00:00:59Z",
    "labels": ["ubuntu-latest"],
}
ITEM = {
    "date": "2026-01-01",
    "product": "Actions",
    "sku": "Actions Linux",
    "quantity": 1,
    "unitType": "minutes",
    "pricePerUnit": 0.006,
    "grossAmount": 0.006,
    "netAmount": 0.004,
    "discountAmount": 0.002,
    "repositoryName": "a/b",
}
RUNS = {"workflow_runs": [RUN]}
JOBS = {"jobs": [JOB]}
TIMING = {"run_duration_ms": 59000, "billable": {"UBUNTU": {"total_ms": 59000}}}


class FakeHTTP:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, request, timeout):
        assert request.get_method() == "GET" and timeout > 0
        assert request.get_header("Authorization") == "Bearer secret-test"
        self.urls.append(request.full_url)
        data = self.responses.pop(0)
        headers = {}
        if isinstance(data, tuple):
            data, headers = data
        if isinstance(data, Exception):
            raise data
        if isinstance(data, int):
            raise HTTPError(request.full_url, data, "secret-test", headers, BytesIO(b"secret-test"))
        res = BytesIO(data if isinstance(data, bytes) else json.dumps(data).encode())
        res.status = 200
        res.headers = headers
        return res


def provider(*responses):
    return GitHubActionsProvider("secret-test", opener=FakeHTTP(*responses))


def fetch(p, **kw):
    return p.fetch_workflow_usage("a", "b", P, **kw)


@pytest.fixture(autouse=True)
def no_sleep():
    with patch("ci_cost_guardian.providers.github.client.sleep"):
        yield


def test_pagination_paths_and_timing():
    link = {"Link": '<https://example.org/other>; rel="next"'}
    http = FakeHTTP((RUNS, link), RUNS, (JOBS, link), JOBS, TIMING)
    p = GitHubActionsProvider("secret-test", opener=http)
    assert isinstance(p, UsageProvider)
    data = fetch(p)
    assert len(data.jobs) == len(data.runs) == 2 and not data.metadata.truncated
    assert data.timings[0].billable_ms_by_os["UBUNTU"] == 59000
    assert all(url.startswith("https://api.github.com/repos/a/b/") for url in http.urls)
    assert "created=" in http.urls[0] and "page=2" in http.urls[1]
    assert "/17/jobs?filter=all" in http.urls[2] and "/timing" in http.urls[4]
    assert "secret-test" not in repr(data)


def test_rerun_and_missing_timing():
    latest = {**RUN, "run_attempt": 2}
    data = fetch(
        provider(
            {"workflow_runs": [latest]},
            RUN,
            {"jobs": [{**JOB, "run_attempt": 1}, {**JOB, "id": 32, "run_attempt": 2}]},
            404,
        )
    )
    assert {r.run_attempt for r in data.runs} == {1, 2}
    assert len(data.jobs) == 2 and not data.metadata.truncated and not data.timings


@pytest.mark.parametrize(
    "code,error",
    [
        (401, ProviderAuthError),
        (403, ProviderPermissionError),
        (404, ProviderUnavailableError),
        (429, ProviderRateLimitError),
        (503, ProviderUnavailableError),
        (302, ProviderUnavailableError),
        (b"bad", ProviderUnavailableError),
        (URLError("secret-test"), ProviderUnavailableError),
    ],
)
def test_failures(code, error):
    with pytest.raises(error) as exc:
        fetch(provider(code, code))
    assert "secret-test" not in str(exc.value)


@pytest.mark.parametrize("code", [401, 403, 404, 429, 500, 503])
def test_billing_outage(code):
    result = provider(code, code).fetch_billing_usage("organization", "a", P)
    assert result.status == "unavailable"
    assert "secret-test" not in result.unavailable_reason
    assert repository_billing(result, "a/b", P).net_amount is None


def test_no_token_invalid_path_and_window(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with patch("subprocess.run", side_effect=FileNotFoundError):
        assert GitHubActionsProvider().client.auth_source == "unauthenticated"
    with pytest.raises(ProviderAuthError):
        fetch(GitHubActionsProvider("bad\nvalue", opener=FakeHTTP()))
    with pytest.raises(ValueError):
        provider().fetch_workflow_usage("a", "..", P)
    with pytest.raises(ValueError):
        provider().fetch_workflow_usage("a", "b", TimePeriod(P.start, P.start))


def test_rate_limit_and_retry():
    p = provider((403, {"Retry-After": "37"}))
    with pytest.raises(ProviderRateLimitError) as exc:
        fetch(p)
    assert exc.value.retry_after_seconds == 37
    data = fetch(provider((RUNS, {"X-RateLimit-Remaining": "0"})))
    assert data.metadata.truncated and data.metadata.rate_limit.remaining == 0
    assert fetch(provider(503, RUNS, JOBS, TIMING)).jobs


def test_partial_invalid_and_pages():
    assert fetch(provider({**RUNS, "total_count": 3}, JOBS, TIMING), max_pages=1).metadata.truncated
    assert fetch(provider(RUNS, {"jobs": [{}]}, 404)).metadata.truncated
    assert fetch(provider(RUNS, 403, 404)).metadata.truncated
    assert not fetch(provider({"workflow_runs": [{**RUN, "created_at": P.end.isoformat()}]})).runs


@pytest.mark.parametrize("scope", ["organization", "enterprise", "user"])
def test_direct_billing(scope):
    http = FakeHTTP(
        {
            "usageItems": [
                ITEM,
                {**ITEM, "repositoryName": "a/c"},
                {**ITEM, "product": "Copilot"},
                {**ITEM, "date": "2026-01-02"},
                {**ITEM, "unitType": "GB"},
            ]
        }
    )
    result = GitHubActionsProvider("secret-test", opener=http).fetch_billing_usage(scope, "a", P)
    assert f"/{scope}s/a/settings/billing/usage?year=2026&month=1" in http.urls[0]
    billed = repository_billing(result, "a/b", P)
    assert billed.status == "available" and billed.net_amount == Decimal("0.004")
    assert billed.effective_paid_amount is None and billed.gross_amount == Decimal("0.006")


def test_no_inferred_billing():
    for rows in (
        [ITEM, ITEM],
        [{**ITEM, "netAmount": None}],
        [{**ITEM, "quantity": None}],
        [{**ITEM, "repositoryName": None}],
        [],
    ):
        r = provider({"usageItems": rows}).fetch_billing_usage("user", "a", P)
        billed = repository_billing(r, "a/b", P)
        assert billed.status != "available" and billed.effective_paid_amount is None
        if len(rows) != 2:
            assert billed.net_amount is None


def test_partial_month_failure():
    period = TimePeriod(P.start, datetime(2026, 2, 3, tzinfo=UTC))
    result = provider({"usageItems": [ITEM]}, 403).fetch_billing_usage("user", "a", period)
    assert result.status == "partial" and result.metadata.truncated


def test_net_delta_and_minutes_reported_separately(workflow, capsys):
    row = {**ITEM, "quantity": 3, "grossAmount": 0.018, "netAmount": 0.016}
    p = provider(RUNS, JOBS, TIMING, {"usageItems": [row]})
    with patch("ci_cost_guardian.cli.GitHubActionsProvider", return_value=p):
        assert (
            main(
                [
                    workflow,
                    *BASE,
                    "--billing-scope",
                    "user",
                    "--allowance-usd",
                    "0.003",
                    "--format",
                    "json",
                ]
            )
            == 0
        )
    costs = json.loads(capsys.readouterr().out)["cost_analysis"]
    assert costs["estimated"]["estimated_amount"] == "0.003"
    assert costs["billed"]["net_amount"] == "0.016"
    assert {"GROSS_DELTA", "MINUTE_DELTA", "NET_DELTA", "DISCOUNTS", "ALLOWANCE"} <= {
        r["code"] for r in costs["divergences"]
    }


def test_malformed_numeric_no_invented_data():
    with pytest.raises(ProviderUnavailableError):
        fetch(provider(b'{"workflow_runs": [], "total_count": NaN}'))
    result = provider({"usageItems": [{**ITEM, "netAmount": -1}]}).fetch_billing_usage(
        "organization", "a", P
    )
    assert result.status == "unavailable"


def test_retry_after_on_unavailable_stops_calls():
    http = FakeHTTP((503, {"Retry-After": "45"}))
    p = GitHubActionsProvider("secret-test", opener=http)
    with pytest.raises(ProviderRateLimitError) as caught:
        fetch(p)
    assert caught.value.retry_after_seconds == 45
    assert p.fetch_billing_usage("user", "a", P).status == "unavailable"
    assert len(http.urls) == 1


def test_billing_pagination_and_boundary():
    period = TimePeriod(P.start, datetime(2026, 2, 2, tzinfo=UTC))
    http = FakeHTTP(
        ({"usageItems": [ITEM]}, {"Link": '<https://other.invalid>; rel="next"'}),
        {"usageItems": [{**ITEM, "date": "2026-01-31"}]},
        {"usageItems": [{**ITEM, "date": "2026-02-01"}, {**ITEM, "date": "2026-02-02"}]},
    )
    r = GitHubActionsProvider("secret-test", opener=http).fetch_billing_usage(
        "enterprise", "ent", period
    )
    assert repository_billing(r, "a/b", period).net_amount == Decimal("0.012")
    assert len(http.urls) == 3 and "page=2" in http.urls[1] and "month=2" in http.urls[2]


def test_budget_preserves_partial_jobs():
    http = FakeHTTP(RUNS, JOBS)
    data = fetch(GitHubActionsProvider("secret-test", opener=http, max_requests=2))
    assert data.jobs and not data.timings and len(http.urls) == 2


BASE = ["--with-usage", "--repo", "a/b", "--since", "2026-01-01", "--until", "2026-01-02"]


@pytest.fixture
def workflow(tmp_path):
    path = tmp_path / "ci.yml"
    path.write_text(
        "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n", encoding="utf8"
    )
    return str(path)


def test_cli_offline_schema_and_codes(workflow, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-test")
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory:
        assert main([workflow, "--format", "json", "--fail-on", "medium"]) == 1
        factory.assert_not_called()
    out = capsys.readouterr().out
    assert out.strip() == format_json_report(analyze_path(workflow))
    assert set(json.loads(out)) == {
        "target",
        "workflows_scanned",
        "summary",
        "findings",
        "errors",
        "disclaimer",
    }


@pytest.mark.parametrize(
    "extra",
    [
        ["--repo", "a/b"],
        ["--with-usage"],
        [*BASE, "--repo", "a/.."],
        [*BASE, "--until", "2025-12-31"],
        [*BASE, "--since", "2026-01-01T00:00"],
        [*BASE, "--until", "2026-01-01T01:00Z", "--billing-scope", "user"],
        [*BASE, "--billing-scope", "enterprise"],
        [*BASE, "--credits", "NaN"],
        [*BASE, "--allowance-minutes", "-1"],
        [*BASE, "--max-pages", "0"],
    ],
)
def test_cli_invalid_no_request(workflow, extra):
    with (
        patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory,
        pytest.raises(SystemExit) as err,
    ):
        main([workflow, *extra])
    assert err.value.code == 2
    factory.assert_not_called()


@pytest.mark.parametrize("mode", ["text", "json"])
def test_cli_e2e(workflow, capsys, mode, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-test")
    http = FakeHTTP(RUNS, JOBS, TIMING, {"usageItems": [ITEM]})
    with patch("ci_cost_guardian.providers.github.client.build_opener") as factory:
        factory.return_value.open = http
        assert (
            main(
                [
                    "--lang",
                    "pt-BR",
                    workflow,
                    *BASE,
                    "--billing-scope",
                    "organization",
                    "--format",
                    mode,
                ]
            )
            == 0
        )
    out = capsys.readouterr().out
    assert "secret-test" not in out and len(http.urls) == 4
    if mode == "json":
        obj = json.loads(out)
        costs = obj.pop("cost_analysis")
        assert obj == json.loads(format_json_report(analyze_path(workflow)))
        assert costs["observed"]["period"]["start"] == START
        assert costs["observed"]["total_rounded_minutes"] == 1
        assert costs["estimated"]["estimated_amount"] == "0.006"
        assert costs["billed"]["net_amount"] == "0.004"
        assert costs["billed"]["effective_paid_amount"] is None
        assert "NET_DELTA" in {d["code"] for d in costs["divergences"]}
    else:
        assert "Efetivamente pago — não informado" in out and "líquido USD 0.004" in out


def test_missing_token_does_not_hide_static_results(workflow, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with (
        patch("subprocess.run", side_effect=FileNotFoundError),
        patch("ci_cost_guardian.providers.github.client.build_opener") as factory,
    ):
        factory.return_value.open.side_effect = HTTPError(
            "https://api.github.com/", 404, "", {}, BytesIO()
        )
        assert main([workflow, *BASE, "--format", "json", "--billing-scope", "user"]) == 0
    obj = json.loads(capsys.readouterr().out)
    assert obj["findings"] and obj["cost_analysis"]["observed"] is None
    assert obj["cost_analysis"]["billed"]["status"] == "unavailable"


def test_no_billing_without_scope_and_declared_public(workflow, capsys):
    p = provider(RUNS, JOBS, 404)
    with patch("ci_cost_guardian.cli.GitHubActionsProvider", return_value=p):
        assert main([workflow, *BASE, "--format", "json", "--public"]) == 0
    costs = json.loads(capsys.readouterr().out)["cost_analysis"]
    assert costs["billed"] is None and costs["estimated"]["estimated_amount"] == "0"


def test_corpus_runner_and_cache():
    root = Path(__file__).resolve().parents[1] / "benchmarks" / "workflows"
    for path, code in (
        ("junegunn__fzf/.github/workflows/release.yml", "CCG002"),
        ("astral-sh__ruff/.github/workflows/sign-release-binaries.yml", "CCG007"),
    ):
        report = analyze_path(root / path)
        assert report.workflows_scanned == 1 and not report.errors
        assert code not in {f.rule_id for f in report.findings}


def test_ccg002_release_macos_signing_job_is_exempt():
    report = analyze_path(
        Path(__file__).resolve().parents[1]
        / "benchmarks/workflows/junegunn__fzf/.github/workflows/release.yml"
    )
    assert not [finding for finding in report.findings if finding.rule_id == "CCG002"]


def test_cli_billing_provider_error_degrades_gracefully(workflow, capsys):
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as factory:
        factory.return_value.client.auth_source = "explicit"
        factory.return_value.fetch_workflow_usage.side_effect = ProviderUnavailableError("offline")
        factory.return_value.fetch_billing_usage.side_effect = ProviderUnavailableError(
            "billing offline"
        )
        assert main([workflow, *BASE, "--billing-scope", "user", "--format", "json"]) == 0
    costs = json.loads(capsys.readouterr().out)["cost_analysis"]
    codes = {item["code"] for item in costs["divergences"]}
    assert "BILLING_PROVIDER_ERROR" in codes


def test_ccg007_skips_only_pure_offline_wheels(tmp_path):
    path = tmp_path / "offline.yml"
    content = """on: push
jobs:
  one:
    runs-on: ubuntu-latest
    steps:
      - run: pip install wheel.whl --no-index --no-deps
  two:
    runs-on: ubuntu-latest
    steps:
      - run: pip install another.whl --no-index --no-deps
"""
    path.write_text(content, encoding="utf-8")
    assert not [finding for finding in analyze_path(path).findings if finding.rule_id == "CCG007"]


def test_cache_network_install_still_flagged(tmp_path):
    path = tmp_path / "ci.yml"
    job = "    runs-on: ubuntu-latest\n    steps:\n      - run: |\n          pip install a.whl --no-index --no-deps\n          pip install -r requirements.txt\n"
    path.write_text("on: push\njobs:\n  lint:\n" + job + "  test:\n" + job, encoding="utf8")
    assert any(f.rule_id == "CCG007" for f in analyze_path(path).findings)
