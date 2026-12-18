import json

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.rules.installs import installers


@pytest.mark.parametrize(
    "script",
    [
        "npm ci",
        "pnpm install --frozen-lockfile",
        "yarn install --immutable",
        "npm install -g tool",
        "npm install ./tool",
        "npm i @org/tool@1",
        "# npm install",
        "echo 'yarn install'",
        "cat <<EOF\nnpm install\nEOF",
        "printf 'notes\nnpm install\n'",
        "yarn install --frozen-lockfile",
    ],
)
def test_install_negative(script):
    assert not list(installers(script))


@pytest.mark.parametrize(
    "script",
    [
        "npm install",
        "npm install --ignore-scripts",
        "pnpm install",
        "yarn install",
        "cd foo && npm i",
        "echo ok # note\nnpm install",
        "npm install # no flag",
    ],
)
def test_install_positive(script):
    assert list(installers(script))


def test_install_evidence(tmp_path, capsys):
    path = tmp_path / "ci.yml"
    path.write_text("""jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - name: Install
        run: |
          echo hello
          pnpm install
""")
    (f,) = analyze_path(path).findings
    assert (f.rule_id, f.change_risk, f.line_number) == ("CCG009", "safe", 7)
    assert f.validation_steps and f.evidence_bundle.assumptions
    assert f.evidence_bundle.locations[0].snippet == "\n".join(path.read_text().splitlines()[6:])
    for lang, word in (("en", "explicitly enforce"), ("pt-BR", "exigência explícita")):
        assert main([str(path), "--lang", lang, "-v"]) == 0
        out = capsys.readouterr().out
        assert word in out and "--frozen-lockfile" in out


def test_circle_separate(tmp_path, capsys):
    path = tmp_path / ".circleci/config.yml"
    path.parent.mkdir()
    path.write_text("""version: 2.1
setup: true
orbs:
  node: circleci/node@volatile
  fixed: circleci/python@2.1.1
jobs:
  build:
    docker: [{image: node}]
    steps:
      - run: npm install
      - run:
          command: npm run build
  test:
    steps:
      - run: npm ci
      - restore_cache: {key: deps}
""")
    (tmp_path / ".gitlab-ci.yml").write_text(
        "test: {script: npm ci, timeout: 10m, interruptible: true}"
    )
    report = analyze_path(tmp_path)
    assert report.workflows_scanned == 2 and not report.errors
    assert {f.rule_id for f in report.findings} == {
        "CI001",
        "CI002",
        "CI003",
        "CI004",
        "CI005",
        "CCG009",
    }
    assert all(f.file_path == str(path) and f.evidence_bundle.assumptions for f in report.findings)
    assert main([str(tmp_path), "--format", "sarif"]) == 0
    run = json.loads(capsys.readouterr().out)["runs"][0]
    assert all(
        item["shortDescription"]["text"] != item["id"] for item in run["tool"]["driver"]["rules"]
    )
    assert len(run["results"]) == 6
    path.write_text("""version: 2.1
orbs: {node: circleci/node@5.1.0}
jobs:
  build:
    resource_class: medium
    docker: [{image: node}]
    steps:
      - run: npm ci
      - run: {command: npm run build, no_output_timeout: 20m}
      - save_cache: {key: deps}
""")
    assert not analyze_path(tmp_path).findings
