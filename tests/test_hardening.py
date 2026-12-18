from decimal import Decimal
from pathlib import Path

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import BilledCost
from ci_cost_guardian.engine import analyze_path


def test_repository_identity(tmp_path, capsys):
    path = tmp_path / "ci.yml"
    path.write_text("""jobs:
  own:
    uses: Team/app/.github/workflows/shared.yml@main
  other:
    uses: Other/app/.github/workflows/shared.yml@main
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: Team/app@v1
""")
    assert main([str(path), "--repository", "team/app", "--plain"]) == 0
    rows = capsys.readouterr().out
    assert rows.count("CCG008") == 2 and "Other/app" in rows and "Team/app@v1" in rows
    assert sum(f.rule_id == "CCG008" for f in analyze_path(path).findings) == 3


def test_locked_ruff():
    repo = Path(__file__).resolve().parents[1] / "benchmarks/workflows/astral-sh__ruff"
    assert sum(f.rule_id == "CCG008" for f in analyze_path(repo).findings) == 6
    assert not any(
        f.rule_id == "CCG008" for f in analyze_path(repo, repository="astral-sh/ruff").findings
    )


def test_gitlab_inheritance(tmp_path):
    p = tmp_path / ".gitlab-ci.yml"
    p.write_text("""include:
  - remote: https://example.invalid/ci
  - local: $DYNAMIC
default:
  timeout: 10m
  interruptible: true
  cache: {paths: [.npm]}
safe:
  script: [npm ci, npm run build]
  rules:
    - changes: [src/**]
optout:
  inherit: {default: false}
  script: npm ci
""")
    hits = analyze_path(p).findings
    assert [(f.location, f.rule_id) for f in hits] == [
        ("optout", r) for r in ("GL001", "GL002", "GL004")
    ]
    assert all("ignorados" in f.evidence_bundle.assumptions[-1] for f in hits)


@pytest.mark.parametrize(
    "raw",
    ["a: &a [*a]", "x: 1\nx: 2", "a" * (2 * 1024 * 1024 + 1), "job: !unknown value"],
    ids=["cycle", "duplicate", "oversize", "unsafe_tag"],
)
def test_invalid_yaml(tmp_path, raw):
    p = tmp_path / "ci.yml"
    p.write_text(raw)
    assert len(analyze_path(p).errors) == 1


def test_merge_and_non_strings(tmp_path):
    p = tmp_path / "ci.yml"
    p.write_text("""defaults: &base
  timeout-minutes: 12
  runs-on: windows-latest
jobs:
  void: null
  empty: {}
  merged:
    <<: *base
    timeout-minutes: 3
    name: [123]
    steps: [null, {run: true, uses: 33, with: null}]
""")
    report = analyze_path(p)
    assert not report.errors
    assert not {f.rule_id for f in report.findings} & {"CCG003", "CCG008", "CCG009"}


@pytest.mark.parametrize(
    "value", [True, 1.5, 1, "7", Decimal("NaN"), Decimal("Infinity"), Decimal("-0.1")]
)
def test_billing_rejects_inexact_and_invalid_amounts(value):
    with pytest.raises(ValueError):
        BilledCost("github", "repository", "partial", net_amount=value)


def test_discovery_never_follows_links(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "workflows").mkdir()
    secret = outside / "workflows/ci.yml"
    secret.write_text("on: pull_request")
    (repo / ".github").symlink_to(outside, target_is_directory=True)
    (repo / ".gitlab-ci.yml").symlink_to(secret)
    (repo / ".circleci").symlink_to(outside, target_is_directory=True)
    (outside / "config.yml").write_text("setup: true")
    paths = repo / ".forgejo/workflows"
    paths.mkdir(parents=True)
    (paths / "ci.yml").symlink_to(secret)
    assert analyze_path(repo).workflows_scanned == 0
    assert analyze_path(repo / ".github/workflows/ci.yml").errors


def test_user_commands_are_never_executed(tmp_path, capsys):
    marker = tmp_path / "executed"
    path = tmp_path / "test.yml"
    path.write_text(
        f"jobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: touch {marker}\n"
    )
    for args in ([], ["--plain"], ["--patch"], ["--format", "html"]):
        assert main([str(path), *args]) == 0
        capsys.readouterr()
        assert not marker.exists()
