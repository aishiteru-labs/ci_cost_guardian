import runpy
import sys

import pytest

from ci_cost_guardian import __version__


def test_package_entrypoint_prints_version(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ci_cost_guardian", "--version"])
    with pytest.raises(SystemExit) as result:
        runpy.run_module("ci_cost_guardian", run_name="__main__")
    assert result.value.code == 0
    assert capsys.readouterr().out == f"ci-cost-guardian {__version__}\n"
