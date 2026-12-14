"""Testes de regressão para os defeitos identificados na auditoria da v0.2."""

from __future__ import annotations

from pathlib import Path

from ci_cost_guardian.analyzers.risk import RiskAnalyzer
from ci_cost_guardian.analyzers.waste import WasteAnalyzer
from ci_cost_guardian.context import build_repository_context, build_workflow_context
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.evidence import EvidenceEngine
from ci_cost_guardian.parser import parse_workflow_text
from ci_cost_guardian.rules import get_default_contextual_rules, get_default_rules
from ci_cost_guardian.rules.cache import CacheIntelligenceRule
from ci_cost_guardian.rules.overlap import WorkflowOverlapRule


def _run_pipeline_on_workflow(wf):
    repo_ctx = build_repository_context(".", [wf])
    wf_ctx = repo_ctx.workflows[0]
    waste = WasteAnalyzer(get_default_rules(), get_default_contextual_rules())
    risk = RiskAnalyzer()
    ev = EvidenceEngine()
    return [
        ev.enrich(risk.assess(f, wf_ctx, repo_ctx), wf_ctx, repo_ctx)
        for f in waste.analyze_workflow(wf_ctx, repo_ctx)
    ]


def test_evidence_engine_extrai_nos_reais_para_cada_regra() -> None:
    wf = parse_workflow_text(
        """
name: Audit Evidence
on:
  push:
  pull_request:
jobs:
  build:
    runs-on: macos-latest
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, windows-latest]
        node: [18, 20]
    steps:
      - uses: actions/checkout@v4
      - run: npm run lint
      - name: Upload dist
        uses: actions/upload-artifact@v4
        with:
          name: dist
""",
        "evidence.yml",
    )
    findings = _run_pipeline_on_workflow(wf)
    by_rule = {f.rule_id: f for f in findings}

    # CCG006 deve mostrar o bloco `matrix:` com os eixos reais, não apenas `fail-fast: false`
    ccg006_snip = by_rule["CCG006"].evidence_bundle.locations[0].snippet  # type: ignore[union-attr]
    assert "matrix:" in ccg006_snip
    assert "os:" in ccg006_snip
    assert "node:" in ccg006_snip

    # CCG005 deve apontar para on.push e on.pull_request
    ccg005_paths = [loc.yaml_path for loc in by_rule["CCG005"].evidence_bundle.locations]  # type: ignore[union-attr]
    assert ccg005_paths == ["on.push", "on.pull_request"]

    # CCG004 deve apontar exatamente para o step com actions/upload-artifact
    ccg004_snip = by_rule["CCG004"].evidence_bundle.locations[0].snippet  # type: ignore[union-attr]
    assert "actions/upload-artifact@v4" in ccg004_snip


def test_evidence_express_ccg006_mostra_eixos_da_matriz() -> None:
    express_ci = (
        Path(__file__).resolve().parent.parent
        / "benchmarks"
        / "workflows"
        / "expressjs__express"
        / ".github"
        / "workflows"
        / "ci.yml"
    )
    if not express_ci.is_file():
        return
    report = analyze_path(express_ci)
    ccg006 = [f for f in report.findings if f.rule_id == "CCG006"]
    assert len(ccg006) == 1
    loc = ccg006[0].evidence_bundle.locations[0]  # type: ignore[union-attr]
    assert loc.yaml_path == "jobs.test.strategy.matrix"
    assert "matrix:" in loc.snippet
    assert "os:" in loc.snippet
    assert "node-version:" in loc.snippet


def test_ccg007_escopo_individual_por_job_e_multiplos_ecossistemas() -> None:
    # 1. Nenhum job com cache
    wf_none = parse_workflow_text(
        """
on: pull_request
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
  b:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
""",
        "none.yml",
    )
    f_none = CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_none), build_repository_context(".", [wf_none])
    )
    assert len(f_none) == 1
    assert f_none[0].location == "jobs (a, b)"

    # 2. Todos os jobs com cache
    wf_all = parse_workflow_text(
        """
on: pull_request
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-node@v4
        with: { cache: npm }
      - run: npm ci
  b:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/cache@v4
      - run: npm ci
""",
        "all.yml",
    )
    assert CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_all), build_repository_context(".", [wf_all])
    ) == []

    # 3. Apenas um job com cache (outro sem cache DEVE ser reportado)
    wf_one = parse_workflow_text(
        """
on: pull_request
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-node@v4
        with: { cache: npm }
      - run: npm ci
  b:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
""",
        "one.yml",
    )
    f_one = CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_one), build_repository_context(".", [wf_one])
    )
    assert len(f_one) == 1
    assert f_one[0].location == "jobs (b)"

    # 4. Dois jobs sem cache e um com cache
    wf_two_of_three = parse_workflow_text(
        """
on: pull_request
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-node@v4
        with: { cache: npm }
      - run: npm ci
  b:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
  c:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
""",
        "two_of_three.yml",
    )
    f_two = CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_two_of_three),
        build_repository_context(".", [wf_two_of_three]),
    )
    assert len(f_two) == 1
    assert f_two[0].location == "jobs (b, c)"

    # 5. Diferentes ecossistemas no mesmo workflow
    wf_multi_eco = parse_workflow_text(
        """
on: pull_request
jobs:
  web_lint:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
  web_test:
    runs-on: ubuntu-latest
    steps:
      - run: npm ci
  api_lint:
    runs-on: ubuntu-latest
    steps:
      - run: pip install ruff
  api_test:
    runs-on: ubuntu-latest
    steps:
      - run: pip install pytest
""",
        "multi_eco.yml",
    )
    f_multi = CacheIntelligenceRule().evaluate(
        build_workflow_context(wf_multi_eco),
        build_repository_context(".", [wf_multi_eco]),
    )
    assert len(f_multi) == 2


def test_matrix_semantica_include_exclude_e_multiplos_eixos() -> None:
    def _count(matrix_yaml: str) -> int | None:
        wf = parse_workflow_text(
            f"on: pull_request\njobs:\n  t:\n    runs-on: ubuntu-latest\n    strategy:\n      matrix:\n{matrix_yaml}",
            "m.yml",
        )
        return build_workflow_context(wf).jobs["t"].matrix.effective_combinations

    # 1. Include que enriquece uma combinação (2 -> 2)
    assert _count("        os: [ubuntu-latest, windows-latest]\n        include:\n          - os: ubuntu-latest\n            coverage: true\n") == 2

    # 2. Include que enriquece múltiplas combinações (ex.: color: green sem chave base em comum -> 2)
    assert _count("        os: [ubuntu-latest, windows-latest]\n        include:\n          - color: green\n") == 2

    # 3. Include que cria uma combinação adicional (2 -> 3)
    assert _count("        os: [ubuntu-latest, windows-latest]\n        include:\n          - os: macos-latest\n") == 3

    # 4. Include com conflito no mesmo combo (sobrescreve sem duplicar -> 2)
    assert _count("        os: [ubuntu-latest, windows-latest]\n        include:\n          - os: ubuntu-latest\n            flag: true\n          - os: ubuntu-latest\n            flag: false\n") == 2

    # 5. Includes duplicados (não duplica contagem -> 3)
    assert _count("        os: [ubuntu-latest, windows-latest]\n        include:\n          - os: macos-latest\n          - os: macos-latest\n") == 3

    # 6. Exclude parcial (2x2=4 menos 2 de macos -> 2)
    assert _count("        os: [ubuntu-latest, macos-latest]\n        node: [18, 20]\n        exclude:\n          - os: macos-latest\n") == 2

    # 7. Múltiplos eixos (2x2x2 = 8)
    assert _count("        os: [ubuntu-latest, macos-latest]\n        node: [18, 20]\n        db: [sqlite, postgres]\n") == 8


def test_ccg005_equivalencia_inter_workflow_e_guardrail_event_name_parcial() -> None:
    # Mesmo ID `test`, mas operações diferentes (cargo vs npm) -> NÃO deve disparar
    wf_rust = parse_workflow_text(
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: cargo test\n",
        "rust.yml",
    )
    wf_node = parse_workflow_text(
        "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: npm ci\n",
        "node.yml",
    )
    repo_diff = build_repository_context(".", [wf_rust, wf_node])
    assert WorkflowOverlapRule().evaluate(repo_diff.workflows[0], repo_diff) == []

    # Mesmo ID `test` E mesma operação (`npm ci`) -> DEVE disparar
    wf_node_push = parse_workflow_text(
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: npm ci\n",
        "node_push.yml",
    )
    repo_same = build_repository_context(".", [wf_node_push, wf_node])
    assert len(WorkflowOverlapRule().evaluate(repo_same.workflows[0], repo_same)) == 1

    # Intra-workflow: 1 job com github.event_name e outro sem -> ainda dispara para o job sem filtro
    wf_partial_guard = parse_workflow_text(
        """
on: [push, pull_request]
jobs:
  only_push:
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
  both:
    runs-on: ubuntu-latest
""",
        "partial_guard.yml",
    )
    f_partial = WorkflowOverlapRule().evaluate(
        build_workflow_context(wf_partial_guard),
        build_repository_context(".", [wf_partial_guard]),
    )
    assert len(f_partial) == 1
    assert "both" in f_partial[0].evidence
