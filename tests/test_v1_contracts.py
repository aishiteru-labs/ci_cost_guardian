"""Public release contracts. No requests are made, including for schema references."""

import json
import tomllib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft4Validator, ValidationError

from ci_cost_guardian import __version__
from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import (
    BilledCost,
    CostEvidence,
    EstimatedCost,
    ObservedUsage,
    TimePeriod,
)
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.pricing import reconcile
from ci_cost_guardian.reporter import with_costs

ROOT = Path(__file__).resolve().parents[1]


def types(obj):
    return {k: type(v) for k, v in obj.items()}


def test_report_keys_and_types(capsys, tmp_path):
    assert main(["demo", "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert types(d) == {
        "target": str,
        "workflows_scanned": int,
        "summary": dict,
        "findings": list,
        "errors": list,
        "disclaimer": str,
    }
    assert types(d["summary"]) == {"total_findings": int, "by_severity": dict, "errors": int}
    assert set(types(d["summary"]["by_severity"]).values()) == {int}
    assert d["summary"]["total_findings"] == len(d["findings"]) > 0
    for f in d["findings"]:
        fields = "rule_id category severity confidence file_path location evidence title explanation suggestion change_risk risk_notes expected_impact"
        assert types(f) == dict.fromkeys(fields.split(), str) | {
            "line_number": int,
            "validation_steps": list,
            "evidence_bundle": dict,
        }
        bundle = f["evidence_bundle"]
        assert types(bundle) == {
            "summary": str,
            "locations": list,
            "derived_facts": dict,
            "assumptions": list,
        }
        assert types(bundle["locations"][0]) == {
            "file_path": str,
            "yaml_path": str,
            "line_start": int,
            "line_end": int,
            "snippet": str,
        }
    (tmp_path / "bad.yml").write_text("on: [")
    assert main([str(tmp_path), "--format", "json"]) == 0
    assert types(json.loads(capsys.readouterr().out)["errors"][0]) == {
        "file_path": str,
        "message": str,
    }


def test_schema_and_locations(tmp_path, capsys):
    # OASIS SARIF v2.1.0 errata 01. The schema's id is its canonical download URL.
    schema = json.loads(
        (ROOT / "tests/fixtures/sarif-schema-2.1.0.json").read_text(encoding="utf8")
    )
    Draft4Validator.check_schema(schema)
    validator = Draft4Validator(schema)
    gh = tmp_path / ".github/workflows"
    gh.mkdir(parents=True)
    (gh / "invalid.yml").write_text("[")
    (gh / "ci.yml").write_text(
        "on: push\njobs: {run: {runs-on: ubuntu-latest, steps: [{uses: other/action@main}]}}"
    )
    (tmp_path / ".gitlab-ci.yml").write_text("lint: {script: npm ci}")
    for target in ("demo", str(tmp_path)):
        assert main([target, "--format", "sarif"]) == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["$schema"] == schema["id"] and doc["version"] == "2.1.0"
        validator.validate(doc)
        run = doc["runs"][0]
        rules = run["tool"]["driver"]["rules"]
        for result in run["results"]:
            rule = rules[result["ruleIndex"]]
            assert result["ruleId"] == rule["id"]
            assert rule["shortDescription"]["text"] != rule["id"]
            assert result["locations"][0]["physicalLocation"]["region"]["startLine"] > 0
        with pytest.raises(ValidationError):
            validator.validate({**doc, "version": "invalid"})


def test_tsv_and_status(tmp_path, capsys):
    assert main([str(tmp_path), "--plain"]) == 0
    assert capsys.readouterr().out.encode() == b""
    assert main(["demo", "--plain", "--fail-on", "medium"]) == 1
    records = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    assert all(len(row) == 6 for row in records)
    path, *values = records[0]
    assert Path(path).name == "demo_express_ci.yml"
    assert values == [
        "47",
        "CCG006",
        "medium",
        "moderate",
        "Pull request matrix has 18 combinations and no path filter",
    ]
    assert main([str(tmp_path / "missing")]) == 2
    assert "Error:" in capsys.readouterr().err


def test_financial_boundaries():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 2, tzinfo=UTC)
    period = TimePeriod(start, end)
    evidence = CostEvidence(
        "fixture", "github", period, end, "test", "high", metadata={"repository": "a/b"}
    )
    obs = ObservedUsage(
        "github", "a/b", period, 1, 1, 0, 0, 1, 0, Decimal(61), Decimal(61), 2, evidence
    )
    est = EstimatedCost(
        "github", "USD", Decimal("0.012"), "fixture", "observed_usage_projection", evidence
    )
    bill = BilledCost(
        "github",
        "repository",
        "available",
        gross_amount=Decimal("10.00"),
        discount_amount=Decimal("3.00"),
        net_amount=Decimal("7.00"),
        evidence=evidence,
    )
    rec = reconcile(obs, est, bill)
    assert rec.observed is obs and rec.estimated is est and rec.billed is bill
    data = json.loads(with_costs("{}", rec, as_json=True))["cost_analysis"]
    assert data["observed"]["total_rounded_minutes"] == 2
    assert data["estimated"]["estimated_amount"] == "0.012"
    assert data["billed"]["net_amount"] == "7.00"
    assert data["billed"]["effective_paid_amount"] is None
    assert "net_amount" not in data["estimated"] and "estimated_amount" not in data["observed"]
    assert reconcile(obs, est, None).billed is None


def test_release_contract():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == __version__ == "2.0.0"
    assert project["dependencies"] == ["PyYAML>=6.0.1"]
    release = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    jobs = release["jobs"]
    assert "GITHUB_REF_NAME" in str(jobs["build"])
    pub = jobs["publish"]
    assert pub["environment"] == "pypi" and pub["needs"] == "build"
    assert pub["permissions"] == {"id-token": "write", "contents": "read"}
    assert pub["steps"][0]["with"]["name"] == jobs["build"]["steps"][-1]["with"]["name"]
    assert pub["steps"][-1] == {
        "name": "Publish with PyPI Trusted Publishing",
        "uses": "pypa/gh-action-pypi-publish@release/v1",
    }
    report = analyze_path(ROOT)
    assert not report.errors and report.workflows_scanned == 2
    assert [(Path(f.file_path).name, f.rule_id, f.evidence) for f in report.findings] == [
        ("release.yml", "CCG008", "uses: pypa/gh-action-pypi-publish@release/v1")
    ]
