"""Regra CCG002: Heurística contextual de runner potencialmente superdimensionado."""

from __future__ import annotations

from typing import Any

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, Job, Workflow

OS_SPECIFIC_HINTS = (
    "xcode",
    "xcodebuild",
    "swift",
    "cocoapods",
    "pod ",
    "ios",
    "macos",
    "brew ",
    "homebrew",
    "dmg",
    "notarize",
    "codesign",
    "windows",
    "msvc",
    "msbuild",
    "choco",
    "chocolatey",
    "powershell",
    "pwsh",
    "winget",
    "win32",
    ".exe",
    ".msi",
)

RELEASE_ONLY_EVENTS = {"release", "workflow_dispatch"}
PR_EVENTS = {"pull_request", "pull_request_target"}


def _extract_runner_labels(runs_on: Any) -> list[str]:
    if isinstance(runs_on, str):
        return [runs_on]
    if isinstance(runs_on, list):
        return [str(x) for x in runs_on]
    if isinstance(runs_on, dict):
        labels = runs_on.get("labels")
        group = runs_on.get("group")
        out: list[str] = []
        if isinstance(labels, list):
            out.extend(str(x) for x in labels)
        elif labels is not None:
            out.append(str(labels))
        if group is not None:
            out.append(str(group))
        return out
    return []


def _job_has_os_specific_signals(job: Job) -> bool:
    chunks = [job.id, job.name or ""]
    job_env = job.raw.get("env") if isinstance(job.raw, dict) else None
    if isinstance(job_env, dict) and any(
        str(key).upper().startswith(("MACOS_SIGN_", "MACOS_NOTARY_")) for key in job_env
    ):
        return True
    for step in job.steps:
        env = step.raw.get("env")
        if (
            isinstance(env, dict)
            and any(str(key).upper().startswith(("MACOS_SIGN_", "MACOS_NOTARY_")) for key in env)
            and "macos" in str(job.runs_on).lower()
        ):
            return True
        chunks.append(step.name or "")
        chunks.append(step.uses or "")
        chunks.append(step.run or "")
    haystack = " ".join(chunks).lower()
    return any(hint in haystack for hint in OS_SPECIFIC_HINTS)


def _is_tag_focused_workflow(workflow: Workflow) -> bool:
    """Identifica se o workflow é focado em tags sem gatilhos de PR."""
    if any(ev in PR_EVENTS for ev in workflow.triggers):
        return False
    push_cfg = workflow.triggers.get("push")
    if push_cfg is None:
        return False
    return bool(push_cfg.tags or push_cfg.tags_ignore)


class OversizedRunnerRule:
    """Identifica runners macOS/Windows em jobs aparentemente agnósticos de SO."""

    rule_id = "CCG002"
    description = "Suspeita contextual de runner macOS/Windows em tarefa sem sinal de uso nativo."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        # Workflows disparados exclusivamente para release/manual têm alta chance de build nativo.
        if workflow.triggers and set(workflow.triggers.keys()).issubset(RELEASE_ONLY_EVENTS):
            return []

        tag_focused = _is_tag_focused_workflow(workflow)
        findings: list[Finding] = []
        for job in workflow.jobs.values():
            if job.is_reusable_call or job.runs_on is None:
                continue

            labels = _extract_runner_labels(job.runs_on)
            expensive_labels = [
                lbl
                for lbl in labels
                if ("macos" in lbl.lower() or "windows" in lbl.lower()) and "${{" not in lbl
            ]
            if not expensive_labels:
                continue

            if _job_has_os_specific_signals(job):
                continue

            label_str = ", ".join(expensive_labels)
            if tag_focused:
                if job.environment is not None or "release" in job.id.lower():
                    continue
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="contextual_heuristic",
                        severity="low",
                        confidence="low",
                        file_path=workflow.file_path,
                        location=f"jobs.{job.id}",
                        line_number=job.line_number,
                        evidence=tr(
                            f"runs-on: {label_str} (tag-triggered workflow)",
                            f"runs-on: {label_str} (workflow com gatilho de tags)",
                        ),
                        title=tr(
                            f"{label_str} in a tag-triggered workflow (inconclusive)",
                            f"Runner {label_str} em workflow com gatilho de tags (inconclusivo)",
                        ),
                        explanation=(
                            tr(
                                "Tag builds often produce platform-specific releases. The YAML alone cannot establish waste.",
                                "Workflows acionados por `push.tags`/`tags-ignore` frequentemente geram "
                                "artefatos de release multiplataforma, mas também podem rodar validações. "
                                "Sem sinais nativos explícitos no YAML, não é possível afirmar desperdício.",
                            )
                        ),
                        suggestion=(
                            tr(
                                "Check for native binaries or tests before trying `ubuntu-latest`.",
                                "Confirme se este job gera binários ou testes específicos para esse SO; "
                                "se for uma etapa agnóstica de tag, avalie mover para `ubuntu-latest`.",
                            )
                        ),
                    )
                )
                continue

            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="contextual_heuristic",
                    severity="medium",
                    confidence="medium",
                    file_path=workflow.file_path,
                    location=f"jobs.{job.id}",
                    line_number=job.line_number,
                    evidence=f"runs-on: {label_str}",
                    title=tr(
                        f"Potentially oversized runner ({label_str})",
                        f"Runner potencialmente superdimensionado ({label_str})",
                    ),
                    explanation=(
                        tr(
                            "The YAML shows no clear OS requirement. Hosted macOS and Windows may cost more per minute than Linux. External scripts may still require them.",
                            "Runners macOS e Windows têm custo por minuto maior que Linux em repositórios "
                            "privados e não foram encontrados sinais explícitos de dependência de SO no YAML. "
                            "A ausência de sinais não prova compatibilidade com Linux.",
                        )
                    ),
                    suggestion=(
                        tr(
                            "Check tests and scripts for native requirements before trying `ubuntu-latest`.",
                            "Confirme se scripts externos ou testes deste job exigem macOS/Windows. "
                            "Se for agnóstico, avalie migrar para `ubuntu-latest`.",
                        )
                    ),
                )
            )
        return findings
