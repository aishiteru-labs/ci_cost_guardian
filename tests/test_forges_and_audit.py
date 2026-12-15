"""Descoberta com contextos separados e regressões do corpus revisado."""

import json
from pathlib import Path

import pytest

from ci_cost_guardian.context import build_repository_context
from ci_cost_guardian.engine import analyze_path, discover_workflow_files
from ci_cost_guardian.parser import parse_workflow_file
from ci_cost_guardian.reporter import format_sarif_report

FORGES = (".github", ".gitea", ".forgejo")
ROOT = Path(__file__).resolve().parents[1] / "benchmarks"


def workflow(root, forge, event="push", name="ci.yml", cmd="npm ci"):
    path = root / forge / "workflows" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"on: {event}\njobs:\n  run:\n    runs-on: ubuntu-latest\n    steps:\n      - run: {cmd}\n",
        encoding="utf8",
    )
    return path


@pytest.mark.parametrize("forge", FORGES)
def test_discover_each_forge(tmp_path, forge):
    root = tmp_path / "other.yaml"
    root.write_text("ignored: true", encoding="utf8")
    assert discover_workflow_files(tmp_path) == [root]
    first = workflow(tmp_path, forge, name="a.yaml")
    second = workflow(tmp_path, forge, name="b.yml")
    first.with_name("other.json").write_text("{}", encoding="utf8")
    assert discover_workflow_files(tmp_path) == [first, second]
    assert discover_workflow_files(first.parent) == [first, second]
    assert discover_workflow_files(first) == [first]
    report = analyze_path(tmp_path)
    assert report.workflows_scanned == 2 and not report.errors
    results = json.loads(format_sarif_report(report))["runs"][0]["results"]
    assert [r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in results] == [
        f"{forge}/workflows/a.yaml",
        f"{forge}/workflows/b.yml",
    ]


def test_identical_names_independent_events_and_parse_errors(tmp_path):
    github = workflow(tmp_path, ".github")
    gitea = workflow(tmp_path, ".gitea", "pull_request")
    forgejo = workflow(tmp_path, ".forgejo", "pull_request")
    assert discover_workflow_files(tmp_path) == [github, gitea, forgejo]
    report = analyze_path(tmp_path)
    assert report.workflows_scanned == 3 and not any(f.rule_id == "CCG005" for f in report.findings)
    workflow(tmp_path, ".github", "pull_request", "pr.yml")
    forgejo.write_text("jobs: [", encoding="utf8")
    report = analyze_path(tmp_path)
    assert len(report.errors) == 1 and report.errors[0].file_path == str(forgejo)
    assert [f.file_path for f in report.findings if f.rule_id == "CCG005"] == [str(github)]


@pytest.mark.parametrize("forge", FORGES)
def test_local_reusable(tmp_path, forge):
    base = workflow(tmp_path, forge, event="workflow_call", name="base.yml")
    caller = workflow(tmp_path, forge)
    ref = f"./{forge}/workflows/base.yml"
    caller.write_text(f"on: push\njobs:\n  call:\n    uses: {ref}\n", encoding="utf8")
    ctx = build_repository_context(str(tmp_path), [parse_workflow_file(p) for p in (base, caller)])
    assert not ctx.unresolved_reusable_calls
    assert ctx.reusable_targets[ref] == (str(caller),)


def test_rust_commands_do_not_duplicate_go_setup(tmp_path):
    path = workflow(tmp_path, ".github")
    path.write_text(
        """on: push
jobs:
  shellcheck:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-go@v7
  rust:
    runs-on: ubuntu-latest
    steps:
      - run: cargo test --doc && cargo build --release
""",
        encoding="utf8",
    )
    assert not [f for f in analyze_path(path).findings if f.rule_id == "CCG007"]
    path.write_text(
        path.read_text(encoding="utf8").replace("cargo test", "go test"), encoding="utf8"
    )
    hits = [f for f in analyze_path(path).findings if f.rule_id == "CCG007"]
    assert len(hits) == 1 and "'go'" in hits[0].evidence


def test_real_shellcheck_regression():
    path = ROOT / "workflows/astral-sh__ruff/.github/workflows/ci.yaml"
    report = analyze_path(path)
    assert report.workflows_scanned == 1 and not report.errors
    hits = {f.location for f in report.findings if f.rule_id == "CCG007"}
    assert "jobs (shellcheck)" not in hits
    assert "jobs (minimize-ty-fuzz)" in hits


def test_manual_label_keys_and_sources():
    labels = json.loads((ROOT / "labels/corpus_labels.json").read_text(encoding="utf8"))["labels"]
    keys = set()
    for item in labels:
        key = (item["workflow_id"], item["rule_id"], item["location"])
        assert key not in keys and item["rationale"].strip()
        keys.add(key)
        parent = ROOT if key[0].startswith("anti_patterns/") else ROOT / "workflows"
        assert (parent / key[0]).is_file()
        assert item["ground_truth"] in {"TP", "TN", "FP", "UNCERTAIN"}
