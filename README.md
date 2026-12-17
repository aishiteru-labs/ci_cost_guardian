<div align="center">

<img src="docs/ci-cost-guardian-header.svg" alt="ci-cost-guardian" width="460" />

<h3>Offline static analysis for CI workflows</h3>

<p>Find duplicate runs, oversized matrices, and missing safeguards. Zero SaaS.</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat" alt="License Apache-2.0" /></a>
  <a href="https://github.com/aishiteru-labs/ci_cost_guardian/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/aishiteru-labs/ci_cost_guardian/ci.yml?branch=main&amp;label=ci&amp;style=flat" alt="CI" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/actions-github%20%C2%B7%20gitea%20%C2%B7%20forgejo-e0af68?style=flat" alt="Actions support" />
</p>

<br />

<img src="docs/ci-cost-guardian-demo.gif" alt="CI Cost Guardian scanning expressjs/express workflow" width="760" />

<p><sub>Running locally on the pinned <code>expressjs/express</code> CI workflow — offline, read-only, ~5 ms YAML parse.</sub></p>

</div>

CI Cost Guardian helps open-source maintainers spot duplicate runs, oversized test matrices, and missing safeguards in GitHub, Gitea, and Forgejo Actions. You can inspect workflows locally without a paid SaaS subscription, an API token, or an upload.

The CLI reads workflow YAML without running jobs or editing files. After [installation](#installation), run these commands from your repository root for a terminal report or a SARIF 2.1.0 file.

```bash
ci-cost-guardian .
ci-cost-guardian . --format sarif > ci-cost-guardian.sarif
```

[GitHub Action](#github-action) · [Opt-in GitHub usage and billing](#opt-in-usage-and-billing-analysis) · [Known limitations](#known-limitations)

## Example from expressjs/express

In the [pinned Express workflow](benchmarks/workflows/expressjs__express/.github/workflows/ci.yml#L47), two operating systems and nine Node.js versions produce 18 test combinations. The Markdown path exclusion applies to `push` only. A documentation-only pull request can still trigger the full matrix.

Run this example from a checkout of CI Cost Guardian.

```bash
ci-cost-guardian benchmarks/workflows/expressjs__express/.github/workflows/ci.yml --format text
```

Interactive output in Portuguese, with ANSI styling removed. The scan time varies.

```text
CI Cost Guardian v0.3.0  ·  offline  ·  somente leitura  ·  YAML 5.7 ms
Resumo      1 workflow  ·  5 achados  ·  0 erros
Severidade  high 0  ·  medium 1  ·  low 4  ·  info 0
Alteração   safe 4  ·  moderate 1  ·  high 0

╭─ CCG006  ·  MEDIUM  ·  risco moderate  ·  confiança medium
│  Matriz de 18 combinações em PR sem filtro de paths
│  benchmarks/workflows/expressjs__express/.github/workflows/ci.yml:47
│  YAML   47 │      matrix:
│         48 │        os: [ubuntu-latest, windows-latest]
│         49 │        node-version: [18, 19, 20, 21, 22, 23, 24, 25, 26]
```

Before adding path filters, check which jobs are required for merging. Skipping a required workflow can leave a pull request waiting for a check.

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

In a terminal, `text` highlights the highest-severity finding with numbered YAML, a suggestion and validation steps. The remaining findings appear in a short list with line numbers and change risk. Use `-v` or `--verbose` for the complete report, including assumptions and risk notes for every finding. Use `--no-color` or set `NO_COLOR=1` to turn off styling.

Pipes and CI logs get a compact summary and one line per finding. For scripts, `--plain` emits only tab-separated findings in this order — file, line, rule ID, severity, change risk and summary. Empty results produce zero bytes in this mode. Text and TSV diagnostics go to stderr. Use `--plain` on its own for static analysis, without `--format`, `--verbose` or `--with-usage`.

```bash
ci-cost-guardian --version
ci-cost-guardian . --verbose
ci-cost-guardian . --plain | cut -f 3 | sort | uniq -c
```

`json` preserves the v0.2 report schema. `sarif` emits SARIF 2.1.0 with native rules, result levels, file locations, line numbers when available, explanations, suggestions, and parse-error notifications.

High findings map to SARIF `error`, medium findings to `warning`, and low or informational findings to `note`. SARIF paths are repository-relative when the target is a repository or workflow directory.

The following example shows how to upload a report to GitHub Code Scanning after installing the CLI. The workflow needs permission to write security events. See [known limitations](#known-limitations) for validation status.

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

The composite Action runs the CLI bundled with the selected tag. It requires Bash, Python 3.11+ (`python3`) and PyYAML 6.0.1+ on the runner. It does not install packages or contact GitHub during static analysis. For an offline runner, preinstall PyYAML in the Python environment and cache the Actions. On a fresh hosted runner, prepare the environment before analysis as shown below. Checkout and dependency setup can use the network.

```yaml
- uses: actions/checkout@v7
  with:
    persist-credentials: false
- uses: actions/setup-python@v7
  with:
    python-version: "3.11"
- run: python3 -m pip install "PyYAML>=6.0.1"
- name: Analyze workflows offline
  uses: aishiteru-labs/ci_cost_guardian@v0.3.0
  with:
    target: .
    format: terminal
    fail-on: high
```

Replace the analysis step above with one of the following examples. In SARIF mode, the Action writes `ci-cost-guardian.sarif` to the workspace, prints the report and sets the workspace-relative `sarif-file` output. It keeps the report even when the severity threshold fails. Other formats leave the output empty. Uploading is a separate, optional step.

```yaml
- name: Analyze workflows as SARIF
  id: guardian
  uses: aishiteru-labs/ci_cost_guardian@v0.3.0
  with:
    target: .
    format: sarif
    fail-on: none
- name: Verify local report
  env:
    REPORT: ${{ steps.guardian.outputs.sarif-file }}
  run: test -s "$REPORT"
```

For history, grant the job `contents: read` and `actions: read`. Only `with-usage: true` passes `${{ github.token }}` to the analyzer through the `GITHUB_TOKEN` environment variable. There is no token input. Billing is a separate opt-in and may be unavailable to the workflow token. When access is denied, the report keeps available usage and identifies the billing error.

```yaml
- name: Analyze usage history
  uses: aishiteru-labs/ci_cost_guardian@v0.3.0
  with:
    target: .
    with-usage: true
    repo: ${{ github.repository }}
    since: "2026-01-01"
    until: "2026-02-01"
    # billing-scope: organization  # Optional for an organization-owned repository.
    format: json
```

#### Action inputs

| Input | Default | Purpose |
| --- | --- | --- |
| `target` | `.` | Repository root, workflow directory or YAML file. |
| `format` | `terminal` | `terminal` or `text`, `json`, or static-only `sarif`. |
| `fail-on` | `high` | Exit 1 at or above `info`, `low`, `medium` or `high`. Use `none` for reporting only. |
| `with-usage` | `false` | Enable GitHub API calls. All inputs below require this option. |
| `repo` | — | Required `OWNER/REPO` for history. |
| `since` | — | Required inclusive start, UTC date or timestamp with offset. |
| `until` | — | Required exclusive end, UTC date or timestamp with offset. |
| `billing-scope` | — | Optional `organization`, `user` or `enterprise` query for whole UTC days. |
| `billing-account` | — | Requires a scope. Use the repository owner for user or organization, or provide the enterprise slug for enterprise. |
| `max-pages` | `10` | Limit each history listing to 1–100 pages. |
| `public` | `false` | Estimate usage under public repository pricing. |
| `allowance-usd` | `0` | Compute allowance in USD. Choose this or `allowance-minutes`. |
| `allowance-minutes` | `0` | Legacy allowance in weighted minutes. |
| `credits` | `0` | Available credits in USD for the selected period. |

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
- `BilledCost` contains amounts returned by the GitHub Billing Usage API. The CLI never infers a charge from job duration or copies `net_amount` into `effective_paid_amount`. The latter remains unknown without evidence of payment.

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

The benchmark uses the pinned local corpus under `benchmarks/`. It scans 69 workflows (66 public workflows and 3 curated anti-patterns) and maintains 44 manually reviewed labels. Labels were assigned after reading the corresponding YAML. They include true positives, false positives, true negatives, and uncertain cases. Unlabeled findings are never counted automatically.

```bash
python3 benchmarks/run_benchmark.py
```

The benchmark does not use the network.

## Known limitations

> **Live validation pending.** The test suite uses offline fixtures for the GitHub Billing API. A live billing query and an end-to-end SARIF upload to GitHub Code Scanning still need verification. SARIF generation is covered by local tests.

- SARIF is for static findings only. Use `text` or `json` with `--with-usage`.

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

### Release builds

Pushing a `v*` tag runs the same checks as CI, including the local composite Action. The release job checks that the tag matches the version in `pyproject.toml` before running `python -m build`. Download the source distribution and wheel from the `python-distributions` workflow artifact within 14 days. This workflow does not publish to PyPI or create a GitHub Release.

## License

Apache-2.0. See [LICENSE](LICENSE).
