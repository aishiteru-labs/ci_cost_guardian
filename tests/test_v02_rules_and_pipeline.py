"""Testes das regras contextuais v0.2 (CCG005-CCG007), RiskAnalyzer, EvidenceEngine e regressão."""

from __future__ import annotations

import json
from pathlib import Path

from ci_cost_guardian.analyzers.risk import RiskAnalyzer
from ci_cost_guardian.cli import main
from ci_cost_guardian.context import build_repository_context, build_workflow_context
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.evidence import EvidenceEngine
from ci_cost_guardian.models import AnalysisError
from ci_cost_guardian.parser import parse_workflow_text
from ci_cost_guardian.rules.cache import CacheIntelligenceRule
from ci_cost_guardian.rules.concurrency import ConcurrencyRule
from ci_cost_guardian.rules.matrix import MatrixWasteRule
from ci_cost_guardian.rules.overlap import WorkflowOverlapRule


def test_ccg005_overlap_positivo_e_guardrails() -> None:
    wf_overlap = parse_workflow_text(
        """
on:
  push:
  pull_request:
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "overlap.yml",
    )
    ctx_overlap = build_workflow_context(wf_overlap)
    repo_overlap = build_repository_context(".", [wf_overlap])
    assert len(WorkflowOverlapRule().evaluate(ctx_overlap, repo_overlap)) == 1

    # Guardrail 1: push restrito a branches de integração/release (main, stable, 4.x)
    wf_protected = parse_workflow_text(
        """
on:
  push:
    branches: [main, stable, "4.x"]
  pull_request:
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "protected.yml",
    )
    ctx_prot = build_workflow_context(wf_protected)
    assert WorkflowOverlapRule().evaluate(ctx_prot, build_repository_context(".", [wf_protected])) == []

    # Guardrail 2: push em tags + pull_request
    wf_tags = parse_workflow_text(
        """
on:
  push:
    tags: ["v*"]
  pull_request:
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "tags.yml",
    )
    ctx_tags = build_workflow_context(wf_tags)
    assert WorkflowOverlapRule().evaluate(ctx_tags, build_repository_context(".", [wf_tags])) == []

    # Guardrail 3: diferenciação por github.event_name em todos os jobs
    wf_event_if = parse_workflow_text(
        """
on: [push, pull_request]
jobs:
  test:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
""",
        "event_if.yml",
    )
    ctx_if = build_workflow_context(wf_event_if)
    assert WorkflowOverlapRule().evaluate(ctx_if, build_repository_context(".", [wf_event_if])) == []

    # Guardrail 4: repositório parcial não deve inferir sobreposição cross-workflow
    wf_push = parse_workflow_text("on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n", "a.yml")
    wf_pr = parse_workflow_text(
        "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n", "b.yml"
    )
    partial_repo = build_repository_context(
        ".", [wf_push, wf_pr], errors=[AnalysisError(file_path="bad.yml", message="err")]
    )
    assert WorkflowOverlapRule().evaluate(partial_repo.workflows[0], partial_repo) == []


def test_ccg006_matrix_positivo_fail_fast_e_guardrails() -> None:
    # 4 combinações com fail-fast: true -> deve disparar (fail-fast não reduz cardinalidade)
    wf_hit = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: true
      matrix:
        os: [ubuntu-latest, macos-latest]
        py: ["3.11", "3.12"]
""",
        "matrix_hit.yml",
    )
    findings = MatrixWasteRule().evaluate(
        build_workflow_context(wf_hit), build_repository_context(".", [wf_hit])
    )
    assert len(findings) == 1
    assert "4 combinações" in findings[0].evidence

    # Guardrail 1: matriz < 4 combinações
    wf_small = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        py: ["3.11", "3.12"]
""",
        "small.yml",
    )
    assert MatrixWasteRule().evaluate(
        build_workflow_context(wf_small), build_repository_context(".", [wf_small])
    ) == []

    # Guardrail 2: paths-ignore presente
    wf_paths = parse_workflow_text(
        """
on:
  pull_request:
    paths-ignore: ["docs/**"]
jobs:
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, macos-latest]
        py: ["3.11", "3.12"]
""",
        "paths.yml",
    )
    assert MatrixWasteRule().evaluate(
        build_workflow_context(wf_paths), build_repository_context(".", [wf_paths])
    ) == []

    # Guardrail 3: matriz dinâmica ignorada
    wf_dyn = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix: ${{ fromJson(needs.prep.outputs.matrix) }}
""",
        "dyn.yml",
    )
    assert MatrixWasteRule().evaluate(
        build_workflow_context(wf_dyn), build_repository_context(".", [wf_dyn])
    ) == []


def test_ccg007_cache_positivo_e_guardrails() -> None:
    wf_hit = parse_workflow_text(
        """
on: pull_request
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - run: pip install ruff
  test:
    runs-on: ubuntu-latest
    steps:
      - run: pip install pytest
""",
        "uncached.yml",
    )
    findings = CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_hit), build_repository_context(".", [wf_hit])
    )
    assert len(findings) == 1
    assert "juntar" not in findings[0].suggestion.lower()
    assert "fundir" not in findings[0].suggestion.lower()

    # Guardrail: ambos os jobs com cache não devem disparar
    wf_cached = parse_workflow_text(
        """
on: pull_request
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip
      - run: pip install ruff
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: pip
      - run: pip install pytest
""",
        "cached.yml",
    )
    assert CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_cached), build_repository_context(".", [wf_cached])
    ) == []


def test_risk_analyzer_e_evidence_engine_em_deploy() -> None:
    wf = parse_workflow_text(
        """
on:
  pull_request:
  push:
    branches: [main]
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: production
    steps:
      - run: echo deploy
""",
        "deploy.yml",
    )
    wf_ctx = build_workflow_context(wf)
    repo_ctx = build_repository_context(".", [wf])
    raw_findings = ConcurrencyRule().evaluate(wf)
    assert len(raw_findings) == 1

    assessed = RiskAnalyzer().assess(raw_findings[0], wf_ctx, repo_ctx)
    assert assessed.change_risk == "high"
    assert "deploy" in assessed.risk_notes.lower()

    enriched = EvidenceEngine().enrich(assessed, wf_ctx, repo_ctx)
    assert enriched.evidence_bundle is not None
    assert enriched.evidence_bundle.summary == enriched.evidence
    assert enriched.evidence_bundle.locations[0].line_start == 3
    assert "pull_request" in enriched.evidence_bundle.locations[0].snippet
    assert len(enriched.evidence_bundle.assumptions) >= 1


def test_integracao_corpus_real_e_cli_readonly(tmp_path: Path, capsys) -> None:
    express_dir = Path(__file__).resolve().parent.parent / "benchmarks" / "workflows" / "expressjs__express"
    if express_dir.is_dir():
        report = analyze_path(express_dir)
        assert report.workflows_scanned == 5
        assert report.errors == []
        rule_ids = {f.rule_id for f in report.findings}
        assert "CCG006" in rule_ids
        assert "CCG007" in rule_ids

    # Verifica CLI completa em texto e JSON e preserva arquivo intacto
    wf_file = tmp_path / "pipeline.yml"
    original = (
        "on: pull_request\n"
        "jobs:\n"
        "  a:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: npm ci\n"
        "  b:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: npm ci\n"
    )
    wf_file.write_text(original, encoding="utf-8")

    assert main([str(wf_file), "--format", "json", "--fail-on", "none"]) == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["summary"]["total_findings"] >= 3
    assert any(f["rule_id"] == "CCG007" for f in out_json["findings"])
    assert wf_file.read_text(encoding="utf-8") == original
