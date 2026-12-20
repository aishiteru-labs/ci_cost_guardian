"""Defence in depth for CLI output containing user-controlled YAML or provider messages."""

import os
import re

_TOKEN = re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,})")


def redact(value: str) -> str:
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "CCG_CLIENT_SECRET", "CCG_VAULT_TOKEN"):
        secret = os.environ.get(name)
        if secret and len(secret) >= 6:
            value = value.replace(secret, "[REDACTED]")
    return _TOKEN.sub("[REDACTED]", value)
