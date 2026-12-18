"""Testes de integração do motor e da interface CLI."""

import json
from pathlib import Path

from ci_cost_guardian.cli import main
from ci_cost_guardian.engine import analyze_path


def test_engine_descobre_workflows_isola_erros_e_nao_modifica_arquivos(tmp_path: Path) -> None:
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)

    valid_content = (
        "on: pull_request\n"
        "jobs:\n"
        "  lint:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - run: echo lint\n"
    )
    valid_file = wf_dir / "ci.yml"
    valid_file.write_text(valid_content, encoding="utf-8")

    broken_file = wf_dir / "broken.yaml"
    broken_file.write_text("jobs:\n  bad: [", encoding="utf-8")

    report = analyze_path(tmp_path)

    assert report.workflows_scanned == 1
    assert len(report.errors) == 1
    assert len(report.findings) == 2  # CCG001 (sem concurrency) + CCG003 (sem timeout-minutes)
    # Garantia estrita de modo somente leitura
    assert valid_file.read_text(encoding="utf-8") == valid_content


def test_cli_json_e_fail_on(tmp_path: Path, capsys) -> None:
    wf_file = tmp_path / "pr.yml"
    wf_file.write_text(
        "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n",
        encoding="utf-8",
    )

    exit_ok = main([str(wf_file), "--format", "json", "--fail-on", "none"])
    assert exit_ok == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["workflows_scanned"] == 1
    assert data["summary"]["total_findings"] == 2
    assert "disclaimer" in data

    exit_fail = main([str(wf_file), "--fail-on", "medium"])
    assert exit_fail == 1


def test_cli_caminho_inexistente(capsys) -> None:
    exit_code = main(["--lang", "pt-BR", "/caminho/que/nao/existe/12345"])
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "Erro:" in captured.err
