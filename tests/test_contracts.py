"""Testes de contrato para compatibilidade v0.1, imutabilidade real e serialização v0.2."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from ci_cost_guardian.models import (
    AnalysisReport,
    EvidenceBundle,
    EvidenceLocation,
    Finding,
    JobContext,
    MatrixProfile,
    RepositoryContext,
    TriggerProfile,
    Workflow,
    WorkflowContext,
)
from ci_cost_guardian.parser import parse_workflow_text
from ci_cost_guardian.reporter import format_json_report
from ci_cost_guardian.rules.base import ContextualRule, Rule


def test_finding_v01_defaults_e_compatibilidade_json() -> None:
    finding = Finding(
        rule_id="CCG001",
        category="contextual_heuristic",
        severity="medium",
        confidence="medium",
        file_path="ci.yml",
        location="on.pull_request",
        line_number=2,
        evidence="on: pull_request without concurrency",
        title="Missing concurrency",
        explanation="Concurrent commits may run in parallel.",
        suggestion="Add concurrency group.",
    )
    report = AnalysisReport(target="ci.yml", workflows_scanned=1, findings=[finding])
    data = json.loads(format_json_report(report))

    assert data["target"] == "ci.yml"
    assert data["workflows_scanned"] == 1
    assert data["summary"] == {"total_findings": 1, "by_severity": {"medium": 1}, "errors": 0}
    assert "disclaimer" in data

    item = data["findings"][0]
    for key in (
        "rule_id",
        "category",
        "severity",
        "confidence",
        "file_path",
        "location",
        "line_number",
        "evidence",
        "title",
        "explanation",
        "suggestion",
    ):
        assert key in item
    assert isinstance(item["evidence"], str)
    assert item["change_risk"] == "safe"
    assert item["evidence_bundle"] is None


def test_evidence_bundle_imutabilidade_e_serializacao_json() -> None:
    loc = EvidenceLocation(
        file_path="ci.yml",
        yaml_path="on.push",
        line_start=2,
        line_end=3,
        snippet="on:\n  push:",
    )
    raw_facts = {"overlap_events": ["push", "pull_request"]}
    bundle = EvidenceBundle(
        summary="push and pull_request overlap",
        locations=(loc,),
        derived_facts=raw_facts,
        assumptions=("Assumes feature branches open PRs.",),
    )

    with pytest.raises(FrozenInstanceError):
        bundle.summary = "mutated"  # type: ignore[misc]

    with pytest.raises(TypeError):
        bundle.derived_facts["extra"] = 1  # type: ignore[index]

    finding = Finding(
        rule_id="CCG005",
        category="contextual_heuristic",
        severity="medium",
        confidence="medium",
        file_path="ci.yml",
        location="on",
        line_number=2,
        evidence=bundle.summary,
        title="Trigger overlap",
        explanation="Both events run on feature branches.",
        suggestion="Scope push to main.",
        change_risk="moderate",
        risk_notes="Verify branch protection before scoping.",
        expected_impact="Avoids duplicate runs on PR commits.",
        validation_steps=("Check branch protection rules.",),
        evidence_bundle=bundle,
    )
    report = AnalysisReport(target="ci.yml", workflows_scanned=1, findings=[finding])
    data = json.loads(format_json_report(report))
    serialized = data["findings"][0]

    assert serialized["change_risk"] == "moderate"
    assert serialized["validation_steps"] == ["Check branch protection rules."]
    assert serialized["evidence_bundle"]["summary"] == "push and pull_request overlap"
    assert serialized["evidence_bundle"]["derived_facts"] == {
        "overlap_events": ["push", "pull_request"]
    }


def test_contextos_sao_realmente_imutaveis() -> None:
    wf = Workflow(file_path="ci.yml", raw_lines=("on: push",))
    job_ctx = JobContext(
        job=parse_workflow_text("on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n").jobs[
            "test"
        ],
        matrix=MatrixProfile(is_matrix=False, is_dynamic=False),
    )
    wf_ctx = WorkflowContext(
        workflow=wf,
        triggers=TriggerProfile(events=("push",), has_push=True),
        jobs={"test": job_ctx},
    )
    repo_ctx = RepositoryContext(
        target=".",
        workflows=(wf_ctx,),
        workflows_by_path={"ci.yml": wf_ctx},
        reusable_targets={"./.github/workflows/reusable.yml": ("ci.yml",)},
    )

    with pytest.raises(FrozenInstanceError):
        wf_ctx.has_environment = True  # type: ignore[misc]

    with pytest.raises(TypeError):
        wf_ctx.jobs["new"] = job_ctx  # type: ignore[index]

    with pytest.raises(TypeError):
        repo_ctx.workflows_by_path["other.yml"] = wf_ctx  # type: ignore[index]

    with pytest.raises(TypeError):
        repo_ctx.reusable_targets["x"] = ("y",)  # type: ignore[index]


def test_parser_extrai_needs_environment_fail_fast_e_raw_lines() -> None:
    yaml_text = (
        "on: push\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-latest\n"
        "    strategy:\n"
        "      fail-fast: false\n"
        "      matrix:\n"
        "        os: [ubuntu-latest]\n"
        "  deploy:\n"
        "    needs: build\n"
        "    runs-on: ubuntu-latest\n"
        "    environment: production\n"
    )
    wf = parse_workflow_text(yaml_text, "deploy.yml")
    assert wf.raw_lines[0] == "on: push"
    assert wf.jobs["build"].strategy_fail_fast is False
    assert wf.jobs["deploy"].needs == ["build"]
    assert wf.jobs["deploy"].environment == "production"


def test_protocolos_rule_e_contextual_rule_sem_dependencia_circular() -> None:
    class DummyRule:
        rule_id = "DUMMY1"
        description = "Local rule"

        def evaluate(self, workflow: Workflow) -> list[Finding]:
            return []

    class DummyContextualRule:
        rule_id = "DUMMY2"
        description = "Contextual rule"

        def evaluate(
            self, workflow_ctx: WorkflowContext, repo_ctx: RepositoryContext
        ) -> list[Finding]:
            return []

    local_rule: Rule = DummyRule()
    ctx_rule: ContextualRule = DummyContextualRule()
    assert local_rule.rule_id == "DUMMY1"
    assert ctx_rule.rule_id == "DUMMY2"
