"""Testes unitários para o Context Engine (Etapa 3)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from ci_cost_guardian.context import build_repository_context, build_workflow_context
from ci_cost_guardian.models import AnalysisError
from ci_cost_guardian.parser import parse_workflow_text


def test_workflow_context_triggers_e_formatos() -> None:
    wf = parse_workflow_text(
        """
on:
  push:
    branches: [main, release/**]
    tags: ["v*"]
    paths: ["src/**"]
  pull_request:
    branches-ignore: [gh-pages]
    paths-ignore: ["docs/**"]
  pull_request_target:
  schedule:
    - cron: "0 0 * * *"
  workflow_dispatch:
  release:
    types: [published]
  workflow_call:
jobs:
  ping:
    runs-on: ubuntu-latest
""",
        "all_triggers.yml",
    )
    ctx = build_workflow_context(wf)
    t = ctx.triggers
    assert t.has_push is True
    assert t.has_pull_request is True
    assert t.has_pull_request_target is True
    assert t.has_schedule is True
    assert t.has_workflow_dispatch is True
    assert t.has_release is True
    assert t.has_workflow_call is True
    assert t.push_branches == ("main", "release/**")
    assert t.push_tags == ("v*",)
    assert t.pr_paths_ignore == ("docs/**",)


def test_dependency_graph_valido_ausente_invalido_e_ciclo() -> None:
    wf_valid = parse_workflow_text(
        """
on: push
jobs:
  build:
    runs-on: ubuntu-latest
  test:
    needs: build
    runs-on: ubuntu-latest
  deploy:
    needs: [build, test]
    runs-on: ubuntu-latest
""",
        "valid_dag.yml",
    )
    ctx_valid = build_workflow_context(wf_valid)
    assert ctx_valid.dependency_graph.is_valid is True
    assert ctx_valid.dependency_graph.edges["deploy"] == ("build", "test")

    wf_broken = parse_workflow_text(
        """
on: push
jobs:
  a:
    needs: b
    runs-on: ubuntu-latest
  b:
    needs: a
    runs-on: ubuntu-latest
  c:
    needs: ghost
    runs-on: ubuntu-latest
  d:
    needs: 123
    runs-on: ubuntu-latest
""",
        "broken_dag.yml",
    )
    ctx_broken = build_workflow_context(wf_broken)
    assert ctx_broken.dependency_graph.is_valid is False
    assert ("c", "ghost") in ctx_broken.dependency_graph.missing_dependencies
    assert "d" in ctx_broken.dependency_graph.invalid_needs_jobs
    assert len(ctx_broken.dependency_graph.cycles) == 1
    assert set(ctx_broken.dependency_graph.cycles[0]) == {"a", "b"}


def test_matrix_estatica_include_exclude_fail_fast_e_dinamica() -> None:
    # 2 * 3 = 6; exclude 1 -> 5; include 1 existente (enriquece, nao soma) + 1 nova -> 6
    # fail-fast: true nao reduz a cardinalidade definida pela matriz!
    wf_static = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: true
      matrix:
        os: [ubuntu-latest, macos-latest]
        python: ["3.11", "3.12", "3.13"]
        exclude:
          - os: macos-latest
            python: "3.11"
        include:
          - os: ubuntu-latest
            python: "3.12"
            coverage: true
          - os: windows-latest
            python: "3.12"
""",
        "matrix_static.yml",
    )
    m_static = build_workflow_context(wf_static).jobs["test"].matrix
    assert m_static.is_matrix is True
    assert m_static.is_dynamic is False
    assert m_static.effective_combinations == 6
    assert m_static.fail_fast is True

    wf_dynamic = parse_workflow_text(
        """
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix: ${{ fromJson(needs.setup.outputs.matrix) }}
""",
        "matrix_dyn.yml",
    )
    m_dyn = build_workflow_context(wf_dynamic).jobs["test"].matrix
    assert m_dyn.is_matrix is True
    assert m_dyn.is_dynamic is True
    assert m_dyn.effective_combinations is None
    assert m_dyn.dynamic_reason is not None


def test_environment_string_e_objeto_e_deploy_hints() -> None:
    wf = parse_workflow_text(
        """
on: push
jobs:
  prod_str:
    runs-on: ubuntu-latest
    environment: production
  staging_obj:
    runs-on: ubuntu-latest
    environment:
      name: staging
      url: https://staging.example.com
""",
        "env.yml",
    )
    ctx = build_workflow_context(wf)
    assert ctx.has_environment is True
    assert ctx.is_deploy_like is True
    assert ctx.jobs["prod_str"].has_environment is True
    assert ctx.jobs["prod_str"].environment_name == "production"
    assert ctx.jobs["staging_obj"].has_environment is True
    assert ctx.jobs["staging_obj"].environment_name == "staging"


def test_cache_e_filtros_de_paths() -> None:
    wf = parse_workflow_text(
        """
on: pull_request
jobs:
  changes:
    runs-on: ubuntu-latest
    steps:
      - uses: dorny/paths-filter@v3
  node_cached:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-node@v4
        with:
          node-version: 20
          cache: npm
      - run: npm ci
  py_uncached:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
      - run: pip install -r requirements.txt
""",
        "cache_paths.yml",
    )
    ctx = build_workflow_context(wf)
    assert ctx.has_path_filter_step is True
    assert ctx.jobs["changes"].has_path_filter_step is True
    assert ctx.jobs["node_cached"].ecosystems == ("node",)
    assert ctx.jobs["node_cached"].has_cache is True
    assert ctx.jobs["py_uncached"].ecosystems == ("python",)
    assert ctx.jobs["py_uncached"].has_cache is False


def test_repository_context_reusable_e_erros_parciais_imutavel() -> None:
    caller = parse_workflow_text(
        """
on: pull_request
jobs:
  call-ci:
    uses: ./.github/workflows/reusable.yml
  call-missing:
    uses: ./.github/workflows/missing.yml
""",
        ".github/workflows/caller.yml",
    )
    reusable = parse_workflow_text(
        """
on: workflow_call
jobs:
  test:
    runs-on: ubuntu-latest
""",
        ".github/workflows/reusable.yml",
    )
    errors = [AnalysisError(file_path=".github/workflows/broken.yml", message="YAML inválido")]
    repo_ctx = build_repository_context(".", [caller, reusable], errors=errors)

    assert len(repo_ctx.workflows) == 2
    assert repo_ctx.is_partial is True
    assert repo_ctx.parse_error_count == 1
    assert repo_ctx.reusable_targets["./.github/workflows/reusable.yml"] == (
        ".github/workflows/caller.yml",
    )
    assert repo_ctx.unresolved_reusable_calls == (
        (".github/workflows/caller.yml", "./.github/workflows/missing.yml"),
    )

    with pytest.raises(FrozenInstanceError):
        repo_ctx.is_partial = False  # type: ignore[misc]
    with pytest.raises(TypeError):
        repo_ctx.reusable_targets["x"] = ("y",)  # type: ignore[index]
