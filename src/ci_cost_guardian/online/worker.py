"""Single-process collection worker. Only read endpoints are used on GitHub."""

import json
import re
import time
from base64 import b64decode
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from ..cli import _collect, _validate, build_parser
from ..engine import analyze_path
from ..forecast import build_forecast
from ..ledger import snapshot
from ..providers.github import GitHubActionsProvider
from ..providers.github.client import identifier
from ..redaction import redact
from ..reporter import _to_json_compatible
from . import database
from .auth import unseal


def repository(name):
    owner, repo = name.split("/")
    return identifier(owner) + "/" + identifier(repo)


def scan(client, repo):
    """Read pinned, bounded Git blobs only. Do not check out a working tree."""
    base = "/repos/" + repo
    tree, _ = client.get(base + "/git/trees/HEAD", {"recursive": "1"})
    if tree.get("truncated"):
        raise ValueError
    count = 0
    size = 0
    with TemporaryDirectory() as root:
        # Empty workflows directory prevents a top-level YAML fallback.
        (Path(root) / ".github/workflows").mkdir(parents=True)
        for item in tree["tree"]:
            path = item["path"]
            if not re.fullmatch(
                r"(?:\.(?:github|forgejo|gitea)/workflows/[^/\\\x00-\x1f]+\.ya?ml|\.circleci/config\.yml|\.gitlab-ci\.yml)",
                path,
                re.IGNORECASE,
            ):
                continue
            if item["mode"] not in ("100644", "100755") or not re.fullmatch(
                "[0-9a-f]{40}", item["sha"]
            ):
                raise ValueError
            count += 1
            size += item["size"]
            if count > 100 or size > 16 * 1024 * 1024 or item["size"] > 2 * 1024 * 1024:
                raise ValueError
            blob, _ = client.get(base + "/git/blobs/" + item["sha"], {})
            raw = b64decode(blob["content"].replace("\n", ""), validate=True)
            if len(raw) != item["size"]:
                raise ValueError
            file = Path(root) / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(raw)
        report = analyze_path(root, repository=repo)
        return {
            "revision": tree["sha"],
            "workflows": report.workflows_scanned,
            "findings": dict(Counter(f.rule_id for f in report.findings)),
            "errors": len(report.errors),
        }


def collect(repo, cipher):
    repo = repository(repo)
    token = unseal(cipher)
    if not token:
        raise PermissionError
    provider = GitHubActionsProvider(token)
    meta, _ = provider.client.get("/repos/" + repo, {})
    if meta["full_name"].casefold() != repo.casefold() or type(meta["private"]) is not bool:
        raise PermissionError
    flags = [".", "--with-usage", "--forecast-days", "30", "--repo", repo]
    if not meta["private"] and meta.get("visibility", "public") == "public":
        flags.append("--public")
    args = build_parser().parse_args(flags)
    _validate(args)
    args.auth_source = "explicit"
    args.billing_denied = False
    costs = _collect(args, provider)
    forecast = build_forecast(costs, 30, billing_denied=args.billing_denied)
    doc = snapshot(args, costs, forecast)
    try:
        doc["analysis"] = scan(provider.client, repo)
    except Exception:  # noqa: BLE001 - isolate each remote task without logging response details
        doc["analysis"] = {"status": "UNAVAILABLE"}
    output = _to_json_compatible(doc)

    serialized = json.dumps(output)
    if token in serialized or cipher in serialized or serialized != redact(serialized):
        raise PermissionError
    return output


def run_one():
    job = database.claim()
    if not job:
        return False
    try:
        result = collect(job["repo"], job["cipher"])
    except Exception:  # noqa: BLE001 - isolate each remote task without logging response details
        # No responses, secrets, tracebacks or request objects in the queue.
        result = None
    database.finish(job, result)
    return True


def main():
    while True:
        if not run_one():
            time.sleep(3)


if __name__ == "__main__":
    main()
