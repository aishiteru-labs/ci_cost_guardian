"""Regra CCG006 — Matrix Waste Intelligence (matrizes sem filtro de paths em PRs)."""

from __future__ import annotations

from ci_cost_guardian.i18n import tr
from ci_cost_guardian.models import Finding, RepositoryContext, WorkflowContext

MIN_MATRIX_COMBINATIONS = 4


class MatrixWasteRule:
    """CCG006: Detecta matrizes estáticas >= 4 combinações em PRs sem filtro de paths."""

    rule_id = "CCG006"
    description = "Detecta matrizes com >= 4 combinações em pull_request sem filtro de paths."

    def evaluate(
        self,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> list[Finding]:
        del repo_ctx
        findings: list[Finding] = []
        triggers = workflow_ctx.triggers

        runs_on_pr = triggers.has_pull_request or triggers.has_pull_request_target
        if not runs_on_pr:
            return findings

        if triggers.pr_paths or triggers.pr_paths_ignore or workflow_ctx.has_path_filter_step:
            return findings

        wf = workflow_ctx.workflow
        for job_id, job_ctx in workflow_ctx.jobs.items():
            matrix = job_ctx.matrix
            if not matrix.is_matrix or matrix.is_dynamic:
                continue
            if (
                matrix.effective_combinations is None
                or matrix.effective_combinations < MIN_MATRIX_COMBINATIONS
            ):
                continue

            yaml_path = f"jobs.{job_id}.strategy.matrix"
            matrix_span = wf.node_spans.get(yaml_path)
            line_num = matrix_span[0] if matrix_span else job_ctx.job.line_number

            findings.append(
                Finding(
                    rule_id=self.rule_id,
                    category="contextual_heuristic",
                    severity="medium",
                    confidence="medium",
                    file_path=wf.file_path,
                    location=yaml_path,
                    line_number=line_num,
                    evidence=(
                        tr(
                            f"Job '{job_id}' defines {matrix.effective_combinations} static combinations on pull requests without a path filter.",
                            f"Job '{job_id}' define matriz estática com "
                            f"{matrix.effective_combinations} combinações em pull_request sem filtro de paths.",
                        )
                    ),
                    title=(
                        tr(
                            f"Pull request matrix has {matrix.effective_combinations} combinations and no path filter",
                            f"Matriz de {matrix.effective_combinations} combinações em PR sem filtro de paths",
                        )
                    ),
                    explanation=(
                        tr(
                            "Documentation-only changes can trigger the entire compatibility matrix.",
                            "Matrizes grandes garantem cobertura de compatibilidade, mas sem filtro de "
                            "caminhos (`paths-ignore` ou filtro por step) toda a matriz executa mesmo em "
                            "PRs que alteram apenas documentação ou metadados.",
                        )
                    ),
                    suggestion=(
                        tr(
                            "Consider `paths-ignore` under `on.pull_request` for unrelated files or a path check before expensive jobs. Preserve the matrix axes.",
                            "Adicione `paths-ignore` (ex.: `docs/**`, `*.md`) em `on.pull_request` ou "
                            "use `dorny/paths-filter` para pular jobs de código quando não houver "
                            "alterações relevantes — preservando os eixos da matriz.",
                        )
                    ),
                )
            )

        return findings
