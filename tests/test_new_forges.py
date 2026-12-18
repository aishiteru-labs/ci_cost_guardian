import json

import pytest

from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.parser import parse_workflow_file
from ci_cost_guardian.reporter import format_sarif_report


@pytest.mark.parametrize("forge", [".github", ".forgejo", ".gitea"])
def test_action_references(tmp_path, forge):
    path = tmp_path / forge / "workflows" / "ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text("""on: push
jobs:
  call:
    uses: org/repo/.github/workflows/package.yml@branch
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - name: Pin this
        uses: org/tool/sub@v1 # mutable
      - uses: https://forge.example/org/tool@main
      - uses: ./local
      - uses: docker://alpine:3
      - uses: org/tool@0123456789012345678901234567890123456789
      - uses: org/tool@${{ inputs.ref }}
      - uses: org/tool@abc1234
""")
    report = analyze_path(tmp_path)
    spans = parse_workflow_file(path).node_spans
    assert [f.line_number for f in report.findings] == [4, 10, 11, 16]
    for f in report.findings:
        assert (f.rule_id, f.severity, f.change_risk) == ("CCG008", "low", "moderate")
        assert f.validation_steps and f.evidence_bundle.assumptions
        assert spans[f.location] == (f.line_number, f.line_number)
        assert (
            f.evidence_bundle.locations[0].snippet
            == path.read_text().splitlines()[f.line_number - 1]
        )
    rule = json.loads(format_sarif_report(report))["runs"][0]["tool"]["driver"]["rules"][0]
    assert rule["id"] == "CCG008" and "mutable" in rule["shortDescription"]["text"]


def test_isolated_gitlab(tmp_path):
    gh = tmp_path / ".github/workflows"
    gh.mkdir(parents=True)
    (gh / "a.yml").write_text(
        "on: push\njobs: {build: {runs-on: ubuntu-latest, steps: [{uses: actions/checkout@v4}]}}"
    )
    gl = tmp_path / ".gitlab-ci.yml"
    gl.write_text("""include:
  - remote: https://example.invalid/pipeline.yml
  - local: $TEMPLATE
build:
  parallel: 5
  script: npm ci
test:
  script: npm ci
  cache: {paths: [.npm]}
  timeout: 10m
  interruptible: true
""")
    (tmp_path / "unrelated.yml").write_text("bad: [")
    report = analyze_path(tmp_path)
    assert not report.errors and report.workflows_scanned == 2
    assert [f.rule_id for f in report.findings] == ["GL001", "GL002", "GL003", "GL004", "CCG003"]
    for f in analyze_path(gl).findings:
        assert f.location == "build" and f.line_number == 4
        bundle = f.evidence_bundle
        assert bundle.assumptions and bundle.derived_facts["includes_skipped"]
        assert bundle.locations[0].snippet == "build:\n  parallel: 5\n  script: npm ci"


def test_gitlab_guards_and_default_inheritance(tmp_path):
    gl = tmp_path / ".gitlab-ci.yml"
    gl.write_text("""default:
  cache: {paths: [.npm]}
  interruptible: true
  timeout: 20m
.template: {script: npm ci}
child: {extends: .template, script: npm ci}
bridge: {trigger: other/project}
build:
  parallel: {matrix: [{OS: [a, b], V: [1, 2]}]}
  script: npm ci
  rules:
    - changes: [src/**]
other: {script: npm ci}
ship:
  environment: production
  inherit: {default: false}
  timeout: 30m
  script: ./ship
""")
    assert not analyze_path(tmp_path).findings
    gl.write_text(
        gl.read_text().replace("changes: [src/**]", "if: '$CI_PIPELINE_SOURCE == \"push\"'")
    )
    assert [f.rule_id for f in analyze_path(gl).findings] == ["GL003"]
    gl.write_text("include: [{remote: 'https://invalid.example/config'}]\n")
    assert not analyze_path(gl).findings
    gl.write_text("test: {script: x, script: y}")
    assert analyze_path(gl).errors


@pytest.mark.parametrize(
    "trigger,activity,hit",
    [
        ("pull_request", "closed", False),
        ("pull_request_target", "labeled", False),
        ("pull_request_target", "opened, synchronize", True),
    ],
)
def test_pr_update_scope(tmp_path, trigger, activity, hit):
    path = tmp_path / "release.yml"
    path.write_text(f"on:\n  {trigger}:\n    types: [{activity}]\njobs: {{}}\n")
    assert any(f.rule_id == "CCG001" for f in analyze_path(path).findings) == hit


def test_gitlab_deploy_and_commands(tmp_path):
    gl = tmp_path / ".gitlab-ci.yml"
    gl.write_text("""default:
  timeout: 5m
workflow:
  rules:
    - changes: [src/**]
check:
  script: yarn test
  interruptible: true
build:
  script: npm run build
  interruptible: true
delivery:
  stage: deploy
  script: npm ci
""")
    assert not analyze_path(gl).findings
    gl.write_text(gl.read_text().replace("yarn test", "yarn install"))
    result = analyze_path(gl)
    assert [(f.rule_id, f.location) for f in result.findings] == [
        ("CCG009", "check.script"),
        ("GL004", "check"),
        ("GL004", "delivery"),
    ]
