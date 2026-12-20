# CI Cost Guardian 4.0 architecture

1. **CLI** selects a display language and validates the target, output mode and optional GitHub window. The bundled demo reads a pinned Express workflow through package resources.
2. **Discovery and parsing** isolate Actions directories, GitLab and CircleCI. A bounded SafeLoader rejects oversized input, duplicate keys and excessive YAML expansion. It preserves raw lines and node spans for evidence. Repository scans skip symlinks.
3. **Analysis** builds per-forge Actions contexts. Local and contextual rules produce findings, then risk and evidence stages attach supporting detail. GitLab and CircleCI use independent local-job analyzers. All three paths share the CCG009 command recognizer. It tokenizes literal strings and never invokes a shell. Dynamic configuration, external includes and orb contents stay unresolved.
4. **Reports** retain the v1 JSON structure, SARIF 2.1.0 and six-column TSV. HTML escapes data and uses a hash-restricted inline script. Patch mode retains source snapshots only for the current invocation. It validates insertions by comparing reparsed YAML with the intended mapping, then emits unified diffs. It never opens a target for writing.
5. **Optional usage** starts only with `--with-usage`. Provider records feed observed usage, separate Decimal estimates and repository-attributed billing. Reconciliation reports discrepancies and preserves missing data. No API net amount substitutes for payment evidence.

The composite Action captures HTML or SARIF in a temporary workspace file and replaces the report path atomically. It preserves severity failures. Upload and publication are separate operations. See [usage](usage.md) and [benchmark results](benchmark-findings.md).

## Optional v4 components

- **Local changes** use the same parsed source and verified insertions as the preview. The editor filters protected files, prints the final diff, collects consent, validates snapshots again and prepares the entire backup batch before individual file replacements. No server path imports a workflow from a client for editing.
- **Provider and analysis** collect official usage and Actions items. The provider uses bounded GitHub GET requests. A separate analysis path reads the selected repository tree and bounded Git blobs into a temporary directory. Only aggregate rule counts and a revision identifier are retained online.
- **Ledger and reconciliation** normalize directly attributable billing rows, derive UTC series and compare matching windows. Decimal values cross JSON and SQLite boundaries as strings. The seasonal model trains on preceding weekdays. The budget evaluator consumes the same baseline.
- **Dashboard and API** are separate Python modules. A GitHub App OAuth callback establishes a single-owner session after an identity check. Vault Transit encrypts credentials. The WSGI process queues work in SQLite and serves reports. A separate worker claims queued work transactionally and persists evidence and official rows. The service is optional and has no write access to GitHub.
- **Storage** separates the private server database from opt-in local JSON snapshots and the backup journal. See [online setup](online.md) for the deployment boundary.
