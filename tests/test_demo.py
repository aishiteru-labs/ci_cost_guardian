from importlib.resources import files
from pathlib import Path

import pytest

from ci_cost_guardian.cli import main


def test_pinned_demo():
    data = files("ci_cost_guardian").joinpath("data/demo_express_ci.yml")
    assert (
        data.read_bytes()
        == Path("benchmarks/workflows/expressjs__express/.github/workflows/ci.yml").read_bytes()
    )


def test_demo_languages(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for flags, expected, absent in [
        (
            [],
            ["read-only", "18 combinations", "Assumptions", "Verify", "Suggestion", "savings"],
            "Sugestão",
        ),
        (
            ["--lang", "pt-BR"],
            ["somente leitura", "18 combinações", "Premissas", "Validar", "Sugestão"],
            "Suggestion",
        ),
        (["--lang", "en"], ["read-only", "Evidence"], "Evidência"),
    ]:
        assert main(["demo", "-v", *flags]) == 0
        out = capsys.readouterr().out
        assert all(word in out for word in expected)
        assert absent not in out
    assert main(["demo", "--plain"]) == 0
    assert "18 combinations" in capsys.readouterr().out.splitlines()[0]
    with pytest.raises(SystemExit) as err:
        main(
            [
                "demo",
                "--with-usage",
                "--repo",
                "a/b",
                "--since",
                "2026-01-01",
                "--until",
                "2026-01-02",
            ]
        )
    assert err.value.code == 2
    assert not list(tmp_path.iterdir())


def test_english_default_costs_and_help(tmp_path, monkeypatch, capsys):
    from decimal import Decimal

    from ci_cost_guardian.cost_models import BilledCost, CostReconciliation

    data = BilledCost("github", "repository", "partial", net_amount=Decimal("7.00"))
    monkeypatch.setattr(
        "ci_cost_guardian.cli._collect", lambda args: CostReconciliation(billed=data)
    )
    assert (
        main(
            [
                str(tmp_path),
                "--with-usage",
                "--repo",
                "a/b",
                "--since",
                "2026-01-01",
                "--until",
                "2026-01-02",
                "--billing-scope",
                "organization",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    for phrase in ["History and costs", "not reported", "net USD 7.00", "does not prove payment"]:
        assert phrase in out
    assert "não informado" not in out
    for flags, title in [([], "Examples"), (["--lang", "pt-BR"], "Exemplos")]:
        with pytest.raises(SystemExit) as exc:
            main(["--help", *flags])
        assert exc.value.code == 0
        assert title in capsys.readouterr().out
