"""GitHub REST, somente leitura. Consultas temporais em UTC."""

from datetime import UTC, datetime, timedelta

from ci_cost_guardian.i18n import tr

from ...cost_models import TimePeriod, ensure_utc_datetime
from ..base import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderUnavailableError,
    RawRunTiming,
    RawWorkflowJob,
    RawWorkflowRun,
    UsageFetchResult,
)
from .billing import fetch_billing
from .client import Client, Collection, identifier

_BAD = (KeyError, TypeError, ValueError, AttributeError, OverflowError)


def _time(value):
    if value is None:
        return None
    return ensure_utc_datetime(datetime.fromisoformat(value), "timestamp")


def _positive(n):
    if type(n) is not int or n < 1:
        raise ValueError
    return n


def _run(row):
    created = _time(row["created_at"])
    if not created:
        raise ValueError
    return RawWorkflowRun(
        _positive(row["id"]),
        _positive(row["run_attempt"]),
        row.get("workflow_id"),
        row.get("path"),
        row.get("name"),
        row.get("event", ""),
        row["status"],
        row.get("conclusion"),
        created,
        _time(row.get("run_started_at")),
        _time(row.get("updated_at")),
    )


def _job(row, run):
    labels = row.get("labels") or []
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        raise ValueError
    attempt = row.get("run_attempt", 1 if run.run_attempt == 1 else None)
    if row.get("run_id", run.run_id) != run.run_id or _positive(attempt) > run.run_attempt:
        raise ValueError
    return RawWorkflowJob(
        _positive(row["id"]),
        run.run_id,
        attempt,
        row.get("name", ""),
        row["status"],
        row.get("conclusion"),
        _time(row.get("started_at")),
        _time(row.get("completed_at")),
        row.get("runner_name"),
        row.get("runner_group_name"),
        labels,
    )


def _iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check(period):
    if not isinstance(period, TimePeriod) or period.start >= period.end:
        raise ValueError(
            tr("A nonempty UTC window is required.", "Janela UTC não vazia obrigatória.")
        )


class GitHubActionsProvider:
    provider_name = "github"

    def __init__(self, token=None, *, opener=None, timeout=15, max_requests=500):
        self.client = Client(token, opener=opener, timeout=timeout, max_requests=max_requests)

    def fetch_workflow_usage(self, owner, repo, period, *, max_pages=10):
        _check(period)
        root = f"/repos/{identifier(owner)}/{identifier(repo)}/actions/runs"
        c = Collection(self.client)
        runs = []
        jobs = []
        timings = []
        latest = {}
        created = _iso(period.start) + ".." + _iso(period.end - timedelta(microseconds=1))
        try:
            for row in c.rows(root, "workflow_runs", max_pages, created=created):
                try:
                    run = _run(row)
                except _BAD:
                    c.truncated = True
                    continue
                if not period.start <= run.created_at < period.end:
                    continue
                runs.append(run)
                if run.run_id not in latest or run.run_attempt > latest[run.run_id].run_attempt:
                    latest[run.run_id] = run
            if len(runs) >= 1000:
                c.truncated = True
            known = {(r.run_id, r.run_attempt) for r in runs}
            timing_enabled = True
            for rid, run in latest.items():
                path = f"{root}/{rid}"
                try:
                    for attempt in range(1, run.run_attempt):
                        if (rid, attempt) in known:
                            continue
                        obj, _ = c.get(f"{path}/attempts/{attempt}")
                        earlier = _run(obj)
                        if (earlier.run_id, earlier.run_attempt) != (rid, attempt):
                            raise ValueError
                        runs.append(earlier)
                except _BAD + (ProviderUnavailableError,):
                    c.truncated = True
                try:
                    for row in c.rows(path + "/jobs", "jobs", max_pages, filter="all"):
                        try:
                            jobs.append(_job(row, run))
                        except _BAD:
                            c.truncated = True
                except (ProviderAuthError, ProviderRateLimitError):
                    raise
                except ProviderError:
                    c.truncated = True
                if timing_enabled:
                    try:
                        obj, _ = c.get(path + "/timing")
                        by_os = {k: int(v["total_ms"]) for k, v in obj.get("billable", {}).items()}
                        timings.append(RawRunTiming(rid, obj.get("run_duration_ms"), by_os))
                    except (ProviderAuthError, ProviderRateLimitError):
                        raise
                    except _BAD + (ProviderError,):
                        timing_enabled = False
        except ProviderError as exc:
            if not runs:
                raise
            c.truncated = True
            # Preserva a causa sem copiar headers, token, URLs externas ou corpo da resposta.
            c.refs.append(type(exc).__name__ + ": " + str(exc))
        return UsageFetchResult(runs, jobs, timings, c.metadata())

    def fetch_billing_usage(self, scope, account, period):
        _check(period)
        return fetch_billing(self.client, scope, identifier(account), period)
