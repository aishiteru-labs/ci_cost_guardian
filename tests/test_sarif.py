"""Contrato SARIF 2.1.0 e compatibilidade com os relatórios existentes."""

import json
from dataclasses import replace
from unittest.mock import patch

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.reporter import format_json_report, format_sarif_report, format_text_report


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / ".github" / "workflows" / "ação #1.yml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n", encoding="utf8"
    )
    return path


def test_sarif_cli_and_native_locations(sample, capsys):
    with patch("ci_cost_guardian.cli.GitHubActionsProvider") as provider:
        for target in (sample, sample.parent, sample.parents[2]):
            assert main([str(target), "--format", "sarif", "--fail-on", "medium"]) == 1
            doc = json.loads(capsys.readouterr().out)
            assert doc["version"] == "2.1.0"
            (run,) = doc["runs"]
            assert run["tool"]["driver"]["name"] == "CI Cost Guardian"
            assert run["invocations"][0]["executionSuccessful"]
            rules = run["tool"]["driver"]["rules"]
            assert [r["id"] for r in rules] == ["CCG001", "CCG003"]
            items = run["results"]
            assert len(items) == 2
            for item, finding in zip(items, analyze_path(target).findings, strict=True):
                assert rules[item["ruleIndex"]]["id"] == item["ruleId"] == finding.rule_id
                message = item["message"]["text"].format()
                assert finding.explanation in message and finding.suggestion in message
                location = item["locations"][0]["physicalLocation"]
                assert location["region"]["startLine"] == finding.line_number
                assert (
                    location["artifactLocation"]["uri"]
                    == ".github/workflows/a%C3%A7%C3%A3o%20%231.yml"
                )
        provider.assert_not_called()


@pytest.mark.parametrize(
    ("severity", "level"),
    [("high", "error"), ("medium", "warning"), ("low", "note"), ("info", "note")],
)
def test_levels_and_deduplicated_rules(sample, severity, level):
    report = analyze_path(sample)
    finding = replace(report.findings[0], severity=severity, rule_id="CUSTOM", line_number=None)
    report.findings = [finding, replace(finding, line_number=5)]
    run = json.loads(format_sarif_report(report))["runs"][0]
    assert len(run["tool"]["driver"]["rules"]) == 1
    assert [r["level"] for r in run["results"]] == [level, level]
    assert "region" not in run["results"][0]["locations"][0]["physicalLocation"]
    assert run["results"][1]["locations"][0]["physicalLocation"]["region"] == {"startLine": 5}


def test_no_results_and_partial_parse(tmp_path, sample):
    sample.write_text("on: push\njobs: {}\n", encoding="utf8")
    report = analyze_path(tmp_path)
    run = json.loads(format_sarif_report(report))["runs"][0]
    assert run["results"] == [] and run["tool"]["driver"]["rules"] == []
    sample.write_text("on: push\njobs: [", encoding="utf8")
    good = sample.with_name("good.yml")
    good.write_text("on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n", encoding="utf8")
    run = json.loads(format_sarif_report(analyze_path(tmp_path)))["runs"][0]
    invocation = run["invocations"][0]
    assert not invocation["executionSuccessful"]
    assert len(invocation["toolExecutionNotifications"]) == 1
    assert [r["ruleId"] for r in run["results"]] == ["CCG003"]


@pytest.mark.parametrize("mode", ["text", "json"])
def test_legacy_reporters_unchanged(sample, mode, capsys):
    report = analyze_path(sample)
    expected = (format_text_report if mode == "text" else format_json_report)(report)
    assert main(["--lang", "pt-BR", str(sample), "--format", mode]) == 0
    assert capsys.readouterr().out == expected + "\n"


def test_sarif_does_not_collect_or_publish_costs(sample):
    with (
        patch("ci_cost_guardian.cli.GitHubActionsProvider") as provider,
        pytest.raises(SystemExit) as err,
    ):
        main(
            [
                str(sample),
                "--format",
                "sarif",
                "--with-usage",
                "--repo",
                "a/b",
                "--since",
                "2026-01-01",
                "--until",
                "2026-02-01",
            ]
        )
    assert err.value.code == 2
    provider.assert_not_called()
