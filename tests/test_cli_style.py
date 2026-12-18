"""CLI output contracts for people, pipes and automation."""

import sys

import pytest

from ci_cost_guardian import __version__
from ci_cost_guardian.cli import main

EXPRESS = "benchmarks/workflows/expressjs__express/.github/workflows/ci.yml"


def test_interactive_summary(monkeypatch, capsys):
    for key in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "GITEA_ACTIONS", "FORGEJO_ACTIONS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("COLUMNS", "80")
    assert main(["--lang", "pt-BR", EXPRESS, "--no-color"]) == 0
    summary = capsys.readouterr().out
    assert "Outros achados (6)" in summary
    assert summary.count("CCG003") == 3 and "CCG007" in summary
    assert "jobs.lint" in summary and "jobs.coverage" in summary
    assert max(map(len, summary.splitlines())) <= 80
    assert main(["--lang", "pt-BR", EXPRESS, "-v", "--no-color"]) == 0
    detail = capsys.readouterr().out
    assert detail.count("Sugestão") == 7 and "Premissas" in detail
    assert len(summary) < len(detail) / 2


def test_pipe_records_and_verbose(capsys):
    assert main(["--lang", "pt-BR", EXPRESS]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 8
    assert "somente leitura" in lines[0]
    assert all(line.startswith(EXPRESS + ":") for line in lines[1:])
    assert main(["--lang", "pt-BR", EXPRESS, "--verbose"]) == 0
    assert capsys.readouterr().out.count("Evidência") == 7


def test_plain_tsv_has_no_header_or_ansi(capsys):
    assert main(["--lang", "pt-BR", EXPRESS, "--plain", "--fail-on", "medium"]) == 1
    out, err = capsys.readouterr()
    assert not err and "\x1b" not in out
    rows = [line.split("\t") for line in out.splitlines()]
    assert sum("\tCCG009\t" in line for line in out.splitlines()) == 2
    assert len(rows) == 7 and all(len(row) == 6 for row in rows)
    assert rows[0][:5] == [EXPRESS, "47", "CCG006", "medium", "moderate"]


def test_empty_and_invalid_inputs(tmp_path, capsys):
    assert main(["--lang", "pt-BR", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Nenhum workflow encontrado" in out and "OK" not in out
    assert main([str(tmp_path), "--plain"]) == 0
    assert capsys.readouterr() == ("", "")
    path = tmp_path / "bad.yml"
    path.write_text("on: [", encoding="utf-8")
    assert main([str(path), "--plain"]) == 0
    out, err = capsys.readouterr()
    assert not out and "bad.yml" in err


@pytest.mark.parametrize(
    "args",
    [
        ["--plain", "--format", "json"],
        ["--plain", "--with-usage"],
        ["--plain", "-v"],
        ["--format", "sarif", "--verbose"],
    ],
)
def test_format_conflicts(args, capsys):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert not out and err


@pytest.mark.parametrize(
    "option,expected",
    [
        ("--version", __version__),
        ("--help", "ci-cost-guardian . --format json | python3 -m json.tool"),
    ],
)
def test_discovery(option, expected, capsys):
    with pytest.raises(SystemExit) as exc:
        main([option])
    assert exc.value.code == 0
    assert expected in capsys.readouterr().out
