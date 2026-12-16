# CI Cost Guardian

**CI Cost Guardian — read-only CI waste, risk, usage, and billing intelligence.**

CI Cost Guardian is a Python CLI and analysis engine for GitHub Actions, Gitea Actions, and Forgejo Actions. It starts with safe, offline static analysis and can optionally collect GitHub Actions execution history and billing data. It never executes workflows or modifies the repository being analyzed.

The default command is fully offline:

```bash
ci-cost-guardian .
```

## Capabilities

### Static multi-forge analysis

When run from a repository root, the analyzer discovers YAML workflows directly under:

- `.github/workflows`
- `.gitea/workflows`
- `.forgejo/workflows`

Each forge is analyzed in its own repository context. Local reusable workflow references and trigger-overlap checks stay within that forge. Passing a file or workflow directory limits the scan to that target.

```bash
ci-cost-guardian . --format text
ci-cost-guardian .gitea/workflows --format json
ci-cost-guardian .forgejo/workflows --format sarif > ci-cost-guardian.sarif
```

The parser is read-only and uses SafeLoader, merge-key support, duplicate-key detection, node spans, and a 2 MiB per-file limit.

### Static rules

| Rule | Focus |
| --- | --- |
| CCG001 | Pull request concurrency and unsafe group scope |
| CCG002 | macOS or Windows runners without evidence of OS-specific work |
| CCG003 | Executable jobs without `timeout-minutes` |
| CCG004 | Uploaded artifacts without explicit retention |
| CCG005 | Probable overlap between `push` and `pull_request` |
| CCG006 | Large static pull request matrices without path filtering |
| CCG007 | Repeated dependency setup across jobs without usable caching |

Findings include severity, confidence, change risk, validation steps, literal YAML evidence, derived facts, and explicit assumptions.

### Report formats

The CLI supports three formats:

```bash
ci-cost-guardian . --format text
ci-cost-guardian . --format json
ci-cost-guardian . --format sarif
```

`text` is intended for terminal review. `json` preserves the v0.2 report schema. `sarif` emits SARIF 2.1.0 with native rules, result levels, file locations, line numbers when available, explanations, suggestions, and parse-error notifications.

High findings map to SARIF `error`, medium findings to `warning`, and low or informational findings to `note`. SARIF paths are repository-relative when the target is a repository or workflow directory.

To upload a generated file to GitHub Code Scanning, use the official upload action in a workflow with the required security permissions:

```yaml
- name: Analyze CI workflows
  run: ci-cost-guardian . --format sarif > ci-cost-guardian.sarif

- name: Upload SARIF
  uses: github/codeql-action/upload-sarif@v4
  with:
    sarif_file: ci-cost-guardian.sarif
    category: ci-cost-guardian
```

### GitHub Action

The composite Action accepts the same optional history and billing settings as the CLI. Replace `./` below with a pinned release reference when using the published Action.

Offline analysis does not request or use a token:

```yaml
- name: Analyze workflows offline
  uses: ./
  with:
    target: .
    format: terminal
    fail-on: high
```

For static SARIF output, the Action writes `ci-cost-guardian.sarif` in the workspace and also emits it to the step log. It does not upload the file:

```yaml
- name: Analyze workflows as SARIF
  uses: ./
  with:
    target: .
    format: sarif
```

Usage collection is opt-in. When enabled, the Action exposes `${{ github.token }}` to the CLI only through the `GITHUB_TOKEN` environment variable; it is not passed as an argument, written to a file, or printed in logs. Grant only the permissions needed by the selected endpoints:

```yaml
- name: Analyze usage history
  uses: ./
  with:
    target: .
    with-usage: true
    repo: OWNER/REPO
    since: "2026-01-01"
    until: "2026-02-01"
    billing-scope: organization
    format: json
```

`ObservedUsage` is measured Actions execution history. `EstimatedCost` is a separate projection calculated from observed runner usage and the local pricing catalog. `BilledCost` contains amounts reported by GitHub's billing API; it is not reconstructed from duration or estimated cost. Billing data is requested only when `billing-scope` is set.

### Opt-in usage and billing analysis

Usage collection is opt-in and requires `GITHUB_TOKEN`. It uses the GitHub REST API through the Python standard library. The token is read from the environment or supplied in memory by the provider. It is never written to disk.

```bash
ci-cost-guardian . \
  --with-usage \
  --repo OWNER/REPO \
  --since 2026-01-01 \
  --until 2026-02-01 \
  --billing-scope organization \
  --format json
```

The end of the time window is exclusive. Billing requests require complete UTC days. Available options include `--repo`, `--since`, `--until`, `--billing-scope`, `--billing-account`, `--max-pages`, `--public`, `--allowance-usd`, `--allowance-minutes`, and `--credits`.

The financial model keeps three concepts strictly separate:

- `ObservedUsage` describes measured runs, attempts, jobs, parallelism, cancellations, runner classes, wall-clock time, job time, and per-job rounded minutes.
- `EstimatedCost` is a transparent projection based on a versioned Decimal pricing catalog, runner rates, historical tariffs, allowances, and credits.
- `BilledCost` contains values returned by the GitHub Billing Usage API. It is never reconstructed from duration or copied from `net_amount`. `effective_paid_amount` remains unknown unless the provider explicitly reports it.

The optional report includes `cost_analysis` with evidence and reconciliation reasons. An unavailable or partial provider response is reported explicitly and does not erase static findings.

## Installation

Python 3.11 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

For development:

```bash
python3 -m pip install -e ".[dev]"
```

## Exit codes

- `0` means analysis completed without crossing `--fail-on`.
- `1` means at least one finding met the `--fail-on` severity.
- `2` means the target or CLI arguments were invalid.

## Offline benchmark

The benchmark uses the pinned local corpus under `benchmarks/`. It scans 69 workflows and maintains 44 manually reviewed labels. Labels were assigned after reading the corresponding YAML. They include true positives, false positives, true negatives, and uncertain cases. Unlabeled findings are never counted automatically.

```bash
python3 benchmarks/run_benchmark.py
```

The benchmark does not use the network.

## Known limitations

- Static YAML cannot measure historical duration, run frequency, or real spend.
- Dynamic matrices are skipped when their cardinality cannot be established statically.
- External reusable workflows and external scripts are not fetched in offline mode.
- GitHub branch protection and required status checks are outside workflow YAML. CCG005 and CCG006 report the associated assumptions.
- Billing availability depends on the account, permissions, enhanced billing platform, and the requested scope.
- The GitHub timing endpoint may be unavailable. Job intervals remain the primary observed-usage source.

## Development and tests

```bash
python3 -m ruff check .
python3 -m pytest -v
python3 benchmarks/run_benchmark.py
```

All HTTP scenarios in the test suite use offline fixtures and mocks.

## License

Apache-2.0. See [LICENSE](LICENSE).

