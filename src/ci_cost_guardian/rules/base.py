"""Contratos base para regras locais (v0.1) e contextuais (v0.2)."""

from __future__ import annotations

from typing import Protocol

from ci_cost_guardian.models import Finding, RepositoryContext, Workflow, WorkflowContext


class Rule(Protocol):
    """Interface v0.1 para regras avaliadas sobre um workflow isolado."""

    rule_id: str
    description: str

    def evaluate(self, workflow: Workflow) -> list[Finding]:
        """Avalia um Workflow normalizado e retorna os achados encontrados."""
        ...


class ContextualRule(Protocol):
    """Interface v0.2 para regras que recebem contextos imutáveis intra e inter-workflow."""

    rule_id: str
    description: str

    def evaluate(
        self,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> list[Finding]:
        """Avalia um workflow considerando seu contexto derivado e o do repositório."""
        ...
