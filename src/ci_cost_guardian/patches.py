"""Produce reviewable insertion-only patches from a parsed, immutable source snapshot."""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from .i18n import tr
from .models import Finding, Workflow
from .parser import WorkflowParseError, parse_workflow_text

_GROUP = "${{ github.workflow }}-${{ github.event.pull_request.number }}"
_SUPPORTED = {"CCG001", "CCG003", "CCG004"}


def _fields(node: yaml.Node) -> dict[str, tuple[yaml.Node, yaml.Node]]:
    """Map only simple block keys. Never reserialize existing YAML."""
    if not isinstance(node, yaml.MappingNode) or node.flow_style:
        raise ValueError
    return {k.value: (k, v) for k, v in node.value if isinstance(k, yaml.ScalarNode)}


def _insert(
    f: Finding, root: yaml.Node, wf: Workflow, expected: dict[Any, Any]
) -> tuple[int, list[str]]:
    """Return insertion position and exact lines, recording the expected semantic change."""
    fields = _fields(root)
    jobs = _fields(fields["jobs"][1])
    if f.rule_id == "CCG001":
        if (
            set(wf.triggers) != {"pull_request"}
            or "concurrency" in fields
            or not jobs
            or any(
                j.is_reusable_call
                or "concurrency" in j.raw
                or j.environment is not None
                or not j.runs_on
                for j in wf.jobs.values()
            )
            or len(wf.jobs) != len(jobs)
        ):
            raise ValueError
        key = fields["jobs"][0]
        indent = " " * key.start_mark.column
        width = next(iter(jobs.values()))[0].start_mark.column - key.start_mark.column
        expected["concurrency"] = {"group": _GROUP, "cancel-in-progress": True}
        return key.start_mark.line, [
            indent + "concurrency:",
            indent + " " * width + "group: " + _GROUP,
            indent + " " * width + "cancel-in-progress: true",
        ]
    if f.rule_id == "CCG003":
        name = f.location.removeprefix("jobs.")
        job = wf.jobs[name]
        if not job.runs_on or "timeout-minutes" in job.raw or job.uses:
            raise ValueError
        first = next(iter(_fields(jobs[name][1]).values()))[0]
        expected["jobs"][name]["timeout-minutes"] = 60
        return first.start_mark.line, [" " * first.start_mark.column + "timeout-minutes: 60"]
    for name, job in wf.jobs.items():
        for i, step in enumerate(job.steps):
            if step.line_number != f.line_number or not (step.uses or "").lower().startswith(
                "actions/upload-artifact@"
            ):
                continue
            if "retention-days" in step.with_args:
                raise ValueError
            steps = _fields(jobs[name][1])["steps"][1]
            if not isinstance(steps, yaml.SequenceNode) or steps.flow_style:
                raise ValueError
            node = _fields(steps.value[i])
            raw = expected["jobs"][name]["steps"][i]
            if "with" in node:
                first = next(iter(_fields(node["with"][1]).values()))[0]
                raw["with"]["retention-days"] = 7
                return first.start_mark.line, [" " * first.start_mark.column + "retention-days: 7"]
            key, value = node["uses"]
            if key.start_mark.line != value.end_mark.line:
                raise ValueError
            col = key.start_mark.column
            width = col - steps.start_mark.column
            raw["with"] = {"retention-days": 7}
            return key.start_mark.line + 1, [
                " " * col + "with:",
                " " * (col + width) + "retention-days: 7",
            ]
    raise ValueError


def _path(path: Path, target: Path, demo: bool) -> str:
    """Keep patch paths local even when passed an absolute input."""
    if demo:
        return "demo_express_ci.yml"
    base = target if target.is_dir() else target.parent
    if base.name == "workflows" and base.parent.name in {".github", ".forgejo", ".gitea"}:
        base = base.parent.parent
    name = path.resolve().relative_to(base.resolve()).as_posix()
    if re.search(r"[\x00-\x1f\\\x7f]", name):
        raise ValueError
    return name


def format_patches(
    target: str,
    sources: dict[str, tuple[Workflow, str]],
    findings: list[Finding],
    demo: bool = False,
    *,
    plans: dict | None = None,
) -> tuple[str, list[str]]:
    """Build unified diffs and separate human diagnostics. No filesystem writes."""
    messages = []
    patches = []
    grouped = defaultdict(list)
    for f in findings:
        if f.change_risk != "safe" or f.rule_id not in _SUPPORTED or f.file_path not in sources:
            messages.append(
                f"{f.rule_id} — "
                + tr("Skipped. No safe automatic edit.", "Ignorado. Sem edição automática segura.")
            )
        else:
            grouped[f.file_path].append(f)
    for filename, items in grouped.items():
        wf, source = sources[filename]
        skip = tr(
            "Skipped ambiguous YAML, existing settings or mixed triggers.",
            "Ignorado por YAML ambíguo, configuração existente ou gatilhos mistos.",
        )
        try:
            name = _path(Path(filename), Path(target), demo)
            if "\x1b" in source or any(
                isinstance(t, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken))
                for t in yaml.scan(source, Loader=yaml.SafeLoader)
            ):
                raise ValueError
            root = yaml.compose(source, Loader=yaml.SafeLoader)
            expected = deepcopy(wf.raw)
            edits = {}
            applied = []
            for f in items:
                try:
                    index, lines = _insert(f, root, wf, expected)
                    edits.setdefault(index, []).extend(lines)
                    applied.append((f.rule_id, f.location))
                except (ValueError, KeyError, TypeError, IndexError, StopIteration):
                    messages.append(f"{f.rule_id} {name!r} — {skip}")
            if not edits:
                continue
            original = source.splitlines(keepends=True)
            changed = original.copy()
            ending = "\r\n" if "\r\n" in source else "\n"
            for index, lines in sorted(edits.items(), reverse=True):
                changed[index:index] = [line + ending for line in lines]
            # Keep the original newline policy even when appending a mapping.
            if not source.endswith("\n") and len(original) in edits:
                changed[-len(edits[len(original)]) - 1] += ending
                changed[-1] = changed[-1].removesuffix(ending)
            if parse_workflow_text("".join(changed), filename).raw != expected:
                raise ValueError
            if plans is not None:
                plans[name] = (source, "".join(changed), applied)
            for line in difflib.unified_diff(original, changed, "a/" + name, "b/" + name):
                patches.append(
                    line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                )
        except (ValueError, WorkflowParseError, yaml.YAMLError, RecursionError):
            messages.append(f"{filename!r} — {skip}")
    return "".join(patches), messages
