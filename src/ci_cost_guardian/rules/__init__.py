"""Registro das regras padrão do CI Cost Guardian (v0.1 e v0.2)."""

from __future__ import annotations

from ci_cost_guardian.rules.artifact import ArtifactRetentionRule
from ci_cost_guardian.rules.base import ContextualRule, Rule
from ci_cost_guardian.rules.cache import CacheIntelligenceRule
from ci_cost_guardian.rules.concurrency import ConcurrencyRule
from ci_cost_guardian.rules.installs import InstallRule
from ci_cost_guardian.rules.matrix import MatrixWasteRule
from ci_cost_guardian.rules.overlap import WorkflowOverlapRule
from ci_cost_guardian.rules.pinning import ActionPinRule
from ci_cost_guardian.rules.runner import OversizedRunnerRule
from ci_cost_guardian.rules.timeout import TimeoutRule


def get_default_rules(repository: str | None = None) -> list[Rule]:
    """Return built-in Actions rules."""
    return [
        ConcurrencyRule(),
        OversizedRunnerRule(),
        TimeoutRule(),
        ArtifactRetentionRule(),
        ActionPinRule(repository),
        InstallRule(),
    ]


def get_default_contextual_rules() -> list[ContextualRule]:
    """Retorna as três regras contextuais introduzidas na v0.2."""
    return [
        WorkflowOverlapRule(),
        MatrixWasteRule(),
        CacheIntelligenceRule(),
    ]
