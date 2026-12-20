"""Review, commit and reverse an allowlisted batch of local CI edits."""

import difflib
import json
import os
import re
import secrets
import sys
import time
from hashlib import sha256
from pathlib import Path

import yaml

from .i18n import tr
from .parser import parse_workflow_text
from .patches import format_patches
from .redaction import redact
from .safe_files import LocalError, directory, read, relative, workspace, write

# Skip even a safe timeout in a file with publication or privileged responsibilities.
SENSITIVE = re.compile(
    r"release|deploy|publish|publica[çc]|pypi|twine|id[-_]token|environment\s*:|production|"
    r"rollout|delivery|ghcr[.]io|npm +publish|semantic-release|upload-packages|push\s*:\s*true|docker\s+push|"
    r"kubectl|terraform|helm\s+upgrade|workflow_call|workflow_run|pull_request_target|"
    r"\btags(?:-ignore)?\s*:|\bsecrets\b|:\s*write\b|\b(?:cd|prod|staging)\b",
    re.IGNORECASE,
)


def _values(node):
    """Inspect decoded values too, including escaped YAML permission names."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _values(value)
    else:
        yield node


def _eligible(name, text):
    path = relative(name)
    if name != path.as_posix():
        return False
    if (
        path.suffix.lower() not in (".yml", ".yaml")
        or (
            len(path.parts) != 1
            and path.parent.as_posix()
            not in {".github/workflows", ".forgejo/workflows", ".gitea/workflows"}
        )
        or path.name == ".gitlab-ci.yml"
    ):
        return False
    if redact(text + name) != text + name:
        return False

    if any(
        isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken))
        for token in yaml.scan(text, Loader=yaml.SafeLoader)
    ):
        return False
    wf = parse_workflow_text(text, name)
    if not wf.triggers or not set(wf.triggers).issubset({"pull_request", "push", "schedule"}):
        return False
    if any(str(v).lower() in {"write", "write-all"} for v in _values(wf.raw)):
        return False
    return (
        not SENSITIVE.search(name + "\n" + text + "\n" + str(wf.raw))
        and not any(j.uses or j.environment is not None for j in wf.jobs.values())
        and bool(wf.jobs)
    )


def _plan(args, report, sources):
    rules = set(args.rules.split(",")) if args.rules else {"CCG001", "CCG003", "CCG004"}
    if args.rules == "" or not rules <= {"CCG001", "CCG003", "CCG004"}:
        raise LocalError(tr("Unsupported rule selection.", "Seleção de regras inválida."))
    allowed = set()
    verified = set()
    root = workspace(args.target)
    for file, (_, text) in sources.items():
        name = Path(file).absolute().relative_to(root).as_posix()
        if _eligible(name, text):
            allowed.add(file)
            verified.add(name)
        else:
            print(
                tr(
                    "Protected or unsupported workflow skipped.",
                    "Workflow protegido ou incompatível ignorado.",
                ),
                file=sys.stderr,
            )
    selected = [f for f in report.findings if f.file_path in allowed and f.rule_id in rules]
    if any(f.rule_id == "CCG001" for f in selected):
        print(
            tr(
                "CCG001 preview only. Cancellation is disabled.",
                "CCG001 só para revisão. Cancelamento desativado.",
            ),
            file=sys.stderr,
        )
    plans = {}
    _, warnings = format_patches(
        args.target, sources, [f for f in selected if f.rule_id != "CCG001"], plans=plans
    )
    for warning in warnings:
        print(redact(warning), file=sys.stderr)
    if not set(plans).issubset(verified):
        raise ValueError("Unverified target")
    return plans


def _hash(text):
    return sha256(text.encode()).hexdigest()


def _restore(root, base):
    """Recompute permitted insertions from snapshots. Never trust manifest destinations."""
    from tempfile import TemporaryDirectory

    from .engine import analyze_path

    with directory(root, base) as fd:
        batches = sorted(
            (n for n in os.listdir(fd) if re.fullmatch(r"\d{19}-[0-9a-f]{16}", n)), reverse=True
        )
    for batch in batches:
        folder = base / batch
        with directory(root, folder) as fd:
            names = os.listdir(fd)
            if "rollback.json" in names or "manifest.json" not in names:
                continue
            meta = json.loads(read(fd, "manifest.json")[0])
            plans = {}
            with TemporaryDirectory() as tmp:
                for i, record in enumerate(meta):
                    name = record["path"]
                    original = read(fd, f"{i}.bak")[0].decode()
                    if not _eligible(name, original) or _hash(original) != record["before"]:
                        raise ValueError("Invalid backup")
                    dst = Path(tmp) / relative(name)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(original.encode())
                    buf = {}
                    scan = analyze_path(dst, sources=buf)
                    check = {}
                    format_patches(
                        tmp,
                        buf,
                        [
                            f
                            for f in scan.findings
                            if f.rule_id in ("CCG003", "CCG004")
                            and [f.rule_id, f.location] in record["changes"]
                        ],
                        plans=check,
                    )
                    before, after, changes = check[name]
                    if _hash(after) != record["after"] or name in plans:
                        raise ValueError("Backup mismatch")
                    with directory(root, Path(name).parent) as parent:
                        current = read(parent, Path(name).name)[0].decode()
                    if current == before and "applied.json" not in names:
                        continue
                    if current != after:
                        raise LocalError(tr("Rollback conflict.", "Conflito ao desfazer."))
                    plans[name] = (after, before, changes)
            if plans:
                return folder, plans
    raise LocalError(tr("No pending backup.", "Nenhum backup pendente."))


def _diff(plans):
    lines = []
    for name, (old, new, _) in plans.items():
        for line in difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), "a/" + name, "b/" + name
        ):
            lines.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(lines)


def _identity(st):
    return st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns


def _commit(root, folder, plans, rollback, identities):
    """Durably prepare all preimages before replacing the first original."""
    records = []
    for name, (old, new, changes) in plans.items():
        p = Path(name)
        with directory(root, p.parent) as fd:
            buf, st = read(fd, p.name)
        if buf != old.encode() or _identity(st) != identities[name]:
            raise LocalError(
                tr("Workflow changed after analysis.", "Workflow mudou após a análise.")
            )
        records.append(
            {
                "path": name,
                "before": _hash(old),
                "after": _hash(new),
                "mode": st.st_mode & 0o777,
                "changes": changes,
            }
        )
    with directory(root, folder, create=not rollback) as backup:
        if not rollback:
            for i, (old, _, _) in enumerate(plans.values()):
                write(backup, f"{i}.bak", old.encode())
            write(backup, "manifest.json", json.dumps(records).encode())
        applied = []
        try:
            for rec in records:
                p = Path(rec["path"])
                old, new, _ = plans[rec["path"]]
                with directory(root, p.parent) as fd:
                    write(fd, p.name, new.encode(), expected=old.encode(), mode=rec["mode"])
                applied.append(rec)
            entry = {
                "event": "rollback" if rollback else "apply",
                "timestamp_ns": time.time_ns(),
                "files": records,
            }
            write(
                backup, "rollback.json" if rollback else "applied.json", json.dumps(entry).encode()
            )
            return dict(entry, backup=folder.as_posix())
        except BaseException:
            for rec in reversed(applied):
                p = Path(rec["path"])
                old, new, _ = plans[rec["path"]]
                with directory(root, p.parent) as fd:
                    write(fd, p.name, old.encode(), expected=new.encode(), mode=rec["mode"])
            raise


def execute(args, report, sources):
    """Print preview before consent. Lock the workspace for final checks and commit."""
    root = workspace(args.target)
    if report.errors:
        raise LocalError(tr("Invalid YAML. No changes.", "YAML inválido. Nenhuma alteração."))
    if root.name == "workflows" and root.parent.name in {".github", ".gitea", ".forgejo"}:
        raise LocalError(tr("Use repository root.", "Use a raiz do repositório."))
    for forge in (".github", ".gitea", ".forgejo"):
        path = root / forge / "workflows"
        if (
            path.parent.is_symlink()
            or path.is_symlink()
            or (path.is_dir() and any(p.is_symlink() for p in path.iterdir()))
        ):
            raise LocalError(tr("Symlink rejected.", "Link simbólico rejeitado."))
    if any(p.is_symlink() and p.suffix in (".yaml", ".yml") for p in root.iterdir()):
        raise ValueError("Symlink rejected")
    base = Path(args.backup_dir or ".ci-cost-guardian/backups")
    base = relative(base.relative_to(root) if base.is_absolute() else base)
    if redact(str(base)) != str(base) or base.parts[0] in {
        ".github",
        ".forgejo",
        ".gitea",
        ".circleci",
    }:
        raise ValueError("Invalid backup path")
    if args.rollback:
        folder, plans = _restore(root, base)
    else:
        folder = base / f"{time.time_ns()}-{secrets.token_hex(8)}"
        plans = _plan(args, report, sources)
    if not plans:
        return {"event": "unchanged", "files": [], "backup": None}
    if any(len(new.encode()) > 2 * 1024 * 1024 for _, new, _ in plans.values()):
        raise ValueError("File too large")
    identities = {}
    for name in plans:
        p = Path(name)
        with directory(root, p.parent) as fd:
            identities[name] = _identity(os.stat(p.name, dir_fd=fd, follow_symlinks=False))
    print(_diff(plans), file=sys.stderr, flush=True, end="")
    if not args.yes:
        print(
            tr("Type yes to confirm: ", "Digite sim para confirmar: "),
            end="",
            file=sys.stderr,
            flush=True,
        )
        if input().strip().casefold() not in ("yes", "sim"):
            raise LocalError(tr("Cancelled. No changes.", "Cancelado. Nenhuma alteração."))
    with directory(root) as fd:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _commit(root, folder, plans, args.rollback, identities)
