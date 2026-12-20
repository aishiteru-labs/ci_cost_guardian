"""Exercise real filesystem transactions on disposable workspaces."""

import json

import pytest
import yaml

from ci_cost_guardian import changes
from ci_cost_guardian.cli import main

SOURCE = """on: pull_request
jobs:
  check:
    runs-on: ubuntu-latest # preserve
    steps:
      - run: echo hello
      - uses: actions/upload-artifact@v4
        with:
          path: out
"""


@pytest.fixture()
def workflow(tmp_path):
    f = tmp_path / ".github/workflows/ci.yml"
    f.parent.mkdir(parents=True)
    f.write_bytes(SOURCE.replace("\n", "\r\n").encode())
    return f


def test_edit_review_and_restore(workflow, tmp_path, capsys, monkeypatch):
    original = workflow.read_bytes()

    def answer():
        assert "+++ b/.github/workflows/ci.yml" in capsys.readouterr().err
        assert workflow.read_bytes() == original
        return "yes"

    monkeypatch.setattr("builtins.input", answer)
    flags = [str(tmp_path), "--backup-dir", "snapshots", "--format", "json"]
    assert main([*flags, "--apply"]) == 0
    data = json.loads(capsys.readouterr().out)["changes"]
    assert data["event"] == "apply"
    folder = tmp_path / data["backup"]
    assert (folder / "0.bak").read_bytes() == original
    log = json.loads((folder / "applied.json").read_text())
    assert {x[0] for x in log["files"][0]["changes"]} == {"CCG003", "CCG004"}
    assert "run:" not in json.dumps(log)
    new = workflow.read_bytes()
    assert b"# preserve\r\n" in new
    assert b"cancel-in-progress" not in new
    assert yaml.safe_load(new)["jobs"]["check"]["timeout-minutes"] == 60
    assert main([*flags, "--rollback", "--yes"]) == 0
    assert workflow.read_bytes() == original and (folder / "rollback.json").is_file()


def test_refuse_and_cancel(workflow, tmp_path, monkeypatch):
    before = workflow.read_bytes()
    monkeypatch.setattr("builtins.input", lambda: "n")
    assert main([str(tmp_path), "--apply"]) == 2
    assert workflow.read_bytes() == before and not (tmp_path / ".ci-cost-guardian").exists()


def test_noninteractive_missing_input(workflow, tmp_path):
    assert main([str(tmp_path), "--apply"]) == 2
    assert not (tmp_path / ".ci-cost-guardian").exists()


def test_filter_and_conflict(workflow, tmp_path):
    assert main([str(tmp_path), "--apply", "--rules", "CCG001,CCG003", "--yes"]) == 0
    assert (
        "timeout-minutes" in workflow.read_text() and "retention-days" not in workflow.read_text()
    )
    workflow.write_text(SOURCE + "# newer\n")
    assert main([str(tmp_path), "--rollback", "--yes"]) == 2
    assert workflow.read_text() == SOURCE + "# newer\n"


def test_concurrent_editor(workflow, tmp_path, monkeypatch):
    def answer():
        workflow.write_text(SOURCE + "# concurrent\n")
        return "sim"

    monkeypatch.setattr("builtins.input", answer)
    assert main([str(tmp_path), "--apply", "--lang", "pt-BR"]) == 2
    assert workflow.read_text().endswith("# concurrent\n")


@pytest.mark.parametrize("name", ["release.yml", "prod-deploy.yml", "publish.yaml", "pypi.yml"])
def test_sensitive(workflow, tmp_path, name):
    f = workflow.rename(workflow.with_name(name))
    before = f.read_bytes()
    assert main([str(tmp_path), "--apply", "--yes"]) == 0
    assert f.read_bytes() == before


@pytest.mark.parametrize(
    "text",
    [
        "environment: production",
        "permissions: {id-token: write}",
        "name: Deploy",
        "name: Trusted Publishing",
    ],
)
def test_sensitive_content(workflow, tmp_path, text):
    workflow.write_text(text + "\n" + SOURCE)
    assert main([str(tmp_path), "--apply", "--yes"]) == 0
    assert "timeout-minutes" not in workflow.read_text()


def test_malformed_blocks_batch(workflow, tmp_path):
    workflow.with_name("bad.yml").write_text("jobs: [")
    assert main([str(tmp_path), "--apply", "--yes"]) == 2
    assert "timeout-minutes" not in workflow.read_text()


def test_no_shell(workflow, tmp_path):
    target = tmp_path / "unwanted"
    workflow.write_text(SOURCE.replace("echo hello", f"echo $(touch {target})"))
    assert main([str(tmp_path), "--apply", "--yes"]) == 0
    assert "$(touch" in workflow.read_text() and not target.exists()
    assert main([str(tmp_path), "--apply", "--yes", "--rules", f"CCG003; touch {target}"]) == 2
    assert not target.exists()


def test_symlink_file(workflow, tmp_path):
    dest = workflow.rename(tmp_path / "elsewhere")
    workflow.symlink_to(dest)
    assert main([str(tmp_path), "--apply", "--yes"]) == 2
    assert workflow.is_symlink() and "timeout-minutes" not in dest.read_text()


@pytest.mark.parametrize("folder", ["../traversal", "symlink", "/absolute/path", ".git/hooks"])
def test_backup_escape(workflow, tmp_path, folder):
    (tmp_path / "symlink").symlink_to(tmp_path.parent, target_is_directory=True)
    assert main([str(tmp_path), "--apply", "--yes", "--backup-dir", folder]) == 2
    assert "timeout-minutes" not in workflow.read_text()


def test_rollback_checks_manifest(workflow, tmp_path):
    assert main([str(tmp_path), "--apply", "--yes"]) == 0
    manifest = next(tmp_path.rglob("manifest.json"))
    data = json.loads(manifest.read_bytes())
    data[0]["path"] = "../../outside.yml"
    manifest.write_text(json.dumps(data))
    assert main([str(tmp_path), "--rollback", "--yes"]) == 2
    assert "timeout-minutes" in workflow.read_text()


def test_mid_batch_failure(workflow, tmp_path, monkeypatch):
    orig = workflow.read_bytes()
    second = workflow.with_name("second.yml")
    second.write_bytes(orig)
    write = changes.write

    def flaky(fd, name, *a, **kw):
        if name == "second.yml":
            raise OSError
        write(fd, name, *a, **kw)

    monkeypatch.setattr(changes, "write", flaky)
    assert main([str(tmp_path), "--apply", "--yes"]) == 2
    assert workflow.read_bytes() == second.read_bytes() == orig


def test_hard_link_rejected(workflow, tmp_path):
    twin = tmp_path / "twin"
    twin.hardlink_to(workflow)
    assert main([str(tmp_path), "--apply", "--yes"]) == 2
    assert twin.read_bytes() == workflow.read_bytes()
    assert b"timeout-minutes" not in twin.read_bytes()


def test_token_redaction_and_no_write(workflow, tmp_path, monkeypatch, capsys):
    secret = "sensitive-fixture-only"
    monkeypatch.setenv("GITHUB_TOKEN", secret)
    workflow.write_text(SOURCE.replace("echo hello", "echo " + secret))
    for flags in [
        ["--apply", "--yes"],
        ["--format", "html"],
        ["--format", "json"],
        ["--patch"],
        ["--verbose"],
    ]:
        assert main([str(tmp_path), *flags]) == 0
        captured = capsys.readouterr()
        assert secret not in captured.out + captured.err
    assert not (tmp_path / ".ci-cost-guardian").exists()


def test_identical_replacement_during_consent(workflow, tmp_path, monkeypatch):
    def answer():
        other = workflow.with_suffix(".new")
        other.write_bytes(workflow.read_bytes())
        other.replace(workflow)
        return "yes"

    monkeypatch.setattr("builtins.input", answer)
    assert main([str(tmp_path), "--apply"]) == 2
    assert b"timeout-minutes" not in workflow.read_bytes()
