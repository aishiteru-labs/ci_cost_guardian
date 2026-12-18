"""Regressões do terminal. A coleta de uso é simulada, sem rede."""

import json
import re
import sys
from dataclasses import replace
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.cost_models import BilledCost, CostReconciliation
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.i18n import language
from ci_cost_guardian.models import AnalysisError, AnalysisReport
from ci_cost_guardian.reporter import (
    _width,
    _wrap,
    format_json_report,
    format_sarif_report,
    format_text_report,
)

EXPRESS = "benchmarks/workflows/expressjs__express/.github/workflows/ci.yml"
ANSI = re.compile(r"\x1b\[(?:38;5;\d+|0)m")


def _terminal(monkeypatch, tty=True):
    for name in (
        "NO_COLOR",
        "CI",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "FORGEJO_ACTIONS",
        "GITEA_ACTIONS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "96")
    output = StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setattr(output, "isatty", lambda: tty)
    return output


@pytest.mark.parametrize(
    "tty,env,flags",
    [
        (False, {}, []),
        (True, {"NO_COLOR": "1"}, []),
        (True, {"CI": "true"}, []),
        (True, {"GITHUB_ACTIONS": "true"}, []),
        (True, {"TERM": "dumb"}, []),
        (True, {}, ["--no-color"]),
    ],
)
def test_plain_output(monkeypatch, tty, env, flags):
    terminal = _terminal(monkeypatch, tty)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert main(["--lang", "pt-BR", EXPRESS, *flags]) == 0
    out = terminal.getvalue()
    assert "\x1b" not in out
    assert "CCG006" in out and "somente leitura" in out


def test_color_only_changes_presentation(monkeypatch):
    terminal = _terminal(monkeypatch)
    report = analyze_path(EXPRESS)
    before = format_json_report(report)
    colored = format_text_report(report)
    plain = format_text_report(report, no_color=True)
    assert "\x1b[38;5;222mMEDIUM\x1b[0m" in colored
    assert ANSI.sub("", colored) == plain
    assert plain.index("CCG006") < plain.index("CCG003")
    assert "1 medium  ·  6 low  ·  0 erros" in plain
    assert "safe 6" in plain and "moderate 1" in plain
    assert f"{EXPRESS}:47" in plain
    for n, line in enumerate(Path(EXPRESS).read_text(encoding="utf-8").splitlines()[46:49], 47):
        assert f"{n} │{line}" in plain
    assert "Sugestão" in plain and "Validar" in plain
    assert format_json_report(report) == before
    assert main([EXPRESS, "--fail-on", "medium"]) == 1
    assert "\x1b[" in terminal.getvalue() and " ms" in terminal.getvalue()


@pytest.mark.parametrize(
    "mode,formatter", [("json", format_json_report), ("sarif", format_sarif_report)]
)
@pytest.mark.parametrize("flags", [[], ["--no-color"]])
def test_machine_formats_are_unchanged_on_tty(monkeypatch, mode, formatter, flags):
    terminal = _terminal(monkeypatch)
    assert main([EXPRESS, "--format", mode, *flags]) == 0
    out = terminal.getvalue()
    assert out == formatter(analyze_path(EXPRESS)) + "\n"
    assert "\x1b" not in out and "\\u001b" not in out
    assert json.loads(out)


def test_clean_status_and_untrusted_controls(monkeypatch):
    _terminal(monkeypatch)
    report = AnalysisReport(".", 1)
    assert "\x1b[38;5;114mOK" in format_text_report(report)
    report.errors.append(AnalysisError("file.yml", "bad key\x1b[2J"))
    text = format_text_report(report)
    assert "OK" not in text and "[ERROR]" in text and "\x1b[2J" not in text
    assert "\x1b" not in format_text_report(report, no_color=True)


@pytest.mark.parametrize("flags", [[], ["--no-color"]])
def test_usage_respects_color_policy_and_payment_boundary(monkeypatch, flags):
    terminal = _terminal(monkeypatch)
    bill = BilledCost("github", "repository", "partial", net_amount=Decimal("0.004"))
    monkeypatch.setattr(
        "ci_cost_guardian.cli._collect", lambda args: CostReconciliation(billed=bill)
    )
    assert (
        main(
            [
                EXPRESS,
                "--lang",
                "pt-BR",
                "--with-usage",
                "--repo",
                "a/b",
                "--since",
                "2026-01-01",
                "--until",
                "2026-01-02",
                "--billing-scope",
                "organization",
                *flags,
            ]
        )
        == 0
    )
    out = terminal.getvalue()
    assert "offline" not in out.splitlines()[0]
    section = out.split("GitHub Actions | Histórico e custos", 1)[1]
    assert ("\x1b" in section) == (not flags)
    for label in ("ObservedUsage", "EstimatedCost", "BilledCost", "effective_paid_amount"):
        assert label in section
    assert "líquido USD 0.004" in section
    assert "Efetivamente pago — não informado" in section


@pytest.mark.parametrize("columns", [80, 96, 100])
@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_badges_and_scan_summary(monkeypatch, columns, lang):
    _terminal(monkeypatch)
    monkeypatch.setenv("COLUMNS", str(columns))
    with language(lang):
        report = analyze_path(EXPRESS)
        sample = next(f for f in report.findings if f.rule_id == "CCG006")
        report.findings[:] = [
            replace(sample, severity=level, line_number=n, title="配置 " * 35)
            for n, level in enumerate(["info", "medium", "low", "high"], 12345)
        ]
        output = format_text_report(report, elapsed_ms=Decimal("12.4"))
        live = format_text_report(report, with_usage=True, no_color=True)
    assert "v3.1.0" in output and "offline" in output and "12.4 ms" in output
    assert "live" in live.splitlines()[0] and "\x1b" not in live
    assert "--patch" in output and "1 high" in output
    lines = ANSI.sub("", output).splitlines()
    assert max(map(_width, lines)) <= columns
    badges = [line for line in lines if line.startswith("[")]
    assert [line.split()[0] for line in badges] == ["[HIGH]", "[MEDIUM]", "[LOW]", "[INFO]"]
    assert len({line.index(sample.rule_id) for line in badges}) == 1
    assert len({line.index("配置") for line in badges[1:]}) == 1


def test_wrap_preserves_wide_clusters():
    for cluster, cells in [("e\u0301", 1), ("中文", 4), ("👨‍💻", 2), ("🇧🇷", 2), ("مرحبا", 5)]:
        assert _width(cluster) == cells
        assert _wrap(cluster * 2, cells) == [cluster, cluster]


@pytest.mark.parametrize("flags", [[], ["--no-color"]])
def test_plain_tty_contract(monkeypatch, flags):
    terminal = _terminal(monkeypatch)
    assert main([EXPRESS, "--plain", *flags]) == 0
    output = terminal.getvalue()
    assert "\x1b" not in output
    rows = [row.split("\t") for row in output.splitlines()]
    assert len(rows) == 7 and all(len(row) == 6 for row in rows)
    assert rows[0] == [
        EXPRESS,
        "47",
        "CCG006",
        "medium",
        "moderate",
        "Pull request matrix has 18 combinations and no path filter",
    ]
