"""Regra CCG001: Concurrency em workflows de Pull Request (calibrada por contexto)."""

from __future__ import annotations

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import ConcurrencyConfig, Finding, Workflow

PR_EVENTS = {"pull_request", "pull_request_target"}
PR_SCOPED_TOKENS = (
    "github.ref",
    "github.head_ref",
    "github.event.pull_request.number",
    "github.event.number",
    "github.run_id",
)


class ConcurrencyRule:
    """Avalia `concurrency` em PRs separando heurística contextual, config verificável e conflito."""

    rule_id = "CCG001"
    description = "Avalia presença, cancel-in-progress e escopo de group em workflows de PR."

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        pr_triggers = [ev for ev in workflow.triggers if ev in PR_EVENTS]
        if not pr_triggers:
            return []

        trigger_line = workflow.triggers[pr_triggers[0]].line_number

        if workflow.concurrency is not None:
            return self._check_concurrency(
                workflow=workflow,
                conc=workflow.concurrency,
                location=workflow.name or "workflow",
                fallback_line=trigger_line,
            )

        # Evita falso positivo quando todos os jobs executáveis definem concurrency própria.
        runnable_jobs = [j for j in workflow.jobs.values() if not j.is_reusable_call]
        if runnable_jobs and all(j.concurrency is not None for j in runnable_jobs):
            findings: list[Finding] = []
            for job in runnable_jobs:
                assert job.concurrency is not None
                findings.extend(
                    self._check_concurrency(
                        workflow=workflow,
                        conc=job.concurrency,
                        location=f"jobs.{job.id}",
                        fallback_line=job.line_number,
                    )
                )
            return findings

        # A release on "closed" or a label event is not superseded by a new commit.
        if all(
            workflow.triggers[event].types and "synchronize" not in workflow.triggers[event].types
            for event in pr_triggers
        ):
            return []

        return [
            Finding(
                rule_id=self.rule_id,
                category="contextual_heuristic",
                severity="medium",
                confidence="medium",
                file_path=workflow.file_path,
                location=workflow.name or "workflow",
                line_number=trigger_line,
                evidence=tr(
                    f"on: {', '.join(pr_triggers)} without a `concurrency` block",
                    f"on: {', '.join(pr_triggers)} sem bloco `concurrency`",
                ),
                title=tr(
                    "Pull request workflow has no concurrency group",
                    "Workflow de Pull Request sem `concurrency` configurada",
                ),
                explanation=(
                    tr(
                        "Successive pushes can leave old runs active. Some teams intentionally test every commit.",
                        "A ausência de `concurrency` é verificável no YAML, mas não é necessariamente "
                        "um erro: algumas equipes preferem executar todos os commits até o fim. "
                        "Caso haja muitos pushes seguidos, execuções antigas continuarão rodando.",
                    )
                ),
                suggestion=(
                    tr(
                        "To cancel earlier runs of the same pull request, consider this configuration.\nconcurrency:\n  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}\n  cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
                        "Se desejar cancelar execuções anteriores do mesmo PR ao receber novos commits:\n"
                        "concurrency:\n"
                        "  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}\n"
                        "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
                    )
                ),
            )
        ]

    def _check_concurrency(
        self,
        workflow: Workflow,
        conc: ConcurrencyConfig,
        location: str,
        fallback_line: int | None,
    ) -> list[Finding]:
        findings: list[Finding] = []
        line = conc.line_number or fallback_line

        if conc.cancel_in_progress is not True:
            is_expr = isinstance(conc.cancel_in_progress, str) and "${{" in conc.cancel_in_progress
            if is_expr:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="informational",
                        severity="info",
                        confidence="low",
                        file_path=workflow.file_path,
                        location=location,
                        line_number=line,
                        evidence=f"concurrency.cancel-in-progress = {conc.cancel_in_progress!r}",
                        title=tr(
                            "Dynamic cancellation condition (inconclusive)",
                            "Expressão dinâmica em `cancel-in-progress` (inconclusivo)",
                        ),
                        explanation=(
                            tr(
                                "Static analysis cannot evaluate this expression. Canceling only pull request runs may be intentional.",
                                "O analisador não avalia expressões em tempo de execução. "
                                "Expressões que cancelam apenas em `pull_request` costumam ser boas práticas.",
                            )
                        ),
                        suggestion=(
                            tr(
                                "Check which events enable cancellation.",
                                "Confirme se a expressão habilita cancelamento apenas em eventos de PR.",
                            )
                        ),
                    )
                )
            else:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="config_verifiable",
                        severity="low",
                        confidence="high",
                        file_path=workflow.file_path,
                        location=location,
                        line_number=line,
                        evidence=f"concurrency.cancel-in-progress = {conc.cancel_in_progress!r}",
                        title=tr(
                            "Concurrency group without `cancel-in-progress: true`",
                            "`concurrency` configurada sem `cancel-in-progress: true`",
                        ),
                        explanation=(
                            tr(
                                "When cancellation is false or absent, new runs can wait for active work to finish. This may be intentional.",
                                "Configuração verificável: o bloco `concurrency` apenas enfileira "
                                "execuções quando `cancel-in-progress` está ausente ou `false`. Isso pode "
                                "ser intencional para não interromper jobs em andamento.",
                            )
                        ),
                        suggestion=(
                            tr(
                                "To stop obsolete pull request runs, consider `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`.",
                                "Se a intenção for descartar execuções obsoletas de PR, defina "
                                "`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`.",
                            )
                        ),
                    )
                )

        if conc.group is not None and isinstance(conc.group, str):
            has_expr = "${{" in conc.group
            has_scope = any(tok in conc.group for tok in PR_SCOPED_TOKENS)
            if not has_expr:
                cancels_others = conc.cancel_in_progress is True
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="config_verifiable" if cancels_others else "contextual_heuristic",
                        severity="high" if cancels_others else "medium",
                        confidence="high" if cancels_others else "medium",
                        file_path=workflow.file_path,
                        location=location,
                        line_number=line,
                        evidence=f"concurrency.group = {conc.group!r}",
                        title=(
                            tr(
                                "Static concurrency group can cancel unrelated pull requests",
                                "`concurrency.group` estático com cancelamento ativo (conflito entre PRs)",
                            )
                            if cancels_others
                            else tr(
                                "Static concurrency group shared across pull requests",
                                "`concurrency.group` estático sem escopo de PR/branch",
                            )
                        ),
                        explanation=(
                            tr(
                                "Different pull requests share this group. ",
                                "Um `group` sem expressão dinâmica coloca PRs diferentes no mesmo grupo. ",
                            )
                            + (
                                tr(
                                    "A new run can cancel a different pull request's run.",
                                    "Com `cancel-in-progress: true`, um PR novo cancela execuções de outro PR.",
                                )
                                if cancels_others
                                else tr(
                                    "Unrelated runs can queue behind one another.",
                                    "Isso serializa execuções de PRs distintos na mesma fila.",
                                )
                            )
                        ),
                        suggestion=(
                            tr(
                                "Scope the group by workflow and pull request or branch using `${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}`.",
                                "Isole por workflow e PR/branch: "
                                "`${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}`.",
                            )
                        ),
                    )
                )
            elif not has_scope:
                findings.append(
                    Finding(
                        rule_id=self.rule_id,
                        category="contextual_heuristic",
                        severity="low",
                        confidence="low",
                        file_path=workflow.file_path,
                        location=location,
                        line_number=line,
                        evidence=f"concurrency.group = {conc.group!r}",
                        title=tr(
                            "Potentially broad concurrency group",
                            "Expressão de `concurrency.group` potencialmente ampla",
                        ),
                        explanation=(
                            tr(
                                "The expression lacks common branch and pull request identifiers such as `github.ref`, `github.head_ref` or `pull_request.number`.",
                                "A expressão usa `${{ ... }}`, mas não referencia tokens comuns de "
                                "PR/branch (`github.ref`, `github.head_ref`, `pull_request.number`).",
                            )
                        ),
                        suggestion=tr(
                            "Check whether the group separates unrelated pull requests.",
                            "Confirme se o `group` isola corretamente execuções de PRs distintos.",
                        ),
                    )
                )

        return findings
