# Security Policy

## Scope

Static scans, demos and patch previews work offline. They never run workflow commands. Treat workflow snippets and local exports as private. Do not commit backups, snapshots or databases. The default backup and history directory is ignored by this checkout.

## Local writes

Use a trusted POSIX checkout with exclusive access. Review every diff. Disable concurrent editors or jobs during writes. The editor rejects traversal and symlinks, checks bytes before replacement and prepares backups first. It uses an advisory lock and atomic replacement per file. Other programs can ignore locks. A crash or concurrent writer can still interrupt a batch. Inspect the manifest and backups before recovery. Original permissions are preserved for ordinary files. Extended attributes and ACLs may change.

The protected-workflow filter is conservative and checks literal configuration and common release markers. External scripts can hide side effects. Never grant blanket consent to an untrusted repository. The Action and dashboard have no apply or rollback endpoint.

## Credentials and financial data

Only explicit CLI usage collection reaches GitHub. The optional [server](docs/online.md) uses OAuth state, PKCE, a numeric owner allowlist, secure cookies, origin checks, short session lifetimes and Vault Transit encryption. Keep credentials in the server secret manager. Access tokens exist briefly in process memory during use. Disable HTTP debug traces, access logs containing queries, core dumps and request body recording. Restrict SQLite, financial exports, backups and job summaries. The dashboard stores amounts separately from encrypted credentials. Use a separate database per owner.

Do not put tokens in workflow literals, file names or CLI arguments. Redaction of known credential formats is a secondary safeguard, not a general-purpose secret scanner. A missing estimate, incomplete Billing response or stale result must never be treated as evidence of zero cost.

## Reporting a Vulnerability

If you discover a security issue (such as unsafe YAML parsing, path traversal, or command injection), please report it privately to the maintainers via GitHub Security Advisories instead of opening a public issue.
