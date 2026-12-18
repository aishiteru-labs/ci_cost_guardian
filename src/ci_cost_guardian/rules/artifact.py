"""Regra CCG004: Aviso informativo para upload-artifact sem `retention-days`."""

from __future__ import annotations

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, Workflow


def _is_upload_artifact_action(uses: str | None) -> bool:
    if not uses:
        return False
    action_ref = uses.split("@", 1)[0].strip().lower()
    return action_ref == "actions/upload-artifact"


class ArtifactRetentionRule:
    """Identifica steps com `actions/upload-artifact` sem `retention-days` explícito."""

    rule_id = "CCG004"
    description = "Aviso informativo quando `upload-artifact` não define `retention-days`."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        findings: list[Finding] = []
        for job in workflow.jobs.values():
            if job.is_reusable_call:
                continue
            for idx, step in enumerate(job.steps, start=1):
                if not _is_upload_artifact_action(step.uses):
                    continue
                if "retention-days" in step.with_args:
                    continue

                step_label = step.name or f"step #{idx}"
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="informational",
                        severity="info",
                        confidence="low",
                        file_path=workflow.file_path,
                        location=f"jobs.{job.id}.{step_label}",
                        line_number=step.line_number or job.line_number,
                        evidence=tr(
                            f"uses: {step.uses} without `with.retention-days`",
                            f"uses: {step.uses} sem `with.retention-days`",
                        ),
                        title=tr(
                            "Artifact has no explicit retention period",
                            "Artifact sem retenção explícita (`retention-days`)",
                        ),
                        explanation=(
                            tr(
                                "The repository or organization policy determines how long the artifact is kept.",
                                "Este artefato não define uma retenção própria; a política global do "
                                "repositório ou organização (90 dias por padrão, se não alterada) determinará o prazo.",
                            )
                        ),
                        suggestion=(
                            tr(
                                "For short-lived reports or intermediate builds, consider adding `retention-days: 7` under `with`.",
                                "Se o artefato for temporário (ex.: relatório de teste ou build intermediário), "
                                "considere definir `retention-days: 7` (ou menor) em `with:`.",
                            )
                        ),
                    )
                )
        return findings
