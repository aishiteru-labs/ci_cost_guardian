"""Waste Analyzer: executa regras locais (v0.1) e contextuais (v0.2)."""

from __future__ import annotations

from collections.abc import Sequence

from ci_cost_guardian.models import Finding, RepositoryContext, WorkflowContext
from ci_cost_guardian.rules.base import ContextualRule, Rule


class WasteAnalyzer:
    """Orquestra a avaliação de regras v0.1 e v0.2 sobre contextos imutáveis."""

    def __init__(
        self,
        local_rules: Sequence[Rule] = (),
        contextual_rules: Sequence[ContextualRule] = (),
    ) -> None:
        self.local_rules = tuple(local_rules)
        self.contextual_rules = tuple(contextual_rules)

    def analyze_workflow(
        self,
        workflow_ctx: WorkflowContext,
        repo_ctx: RepositoryContext,
    ) -> list[Finding]:
        findings: list[Finding] = []
        for rule in self.local_rules:
            findings.extend(rule.evaluate(workflow_ctx.workflow))
        for ctx_rule in self.contextual_rules:
            findings.extend(ctx_rule.evaluate(workflow_ctx, repo_ctx))
        return findings
