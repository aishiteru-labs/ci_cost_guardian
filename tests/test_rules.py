"""Testes unitários das 4 regras da v0.1 e seus guardas contra falsos positivos."""

from ci_cost_guardian.parser import parse_workflow_text
from ci_cost_guardian.rules.artifact import ArtifactRetentionRule
from ci_cost_guardian.rules.concurrency import ConcurrencyRule
from ci_cost_guardian.rules.runner import OversizedRunnerRule
from ci_cost_guardian.rules.timeout import TimeoutRule


def test_ccg001_ausencia_e_conflito_de_concurrency() -> None:
    wf_missing = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
""",
        "missing.yml",
    )
    findings = ConcurrencyRule().evaluate(wf_missing)
    assert len(findings) == 1
    assert findings[0].rule_id == "CCG001"
    assert findings[0].category == "contextual_heuristic"
    assert findings[0].severity == "medium"
    assert findings[0].confidence == "medium"
    assert findings[0].line_number == 2

    # Conflito real: group estático + cancel-in-progress: true
    wf_conflict = parse_workflow_text(
        """
on: pull_request
concurrency:
  group: static-ci
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "conflict.yml",
    )
    findings_conflict = ConcurrencyRule().evaluate(wf_conflict)
    assert len(findings_conflict) == 1
    assert findings_conflict[0].category == "config_verifiable"
    assert findings_conflict[0].severity == "high"
    assert findings_conflict[0].confidence == "high"

    # cancel-in-progress: false é config verificável, mas severidade low
    wf_no_cancel = parse_workflow_text(
        """
on: pull_request
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: false
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "nocancel.yml",
    )
    findings_nocancel = ConcurrencyRule().evaluate(wf_no_cancel)
    assert len(findings_nocancel) == 1
    assert findings_nocancel[0].category == "config_verifiable"
    assert findings_nocancel[0].severity == "low"
    assert findings_nocancel[0].confidence == "high"


def test_ccg001_trata_expressao_dinamica_como_inconclusiva() -> None:
    wf_expr = parse_workflow_text(
        """
on: [push, pull_request]
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "expr.yml",
    )
    findings = ConcurrencyRule().evaluate(wf_expr)
    assert len(findings) == 1
    assert findings[0].category == "informational"
    assert findings[0].severity == "info"
    assert findings[0].confidence == "low"


def test_ccg001_suggestion_usa_expressao_github_com_chaves_corretas() -> None:
    wf = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
""",
        "suggestion.yml",
    )

    finding = ConcurrencyRule().evaluate(wf)[0]

    assert "${{{{" not in finding.suggestion
    assert (
        "${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}"
        in finding.suggestion
    )


def test_ccg001_nao_gera_falso_positivo_em_push_main_ou_job_concurrency() -> None:
    wf_main = parse_workflow_text(
        """
on:
  push:
    branches: [main]
jobs:
  deploy:
    runs-on: ubuntu-latest
""",
        "deploy.yml",
    )
    assert ConcurrencyRule().evaluate(wf_main) == []

    wf_job_level = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    concurrency:
      group: ${{ github.workflow }}-${{ github.event.pull_request.number }}
      cancel-in-progress: true
""",
        "job_conc.yml",
    )
    assert ConcurrencyRule().evaluate(wf_job_level) == []


def test_ccg002_runner_superdimensionado_tags_mistos_e_falsos_positivos() -> None:
    wf_lint_mac = parse_workflow_text(
        """
on: pull_request
jobs:
  lint:
    runs-on: macos-latest
    steps:
      - run: npm run lint
""",
        "lint.yml",
    )
    findings = OversizedRunnerRule().evaluate(wf_lint_mac)
    assert len(findings) == 1
    assert findings[0].rule_id == "CCG002"
    assert findings[0].category == "contextual_heuristic"
    assert findings[0].severity == "medium"
    assert findings[0].confidence == "medium"

    # Workflow focado em push.tags: preserva incerteza (low/low)
    wf_tags = parse_workflow_text(
        """
on:
  push:
    tags:
      - "v*"
jobs:
  dist:
    runs-on: macos-latest
    steps:
      - run: goreleaser release
""",
        "release_tags.yml",
    )
    tag_findings = OversizedRunnerRule().evaluate(wf_tags)
    assert len(tag_findings) == 1
    assert tag_findings[0].severity == "low"
    assert tag_findings[0].confidence == "low"

    # Gatilho misto (push.tags + pull_request): mantém medium/medium porque roda em todo PR
    wf_mixed = parse_workflow_text(
        """
on:
  pull_request:
  push:
    tags:
      - "v*"
jobs:
  lint:
    runs-on: macos-latest
    steps:
      - run: npm run lint
""",
        "mixed.yml",
    )
    mixed_findings = OversizedRunnerRule().evaluate(wf_mixed)
    assert len(mixed_findings) == 1
    assert mixed_findings[0].severity == "medium"
    assert mixed_findings[0].confidence == "medium"

    # Falso positivo 1: build nativo Apple (xcodebuild)
    wf_ios = parse_workflow_text(
        """
on: pull_request
jobs:
  ios-build:
    runs-on: macos-15
    steps:
      - run: xcodebuild test
""",
        "ios.yml",
    )
    assert OversizedRunnerRule().evaluate(wf_ios) == []

    # Falso positivo 2: workflow apenas de release
    wf_release = parse_workflow_text(
        """
on: [release, workflow_dispatch]
jobs:
  package:
    runs-on: windows-latest
    steps:
      - run: echo packaging
""",
        "release.yml",
    )
    assert OversizedRunnerRule().evaluate(wf_release) == []

    # Falso positivo 3: expressão dinâmica de matriz
    wf_matrix = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ${{ matrix.os }}
    steps:
      - run: pytest
""",
        "matrix.yml",
    )
    assert OversizedRunnerRule().evaluate(wf_matrix) == []


def test_ccg003_timeout_skip_reusable_e_ubuntu_slim() -> None:
    wf = parse_workflow_text(
        """
on: pull_request
jobs:
  no-timeout:
    runs-on: ubuntu-latest
  with-timeout:
    runs-on: ubuntu-latest
    timeout-minutes: 10
  slim-runner:
    runs-on: ubuntu-slim
  slim-dict:
    runs-on:
      labels: [ubuntu-slim]
  reusable-caller:
    uses: ./.github/workflows/other.yml
""",
        "timeouts.yml",
    )
    findings = TimeoutRule().evaluate(wf)
    assert len(findings) == 1
    assert findings[0].rule_id == "CCG003"
    assert findings[0].category == "preventive"
    assert findings[0].location == "jobs.no-timeout"


def test_ccg004_artifact_retention_identificador_exato() -> None:
    wf = parse_workflow_text(
        """
on: pull_request
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Upload without retention
        uses: actions/upload-artifact@v4
        with:
          name: report
      - name: Upload with retention
        uses: actions/upload-artifact@v4
        with:
          name: logs
          retention-days: 5
      - name: Custom wrapper action
        uses: my-org/actions/upload-artifact-wrapper@v1
        with:
          name: logs
""",
        "artifact.yml",
    )
    findings = ArtifactRetentionRule().evaluate(wf)
    assert len(findings) == 1
    assert findings[0].rule_id == "CCG004"
    assert findings[0].severity == "info"
    assert findings[0].confidence == "low"
    assert "Upload without retention" in findings[0].location
