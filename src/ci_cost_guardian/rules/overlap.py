"""Regra CCG005 — Workflow Overlap Intelligence (sobreposição entre push e pull_request)."""

from __future__ import annotations

import re

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import (
    Finding,
    JobContext,
    RepositoryContext,
    TriggerProfile,
    WorkflowContext,
)

PROTECTED_OR_INTEGRATION_BRANCHES = {
    "main",
    "master",
    "develop",
    "devel",
    "dev",
    "stable",
    "next",
    "canary",
    "staging",
    "prod",
    "production",
}
VERSION_BRANCH_RE = re.compile(r"^v?\d+(\.(\d+|x))+$", re.IGNORECASE)


def _is_protected_or_release_branch(pattern: str) -> bool:
    low = pattern.strip().lower()
    if low in PROTECTED_OR_INTEGRATION_BRANCHES:
        return True
    if VERSION_BRANCH_RE.match(low):
        return True
    return low.startswith(("release", "hotfix", "v0.", "v1.", "v2.", "v*"))


def _has_broad_or_overlapping_push(triggers: TriggerProfile) -> bool:
    """Verifica se `push` provavelmente colide com commits em branches de PR."""
    if triggers.push_tags or triggers.push_tags_ignore:
        return False
    if triggers.push_branches and all(
        _is_protected_or_release_branch(b) for b in triggers.push_branches
    ):
        return False
    if (
        triggers.push_paths
        and triggers.pr_paths
        and set(triggers.push_paths).isdisjoint(set(triggers.pr_paths))
    ):
        return False
    return not (
        triggers.push_branches
        and triggers.pr_branches
        and set(triggers.push_branches).isdisjoint(set(triggers.pr_branches))
    )


def _jobs_operationally_similar(a: JobContext, b: JobContext) -> bool:
    """Exige equivalência operacional real além do mesmo ID do job."""
    if a.job.uses and b.job.uses:
        return a.job.uses == b.job.uses
    if a.ecosystems and b.ecosystems and set(a.ecosystems) & set(b.ecosystems):
        return True
    a_cmds = {(s.run or "").strip() for s in a.job.steps if s.run}
    b_cmds = {(s.run or "").strip() for s in b.job.steps if s.run}
    if a_cmds and b_cmds and (a_cmds & b_cmds):
        return True
    a_uses = {(s.uses or "").split("@")[0] for s in a.job.steps if s.uses}
    b_uses = {(s.uses or "").split("@")[0] for s in b.job.steps if s.uses}
    non_trivial = (a_uses & b_uses) - {"actions/checkout"}
    return bool(non_trivial)


class WorkflowOverlapRule:
    """CCG005: Detecta sobreposição provável entre eventos `push` e `pull_request`."""

    rule_id = "CCG005"
    description = "Detecta execução duplicada provável entre gatilhos push e pull_request."

    def evaluate(
        self,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> list[Finding]:
        findings: list[Finding] = []
        triggers = workflow_ctx.triggers
        wf = workflow_ctx.workflow

        # Caso 1: Sobreposição intra-workflow (`push` + `pull_request` no mesmo arquivo)
        if triggers.has_push and triggers.has_pull_request:
            unguarded_jobs = [
                jid for jid, jctx in workflow_ctx.jobs.items() if not jctx.uses_event_name_condition
            ]
            if workflow_ctx.jobs and not unguarded_jobs:
                return findings
            if not _has_broad_or_overlapping_push(triggers):
                return findings

            on_line = (
                wf.triggers["push"].line_number or wf.triggers["pull_request"].line_number or 1
            )
            branch_info = (
                f"branches={list(triggers.push_branches)}"
                if triggers.push_branches
                else tr("no branch filter", "sem filtro de branches")
            )
            partial_note = (
                tr(
                    f" Jobs without a `github.event_name` condition: {', '.join(unguarded_jobs)}.",
                    f" Jobs sem filtro de `github.event_name`: {', '.join(unguarded_jobs)}.",
                )
                if len(unguarded_jobs) < len(workflow_ctx.jobs)
                else ""
            )
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="contextual_heuristic",
                    severity="medium",
                    confidence="medium",
                    file_path=wf.file_path,
                    location="on",
                    line_number=on_line,
                    evidence=(
                        tr(
                            f"Both `push` ({branch_info}) and `pull_request` trigger this workflow.{partial_note}",
                            f"Gatilhos `push` ({branch_info}) e `pull_request` ativos no mesmo "
                            f"workflow.{partial_note}",
                        )
                    ),
                    title=tr(
                        "Potential overlap between push and pull request runs",
                        "Sobreposição provável de execuções entre `push` e `pull_request`",
                    ),
                    explanation=(
                        tr(
                            "Pushing to a branch with an open pull request may trigger two similar runs.",
                            "Quando `push` não está restrito a branches de integração/release e coexiste "
                            "com `pull_request`, cada commit enviado a uma branch com PR aberto dispara "
                            "duas execuções semelhantes.",
                        )
                    ),
                    suggestion=(
                        tr(
                            "Limit `on.push.branches` to integration branches if pull request checks cover feature branches, or distinguish jobs with `if`.",
                            "Restrinja `on.push.branches` às branches de integração (ex.: `main`) se os "
                            "checks de PR já validam branches de feature, ou diferencie jobs via `if:`.",
                        )
                    ),
                )
            )
            return findings

        # Caso 2: Sobreposição inter-workflow conservadora (exige equivalência operacional real)
        if repo_ctx.is_partial or not triggers.has_push or triggers.has_pull_request:
            return findings
        if not _has_broad_or_overlapping_push(triggers):
            return findings

        my_job_ids = set(workflow_ctx.jobs.keys())
        if not my_job_ids:
            return findings

        for other in repo_ctx.workflows:
            if other.workflow.file_path == wf.file_path:
                continue
            if not other.triggers.has_pull_request or other.triggers.has_push:
                continue
            shared_ids = my_job_ids & set(other.jobs.keys())
            equivalent_jobs = [
                jid
                for jid in sorted(shared_ids)
                if _jobs_operationally_similar(workflow_ctx.jobs[jid], other.jobs[jid])
            ]
            if not equivalent_jobs:
                continue
            on_line = wf.triggers["push"].line_number or 1
            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="contextual_heuristic",
                    severity="medium",
                    confidence="low",
                    file_path=wf.file_path,
                    location="on.push",
                    line_number=on_line,
                    evidence=(
                        tr(
                            f"Broad pushes in {wf.file_path} and pull requests in {other.workflow.file_path} share similar jobs ({', '.join(equivalent_jobs)}).",
                            f"`push` amplo em {wf.file_path} e `pull_request` em "
                            f"{other.workflow.file_path} compartilham jobs operacionalmente "
                            f"equivalentes ({', '.join(equivalent_jobs)}).",
                        )
                    ),
                    title=tr(
                        "Push and pull request workflows may overlap",
                        "Possível sobreposição entre workflows distintos de `push` e `pull_request`",
                    ),
                    explanation=(
                        tr(
                            "Two workflows in this repository run similarly named jobs with equivalent operations on different events.",
                            "Dois workflows no mesmo repositório respondem a `push` amplo e `pull_request` "
                            "com jobs que compartilham identificadores e operações equivalentes.",
                        )
                    ),
                    suggestion=(
                        tr(
                            "Compare the checks and consider restricting `on.push.branches` to integration branches.",
                            "Verifique se ambos executam as mesmas validações e considere restringir "
                            "`on.push.branches` às branches principais.",
                        )
                    ),
                )
            )
            break

        return findings
