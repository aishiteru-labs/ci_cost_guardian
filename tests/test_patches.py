import re

import pytest

from ci_cost_guardian.cli import main
from ci_cost_guardian.parser import parse_workflow_text


def apply_patch(source, patch):
    original = source.splitlines(keepends=True)
    new = []
    pos = 0
    for line in patch.splitlines(keepends=True)[2:]:
        if line.startswith("@@"):
            start = int(re.match(r"@@ -(\d+)", line)[1]) - 1
            new.extend(original[pos:start])
            pos = start
        else:
            if line[0] in " -":
                assert original[pos] == line[1:]
                pos += 1
            if line[0] in " +":
                new.append(line[1:])
    return "".join(new + original[pos:])


@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_patch_in_memory(tmp_path, capsys, nl):
    p = tmp_path / ".github/workflows/test.yml"
    p.parent.mkdir(parents=True)
    source = """on: pull_request
jobs:
    check:
        runs-on: ubuntu-latest  # keep
        steps:
            - uses: actions/upload-artifact@v4
              with:
                  path: "out"
            - uses: actions/upload-artifact@v4
""".replace("\n", nl)
    p.write_bytes(source.encode())
    stat = p.stat()
    assert main([str(tmp_path), "--patch"]) == 0
    diff, err = capsys.readouterr()
    assert not err and diff.startswith(
        "--- a/.github/workflows/test.yml\n+++ b/.github/workflows/test.yml\n@@"
    )
    result = apply_patch(source, diff)
    wf = parse_workflow_text(result)
    assert wf.concurrency.cancel_in_progress is True
    assert wf.jobs["check"].timeout_minutes == 60
    assert all(step.with_args["retention-days"] == 7 for step in wf.jobs["check"].steps)
    assert 'path: "out"' in result and "# keep" in result
    assert p.read_bytes() == source.encode() and p.stat().st_mtime_ns == stat.st_mtime_ns
    assert list(p.parent.iterdir()) == [p]


@pytest.mark.parametrize("job", ["{runs-on: ubuntu-latest}", "&a\n    runs-on: ubuntu-latest"])
def test_patch_skip(tmp_path, capsys, job):
    path = tmp_path / "ci.yml"
    path.write_text("on: [push, pull_request]\njobs:\n  test: " + job + "\n")
    assert main([str(path), "--patch", "--lang", "pt-BR"]) == 0
    out, err = capsys.readouterr()
    assert not out and "Ignorado" in err


def test_no_final_newline_and_mixed_trigger(tmp_path, capsys):
    p = tmp_path / "ci.yml"
    p.write_text("on: [push, pull_request]\njobs:\n  build:\n    runs-on: ubuntu-latest")
    assert main([str(p), "--patch"]) == 0
    diff, err = capsys.readouterr()
    assert "+    timeout-minutes: 60" in diff and "\\ No newline at end of file" in diff
    assert "+concurrency" not in diff and "mixed triggers" in err
