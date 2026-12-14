"""Testes unitários para o parser de workflows do GitHub Actions."""

from pathlib import Path

import pytest

from ci_cost_guardian.parser import (
    MAX_WORKFLOW_BYTES,
    WorkflowParseError,
    parse_workflow_file,
    parse_workflow_text,
)


def test_preserva_on_com_filtros_sem_quebrar_booleanos() -> None:
    yaml_text = """
name: CI
on:
  pull_request:
    branches: [main]
    paths:
      - "src/**"
  push:
    branches-ignore:
      - "docs/**"
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
"""
    wf = parse_workflow_text(yaml_text, "ci.yml")

    assert "on" in wf.raw
    assert True not in wf.raw
    assert set(wf.triggers.keys()) == {"pull_request", "push"}
    assert wf.triggers["pull_request"].branches == ["main"]
    assert wf.triggers["pull_request"].paths == ["src/**"]
    assert wf.triggers["push"].branches_ignore == ["docs/**"]
    assert wf.triggers["pull_request"].line_number == 4
    assert wf.concurrency is not None
    assert wf.concurrency.cancel_in_progress is True
    assert wf.concurrency.line_number == 11


def test_preserva_on_como_string_e_lista() -> None:
    wf_str = parse_workflow_text("on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n")
    assert list(wf_str.triggers.keys()) == ["push"]

    wf_list = parse_workflow_text(
        "on: [push, pull_request]\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
    )
    assert set(wf_list.triggers.keys()) == {"push", "pull_request"}


def test_suporta_anchors_aliases_e_merge_keys() -> None:
    yaml_text = """
on: pull_request
x-defaults: &defaults
  name: Default Step
  run: echo ok
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - <<: *defaults
      - <<: *defaults
        run: echo override
"""
    wf = parse_workflow_text(yaml_text, "merge.yml")
    steps = wf.jobs["test"].steps
    assert len(steps) == 2
    assert steps[0].name == "Default Step"
    assert steps[0].run == "echo ok"
    assert steps[1].name == "Default Step"
    assert steps[1].run == "echo override"
    assert wf.jobs["test"].line_number == 7


def test_rejeita_chaves_duplicadas_com_localizacao() -> None:
    yaml_dup_on = """
on: pull_request
on: push
jobs:
  test:
    runs-on: ubuntu-latest
"""
    with pytest.raises(WorkflowParseError, match=r"Chave YAML duplicada 'on'.*linhas 2 e 3"):
        parse_workflow_text(yaml_dup_on, "dup_on.yml")

    yaml_dup_job = """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    runs-on: macos-latest
"""
    with pytest.raises(WorkflowParseError, match=r"Chave YAML duplicada 'runs-on'.*linhas 5 e 6"):
        parse_workflow_text(yaml_dup_job, "dup_job.yml")


def test_preserva_campos_completos_do_job_e_expressoes() -> None:
    yaml_text = """
on: pull_request
jobs:
  build:
    name: Build Matrix
    if: github.event_name == 'pull_request'
    runs-on: ${{ matrix.os || 'ubuntu-latest' }}
    timeout-minutes: 15
    container:
      image: node:22
    services:
      postgres:
        image: postgres:16
    concurrency:
      group: build-${{ github.run_id }}
      cancel-in-progress: false
    strategy:
      matrix:
        os: [ubuntu-latest, macos-latest]
    steps:
      - name: Upload
        uses: actions/upload-artifact@v4
        with:
          name: dist
          retention-days: 7
"""
    wf = parse_workflow_text(yaml_text, "build.yml")
    job = wf.jobs["build"]

    assert job.name == "Build Matrix"
    assert job.if_condition == "github.event_name == 'pull_request'"
    assert job.runs_on == "${{ matrix.os || 'ubuntu-latest' }}"
    assert job.timeout_minutes == 15
    assert job.container == {"image": "node:22"}
    assert "postgres" in job.services
    assert job.strategy_matrix == {"os": ["ubuntu-latest", "macos-latest"]}
    assert job.concurrency is not None
    assert job.concurrency.cancel_in_progress is False
    assert job.line_number == 4
    assert not job.is_reusable_call
    assert len(job.steps) == 1
    assert job.steps[0].uses == "actions/upload-artifact@v4"
    assert job.steps[0].with_args["retention-days"] == 7
    assert job.steps[0].line_number == 21


def test_suporta_reusable_workflow_e_runs_on_dict() -> None:
    yaml_text = """
on: workflow_call
jobs:
  call-build:
    uses: ./.github/workflows/build.yml
  custom-runner:
    runs-on:
      group: larger-runners
      labels: [ubuntu-24.04-8core]
"""
    wf = parse_workflow_text(yaml_text, "caller.yml")
    assert wf.jobs["call-build"].is_reusable_call is True
    assert wf.jobs["call-build"].uses == "./.github/workflows/build.yml"
    assert wf.jobs["custom-runner"].runs_on == {
        "group": "larger-runners",
        "labels": ["ubuntu-24.04-8core"],
    }


def test_rejeita_arquivo_vazio_invalido_e_muito_grande(tmp_path: Path) -> None:
    with pytest.raises(WorkflowParseError, match="vazio"):
        parse_workflow_text("   \n  ", "empty.yml")

    with pytest.raises(WorkflowParseError, match="YAML inválido"):
        parse_workflow_text("jobs:\n  bad: [unclosed", "broken.yml")

    with pytest.raises(WorkflowParseError, match="mapeamento YAML"):
        parse_workflow_text("- item1\n- item2\n", "list.yml")

    huge_file = tmp_path / "huge.yml"
    huge_file.write_text("a" * (MAX_WORKFLOW_BYTES + 1), encoding="utf-8")
    with pytest.raises(WorkflowParseError, match="excede o limite"):
        parse_workflow_file(huge_file)


def test_leitura_de_arquivo_em_disco(tmp_path: Path) -> None:
    wf_file = tmp_path / "sample.yml"
    wf_file.write_text("on: workflow_dispatch\njobs:\n  ping:\n    runs-on: ubuntu-slim\n")

    wf = parse_workflow_file(wf_file)
    assert wf.file_path == str(wf_file)
    assert wf.jobs["ping"].runs_on == "ubuntu-slim"
