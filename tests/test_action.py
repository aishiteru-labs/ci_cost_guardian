"""Exercise the composite Action's Bash step without a GitHub runner or network."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPRESS = ROOT / "benchmarks/workflows/expressjs__express/.github/workflows/ci.yml"
ACTION = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
(STEP,) = ACTION["runs"]["steps"]
TOKEN = "fake-action-token"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="Composite Action needs Bash")


def run_action(workspace, *, stub=False, token="", repository="", **inputs):
    env = {
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
        "GITHUB_ACTION_PATH": str(ROOT),
        "GITHUB_WORKSPACE": str(workspace),
        "GITHUB_OUTPUT": str(workspace / "output"),
        "GITHUB_TOKEN": token,
        "GITHUB_REPOSITORY": repository,
    }
    for name, spec in ACTION["inputs"].items():
        key = "INPUT_" + name.upper().replace("-", "_")
        assert STEP["env"][key] == "${{ inputs." + name + " }}"
        env[key] = inputs.pop(name, spec.get("default", ""))
    assert not inputs
    if stub:
        # Capture only argument values and the presence of the variable, never its value.
        interpreter = workspace / "python3"
        interpreter.write_text(
            "#!/bin/bash\n"
            '[[ "$1" == -I ]] && exit 0\n'
            'printf "%s\\n" "${GITHUB_TOKEN+present}" "$@"\n',
            encoding="utf-8",
        )
        interpreter.chmod(0o700)
        env["PATH"] = str(workspace) + os.pathsep + env["PATH"]
    result = subprocess.run(
        ["bash", "-c", STEP["run"]],
        check=False,
        env=env,
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert TOKEN not in result.stdout + result.stderr
    return result


def test_action_offline_defaults(tmp_path):
    assert ACTION["inputs"]["with-usage"]["default"] == "false"
    assert STEP["env"]["GITHUB_TOKEN"] == (
        "${{ (inputs.with-usage == 'true' || inputs.forecast-days != '') "
        "&& (env.GITHUB_TOKEN || github.token) || '' }}"
    )
    result = run_action(tmp_path, stub=True, token=TOKEN)
    assert result.returncode == 0
    assert result.stdout.splitlines()[0] == ""  # even an inherited token is removed
    assert result.stdout.splitlines()[-5:] == ["--format", "text", "--fail-on=high", "--", "."]
    assert not (tmp_path / "output").exists()


def test_action_forecast_enables_usage_for_current_repo(tmp_path):
    assert ACTION["inputs"]["forecast-days"]["default"] == ""
    result = run_action(
        tmp_path,
        stub=True,
        token=TOKEN,
        repository="sample/project",
        **{"forecast-days": "14", "no-billing": "true"},
    )
    assert result.returncode == 0
    args = result.stdout.splitlines()
    assert args[0] == "present" and args.count("--with-usage") == 1
    assert args[args.index("--repo") + 1] == "sample/project"
    assert args[args.index("--forecast-days") + 1] == "14"
    assert "--no-billing" in args and "--since" not in args and "--until" not in args
    assert "--fail-on-budget" not in args and "--budget-warn-pct" not in args


def test_action_budget_arguments(tmp_path):
    assert ACTION["inputs"]["fail-on-budget"]["default"] == "false"
    options = {
        "forecast-days": "14",
        "max-projected-minutes": "0",
        "max-projected-usd": "8.15",
        "budget-warn-pct": "95.5",
    }
    result = run_action(
        tmp_path,
        stub=True,
        repository="sample/project",
        token=TOKEN,
        **options,
        **{"fail-on-budget": "true"},
    )
    assert result.returncode == 0
    args = result.stdout.splitlines()
    for name, value in options.items():
        assert args[args.index("--" + name) + 1] == value
    assert args.count("--fail-on-budget") == 1
    assert run_action(tmp_path, **{"fail-on-budget": "yes"}).returncode == 2
    assert run_action(tmp_path, **{"max-projected-usd": "1"}).returncode == 2


@pytest.mark.parametrize("days", ["-1", "91", "14 --public", "abc"])
def test_action_forecast_rejects_invalid_lookback(tmp_path, days):
    assert run_action(tmp_path, stub=True, **{"forecast-days": days}).returncode == 2


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_action_static_formats(tmp_path, output_format):
    result = run_action(tmp_path, target=str(EXPRESS), format=output_format)
    assert result.returncode == 0, result.stderr
    assert "CCG006" in result.stdout
    if output_format == "json":
        assert "cost_analysis" not in json.loads(result.stdout)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("allowance", ["allowance-usd", "allowance-minutes"])
def test_action_usage_arguments(tmp_path, allowance):
    options = {
        "repo": "sample/project",
        "since": "2026-01-01",
        "until": "2026-02-01",
        "billing-scope": "enterprise",
        "billing-account": "example",
        "max-pages": "3",
        allowance: "10",
        "credits": "1.50",
    }
    result = run_action(
        tmp_path,
        stub=True,
        token=TOKEN,
        format="json",
        public="true",
        **{"with-usage": "true", **options},
    )
    assert result.returncode == 0
    args = result.stdout.splitlines()
    assert args[0] == "present"
    assert "--with-usage" in args and "--public" in args
    for name, value in options.items():
        assert args[args.index("--" + name) + 1] == value
    assert all(TOKEN.encode() not in f.read_bytes() for f in tmp_path.iterdir())


@pytest.mark.parametrize("threshold,code", [("none", 0), ("medium", 1)])
def test_action_sarif_preserves_status_and_output(tmp_path, threshold, code):
    report = tmp_path / "ci-cost-guardian.sarif"
    sentinel = tmp_path / "existing"
    sentinel.write_text("unchanged")
    report.symlink_to(sentinel)
    result = run_action(tmp_path, target=str(EXPRESS), format="sarif", **{"fail-on": threshold})
    assert result.returncode == code, result.stderr
    assert sentinel.read_text() == "unchanged"
    assert (tmp_path / "output").read_text() == "sarif-file=ci-cost-guardian.sarif\n"
    assert ACTION["outputs"]["sarif-file"]["value"] == "${{ steps.analyze.outputs.sarif-file }}"
    assert report.read_text(encoding="utf-8") == result.stdout
    sarif = json.loads(result.stdout)
    assert sarif["version"] == "2.1.0"
    assert any(r["ruleId"] == "CCG006" for r in sarif["runs"][0]["results"])


@pytest.mark.parametrize(
    "options",
    [
        {"format": "sarif", "with-usage": "true"},
        {"format": "sarif", "target": "missing.yml"},
        {"with-usage": "true"},
        {"repo": "sample/project"},
        {"format": "unknown"},
    ],
)
def test_action_invalid_options_leave_no_report(tmp_path, options):
    result = run_action(tmp_path, **options)
    assert result.returncode == 2
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("threshold,code", [("none", 0), ("medium", 1)])
def test_action_html(tmp_path, threshold, code):
    sentinel = tmp_path / "existing"
    sentinel.write_text("safe")
    report = tmp_path / "ci-cost-guardian.html"
    report.symlink_to(sentinel)
    result = run_action(
        tmp_path, target=str(EXPRESS), format="html", token=TOKEN, **{"fail-on": threshold}
    )
    assert result.returncode == code, result.stderr
    assert not report.is_symlink() and sentinel.read_text() == "safe"
    assert (tmp_path / "output").read_text() == "html-file=ci-cost-guardian.html\n"
    assert report.read_text().startswith("<!doctype html>")
    assert ACTION["outputs"]["html-file"]["value"] == "${{ steps.analyze.outputs.html-file }}"
    assert TOKEN not in report.read_text()


def test_action_rejects_unsafe_targets(tmp_path):
    for inputs in ({"target": "../"}, {"format": "html", "with-usage": "true"}):
        assert run_action(tmp_path, token=TOKEN, **inputs).returncode == 2
    assert not list(tmp_path.iterdir())


def test_v4_budget_arguments(tmp_path):
    result = run_action(
        tmp_path,
        stub=True,
        repository="a/b",
        **{
            "forecast-days": "28",
            "max-observed-minutes": "100",
            "max-total-usd": "2.50",
            "max-storage-usd": "0",
            "max-billed-usd": "2",
            "include-costs": "true",
            "format": "text",
        },
    )
    assert result.returncode == 0
    args = result.stdout
    for item in (
        "--max-observed-minutes=100",
        "--max-total-usd=2.50",
        "--max-storage-usd=0",
        "--max-billed-usd=2",
        "--include-costs",
    ):
        assert item in args
    assert "--apply" not in args
