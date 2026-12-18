"""Regra CCG007 — Cache Intelligence (setup repetido sem cache por job)."""

from __future__ import annotations

from collections import defaultdict

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, Job, JobContext, RepositoryContext, WorkflowContext


def _only_offline_wheels(job: Job) -> bool:
    """Verificação de wheels baixados sem resolução de dependências."""
    found = False
    for step in job.steps:
        script = (step.run or "").lower()
        if any(cmd in script for cmd in ("poetry install", "uv sync", "pipenv install")):
            return False
        for line in script.splitlines():
            if "pip install" not in line:
                continue
            if line.count("pip install") != 1 or not {"--no-index", "--no-deps"} <= set(
                line.split()
            ):
                return False
            found = True
    return found


class CacheIntelligenceRule:
    """CCG007: Detecta jobs repetindo instalação do mesmo ecossistema sem cache individual."""

    rule_id = "CCG007"
    description = "Detecta setup repetido de dependências entre jobs sem uso de cache."

    def evaluate(
        self,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> list[Finding]:
        del repo_ctx
        findings: list[Finding] = []
        wf = workflow_ctx.workflow

        jobs_by_eco: dict[str, list[JobContext]] = defaultdict(list)
        for job_ctx in workflow_ctx.jobs.values():
            if job_ctx.job.is_reusable_call:
                continue
            for eco in job_ctx.ecosystems:
                if eco == "python" and _only_offline_wheels(job_ctx.job):
                    continue
                jobs_by_eco[eco].append(job_ctx)

        for eco, job_list in jobs_by_eco.items():
            if len(job_list) < 2:
                continue

            uncached_jobs = [j for j in job_list if not j.has_cache]
            if not uncached_jobs:
                continue

            cached_ids = [j.job.id for j in job_list if j.has_cache]
            uncached_ids = [j.job.id for j in uncached_jobs]
            first_line = uncached_jobs[0].job.line_number

            cached_note = (
                tr(
                    f" (cache configured for {', '.join(cached_ids)})",
                    f" (já com cache em: {', '.join(cached_ids)})",
                )
                if cached_ids
                else ""
            )
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="contextual_heuristic",
                    severity="low",
                    confidence="medium",
                    file_path=wf.file_path,
                    location=f"jobs ({', '.join(uncached_ids)})",
                    line_number=first_line,
                    evidence=(
                        tr(
                            f"{len(uncached_ids)} of {len(job_list)} jobs using {eco} lack explicit caching: {', '.join(uncached_ids)}{cached_note}.",
                            f"{len(uncached_ids)} de {len(job_list)} job(s) com setup '{eco}' "
                            f"estão sem cache: {', '.join(uncached_ids)}{cached_note}.",
                        )
                    ),
                    title=(
                        tr(
                            f"Repeated {eco} setup without explicit caching ({len(uncached_ids)} affected)",
                            f"Setup repetido de '{eco}' sem cache em {len(uncached_ids)} job(s)",
                        )
                    ),
                    explanation=(
                        tr(
                            "Multiple jobs use this ecosystem. The listed jobs have no recognized explicit cache configuration.",
                            "Vários jobs independentes instalam dependências do mesmo ecossistema, "
                            "mas os jobs apontados não possuem `actions/cache` nem cache nativo na "
                            "action de setup.",
                        )
                    ),
                    suggestion=(
                        tr(
                            f"Enable native {eco} caching or configure `actions/cache` for {', '.join(uncached_ids)}. Keep jobs separate for isolation and parallelism.",
                            f"Habilite cache nativo na action de setup de '{eco}' ou configure "
                            f"`actions/cache` especificamente nos jobs {', '.join(uncached_ids)} "
                            "(mantendo os jobs separados para preservar paralelismo e isolamento).",
                        )
                    ),
                )
            )

        return findings
