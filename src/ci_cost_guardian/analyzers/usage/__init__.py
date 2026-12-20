"""Medição offline por tentativa. Sem inferência de preços ou de faturamento."""

import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from ci_cost_guardian.cost_models import (
    CostEvidence,
    ObservedUsage,
    RunnerUsageBreakdown,
    TimePeriod,
)
from ci_cost_guardian.i18n import tr
from ci_cost_guardian.providers.base import UsageFetchResult


def classify_runner(labels):
    labels = sorted({s.strip().lower() for s in labels if s.strip()})
    if "self-hosted" in labels:
        return "self_hosted", "self-hosted", ""
    matches = set()
    for label in labels:
        if re.fullmatch(r"(linux|windows)_\d+_core(_arm|_gpu|_advanced)?|macos_x?l", label):
            matches.add(("larger", label, label))
        elif re.fullmatch(r"macos-(latest|\d+)-(large|xlarge)", label):
            matches.add(("larger", label, "macos_xl" if label.endswith("xlarge") else "macos_l"))
        elif re.fullmatch(
            r"(ubuntu|windows|macos)-(latest|\d+(\.\d+)?)(-arm64|-arm|-intel)?", label
        ):
            os = label.split("-")[0]
            matches.add((os, label, os + "-arm" if "-arm" in label and os != "macos" else os))
        elif label == "ubuntu-slim":
            matches.add(("ubuntu", label, label))
        elif re.search(r"(^|[-_])(larger|x?large|\d+-cores?)([-_]|$)", label):
            matches.add(("larger", label, label))
    if len(matches) == 1:
        return matches.pop()
    return "unknown", ",".join(labels) or "unknown", ""


def _seconds(delta):
    return Decimal(delta // timedelta(microseconds=1)).scaleb(-6)


class GitHubUsageAnalyzer:
    def analyze(self, data: UsageFetchResult, repository: str, period: TimePeriod) -> ObservedUsage:
        missing = set()
        if data.metadata.truncated:
            missing.add("collection_truncated")
        runs = {}
        duplicates = 0
        for run in data.runs:
            if not period.start <= (run.run_started_at or run.created_at) < period.end:
                continue
            key = run.run_id, run.run_attempt
            if key in runs:
                duplicates += 1
                old = runs[key]
                if (old.status == "completed", old.updated_at or old.created_at) >= (
                    run.status == "completed",
                    run.updated_at or run.created_at,
                ):
                    continue
            runs[key] = run

        jobs = {}
        repeated = 0
        for job in data.jobs:
            key = job.run_id, job.run_attempt, job.job_id
            if key[:2] not in runs:
                if job.started_at and period.start <= job.started_at < period.end:
                    missing.add(f"orphan_job:{key}")
                continue
            if key in jobs:
                repeated += 1
                old = jobs[key]
                if old.completed_at and job.completed_at and old != job:
                    missing.add(f"conflict:{key}")
                if old.completed_at or not job.completed_at:
                    continue
            jobs[key] = job

        spans = defaultdict(list)
        seen = set()
        groups = defaultdict(list)
        records = []
        for key, job in sorted(jobs.items()):
            seen.add(key[:2])
            start, end = job.started_at, job.completed_at
            if job.conclusion == "skipped":
                continue
            if not start or not end or end < start:
                missing.add(f"job_interval:{key}")
                continue
            if not period.start <= start < period.end:
                continue
            if end > start:
                spans[key[:2]].append((start, end))
            seconds = _seconds(end - start)
            minutes = int(seconds // 60) + int(bool(seconds % 60))
            category, label, sku = classify_runner(job.labels)
            record = {
                "run_id": job.run_id,
                "attempt": job.run_attempt,
                "job_id": job.job_id,
                "started_at": start,
                "seconds": seconds,
                "minutes": minutes,
                "category": category,
                "label": label,
                "sku": sku,
                "cancelled": job.conclusion == "cancelled",
                "failed": job.conclusion == "failure",
            }
            records.append(record)
            groups[category, label].append(record)

        wall = Decimal(0)
        parallel = 0
        for key, run in runs.items():
            if key not in seen:
                missing.add(f"jobs:{key}")
            if run.status != "completed":
                missing.add(f"in_progress:{key}")
            intervals = sorted(spans[key])
            if not intervals:
                continue
            first, latest = intervals[0]
            overlap = False
            for start, end in intervals[1:]:
                overlap |= start < latest
                latest = max(latest, end)
            parallel += int(overlap)
            wall += _seconds(latest - first)
        breakdown = tuple(
            RunnerUsageBreakdown(
                category,
                label,
                sum((r["seconds"] for r in rows), Decimal(0)),
                sum(r["minutes"] for r in rows),
                len(rows),
                sum(r["cancelled"] for r in rows),
                category not in ("self_hosted", "unknown"),
            )
            for (category, label), rows in sorted(groups.items())
        )
        evidence = CostEvidence(
            "github_actions_jobs",
            "github",
            period,
            data.metadata.collected_at,
            "job_start_utc_ceil_per_job",
            "low" if missing else "high",
            missing_data=tuple(sorted(missing)),
            source_refs=data.metadata.endpoints_called,
            limitations=(
                tr(
                    "Attempts and jobs are selected by start time in [start, end). Full job durations are counted.",
                    "Janela [início, fim) por início de tentativa e job. Duração integral do job.",
                ),
                tr(
                    "Wall time is summed per attempt from first start to last measured finish.",
                    "Tempo de parede somado por tentativa, do primeiro início ao último fim medido.",
                ),
                tr(
                    "Run timing is diagnostic only. Retries of runs created before the window can be missing.",
                    "Timing por run é diagnóstico e não é somado aos jobs. Reruns de runs criadas antes da janela podem faltar.",
                ),
            ),
            metadata={
                "jobs": records,
                "duplicate_jobs": repeated,
                "timings": data.timings,
                "pages": data.metadata.pages_fetched,
                "rate_limit": data.metadata.rate_limit,
                "timing_unavailable": bool(runs) and len(data.timings) < len({k[0] for k in runs}),
                "jobs_seen": len(jobs),
            },
        )
        return ObservedUsage(
            "github",
            repository,
            period,
            len(runs),
            sum(r.status == "completed" and r.conclusion != "cancelled" for r in runs.values()),
            sum(r.conclusion == "cancelled" for r in runs.values()),
            duplicates,
            len(records),
            parallel,
            wall,
            sum((r["seconds"] for r in records), Decimal(0)),
            sum(r["minutes"] for r in records),
            evidence,
            breakdown,
        )
