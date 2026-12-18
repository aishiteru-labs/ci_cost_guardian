"""Regra CCG003: Aviso preventivo para jobs sem `timeout-minutes` definido."""

from __future__ import annotations

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, Job, Workflow


def _uses_ubuntu_slim(job: Job) -> bool:
    if isinstance(job.runs_on, str):
        return job.runs_on.strip().lower() == "ubuntu-slim"
    if isinstance(job.runs_on, list):
        return any(str(item).strip().lower() == "ubuntu-slim" for item in job.runs_on)
    if isinstance(job.runs_on, dict):
        labels = job.runs_on.get("labels")
        if isinstance(labels, str):
            return labels.strip().lower() == "ubuntu-slim"
        if isinstance(labels, list):
            return any(str(item).strip().lower() == "ubuntu-slim" for item in labels)
    return False


class TimeoutRule:
    """Verifica jobs executáveis que não definem `timeout-minutes` explícito."""

    rule_id = "CCG003"
    description = "Aviso preventivo quando `timeout-minutes` não está definido no job."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        findings: list[Finding] = []
        for job in workflow.jobs.values():
            # Workflows reutilizáveis (`jobs.<id>.uses`) não aceitam `timeout-minutes`.
            if job.is_reusable_call or not (job.runs_on or job.steps):
                continue
            if job.timeout_minutes is not None:
                continue
            # Runners single-CPU (`ubuntu-slim`) já possuem limite rígido de 15 min no GitHub.
            if _uses_ubuntu_slim(job):
                continue

            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="preventive",
                    severity="low",
                    confidence="high",
                    file_path=workflow.file_path,
                    location=f"jobs.{job.id}",
                    line_number=job.line_number,
                    evidence=tr(
                        f"jobs.{job.id} has no `timeout-minutes`",
                        f"jobs.{job.id} sem campo `timeout-minutes`",
                    ),
                    title=tr("Job has no explicit timeout", "Job sem `timeout-minutes` definido"),
                    explanation=(
                        tr(
                            "A stalled job can run until the platform limit. GitHub Actions normally defaults to 360 minutes. This check cannot establish waste.",
                            "Por padrão, o GitHub Actions usa `timeout-minutes: 360` (6 horas) para "
                            "jobs em runners padrão e self-hosted. Este é um aviso preventivo, não prova "
                            "de desperdício atual.",
                        )
                    ),
                    suggestion=(
                        tr(
                            "Set `timeout-minutes` above the job’s normal duration, for example `timeout-minutes: 15` for a short job.",
                            "Defina `timeout-minutes` compatível com o tempo esperado do job "
                            "(ex.: `timeout-minutes: 15`) para evitar consumo prolongado em travamentos.",
                        )
                    ),
                )
            )
        return findings
