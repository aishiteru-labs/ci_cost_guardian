<div align="center">

<img src="docs/ci-cost-guardian-header.svg" alt="ci-cost-guardian" width="460" />

<h1>CI Cost Guardian — Offline CI/CD workflow linter</h1>

<p>Spot potential GitHub Actions cost drivers before a run. Static analysis flags overlapping triggers, large test matrices, and repeated installs without caching.</p>

<p>Review the exact YAML in your terminal or export a SARIF report. The offline scan also supports GitLab CI, CircleCI, Gitea Actions, and Forgejo Actions.</p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat" alt="License Apache-2.0" /></a>
  <a href="https://github.com/aishiteru-labs/ci_cost_guardian/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/aishiteru-labs/ci_cost_guardian/ci.yml?branch=main&amp;label=ci&amp;style=flat" alt="CI" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/platforms-github%20%C2%B7%20gitlab%20%C2%B7%20circleci%20%C2%B7%20gitea%20%C2%B7%20forgejo-e0af68?style=flat" alt="Supported platforms: GitHub, GitLab, CircleCI, Gitea, Forgejo" />
</p>

<br />

<img src="docs/ci-cost-guardian-demo.gif" alt="CI Cost Guardian scanning expressjs/express workflow" width="760" />

<p><sub>Earlier Portuguese terminal view • pinned Express workflow</sub></p>

</div>

```bash
pipx run ci-cost-guardian demo
uvx ci-cost-guardian .
pip install ci-cost-guardian
```

These commands use the published PyPI package. For v4 before publication, [install from this checkout](#installation). Package installation can use the network. The scanner and demo run offline by default.

## Quickstart

CI Cost Guardian helps maintainers find expensive CI patterns before a run. Inspect the exact YAML, check the risk of changing it, and decide what to test. No paid service, account or token is required for static analysis. The scanner never runs jobs. Writing workflow files requires a separate local command and confirmation.

```bash
ci-cost-guardian demo                  # Bundled Express workflow
ci-cost-guardian .                     # Scan the repository
ci-cost-guardian . --patch             # Print reviewable diffs
ci-cost-guardian . --format html > report.html
ci-cost-guardian . --lang pt-BR -v     # Detailed Portuguese report
ci-cost-guardian . --format sarif > ci-cost-guardian.sarif
```

English is the default for text, TSV, HTML and patch diagnostics. Use `--lang en` or `--lang pt-BR` with either a target or `demo`. A directory named demo can be scanned as `./demo`. The built-in demo rejects `--with-usage`. JSON and SARIF preserve the existing machine-report conventions.

[Benchmark findings](docs/benchmark-findings.md) · [GitHub Action](#github-action) · [Opt-in usage and billing](#opt-in-usage-and-billing-analysis) · [Known limitations](#known-limitations)

## Example from expressjs/express

The [pinned workflow](benchmarks/workflows/expressjs__express/.github/workflows/ci.yml#L47) excludes Markdown only on `push`. Two systems and nine Node.js versions yield 18 combinations on a pull request. Run `ci-cost-guardian demo --verbose` to see the evidence.

```text
╭─ CCG006  ·  MEDIUM  ·  risk moderate  ·  confidence medium
│  Pull request matrix has 18 combinations and no path filter
```

Before adding path filters, check which jobs are required for merging. Skipping a required workflow can leave a pull request waiting for a check.

## What changes in v4

The CLI still starts offline. Choose the operation you need.

| Goal | Command | Effect |
| --- | --- | --- |
| Inspect | `ci-cost-guardian .` | Local read-only scan |
| Review | `ci-cost-guardian . --patch` | Unified diff, no writes |
| Edit | `ci-cost-guardian . --apply --rules CCG003,CCG004` | Preview, confirmation, backup and local edits on POSIX |
| Undo | `ci-cost-guardian . --rollback` | Review and restore the last eligible batch |

For a **30-day forecast**, collect complete UTC days and save the evidence explicitly.

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 30 --save-forecast forecast.json
ci-cost-guardian . --history
ci-cost-guardian . --reconcile
```

Inspect the forecast window before comparing it with later Billing. [Usage and comparison](docs/usage.md) explains the day boundaries and missing values. The [self-hosted dashboard](docs/online.md) uses GitHub App authorization, a separate worker, SQLite and Vault Transit. It never applies edits remotely.

## Capabilities

### Static multi-forge analysis

When run from a repository root, the analyzer discovers YAML workflows at these locations.

- `.github/workflows`
- `.gitea/workflows`
- `.forgejo/workflows`
- `.gitlab-ci.yml` at the repository root
- `.circleci/config.yml`

Each forge is analyzed in its own repository context. Local reusable workflow references and trigger-overlap checks stay within that forge. Passing a file or workflow directory limits the scan to that target.

```bash
ci-cost-guardian . --format text
ci-cost-guardian . --format html > report.html
ci-cost-guardian .gitea/workflows --format json
ci-cost-guardian .forgejo/workflows --format sarif > ci-cost-guardian.sarif
```

The parser is read-only and uses SafeLoader, merge-key support, duplicate-key detection, node spans, and a 2 MiB per-file limit.

### GitLab CI

Run `ci-cost-guardian .gitlab-ci.yml` to check just the GitLab configuration. Local jobs with explicit scripts are analyzed separately from Actions.

| Rule | Check |
| --- | --- |
| GL001 | No explicit job or inherited timeout |
| GL002 | Potentially restartable work without `interruptible: true` |
| GL003 | Broad builds or large parallel jobs without a visible `rules:changes` filter |
| GL004 | Repeated dependency installs without a visible cache |

The analyzer considers local defaults and `inherit:default`. It skips hidden templates, jobs using `extends`, trigger jobs and include expansion, including remote or dynamic includes. Review the merged pipeline configuration before changing it. It avoids cancellation advice for deployment indicators such as an environment, resource group or release. External scripts can still have side effects.

### CircleCI

The scanner reads local `jobs`, `steps` and `orbs` from `.circleci/config.yml`. It checks repeated installs without visible cache steps (CI001), silence timeouts on recognized builds (CI002), resource classes on heavy jobs (CI003), floating orb versions (CI004) and setup pipelines (CI005). Orb contents, reusable commands and generated continuations stay outside the scan.

### Actions rules

| Rule | Focus |
| --- | --- |
| CCG001 | Pull request concurrency and unsafe group scope |
| CCG002 | macOS or Windows runners without evidence of OS-specific work |
| CCG003 | Executable jobs without `timeout-minutes` |
| CCG004 | Uploaded artifacts without explicit retention |
| CCG005 | Probable overlap between `push` and `pull_request` |
| CCG006 | Large static pull request matrices without path filtering |
| CCG007 | Repeated dependency setup across jobs without usable caching |
| CCG008 | Mutable third-party action or external reusable workflow reference |
| CCG009 | Project installs without explicit lockfile enforcement in Actions, GitLab CI and CircleCI |

**CCG008** has low severity and moderate change risk. It checks literal `uses: owner/repo@ref` references and explicit forge URLs. Full 40-hex commit SHAs, local paths, Docker images and expressions are skipped. On GitHub, the `actions` and `github` namespaces are treated as first-party. Use `--repository OWNER/REPO` to identify the local checkout without a token. The Action supplies `GITHUB_REPOSITORY`. Without identity, fully qualified reusable calls remain candidates. A matching repository exempts only a native job-level reusable workflow call. External hosts and step actions still receive checks.

**CCG009** has low severity and safe change risk. It detects project-level `npm install`, `pnpm install` and `yarn install` without explicit lock enforcement. Review the lockfile and manager version before switching to `npm ci`, `--frozen-lockfile` or `--immutable`. Defaults may already enforce a lock.

### Preview changes

```bash
ci-cost-guardian . --patch > review.diff
ci-cost-guardian demo --patch --lang pt-BR
```

Only unified diffs go to stdout. Reasons for skipped edits go to stderr. Suggestions use a 60-minute job limit, seven-day artifact retention and PR-scoped cancellation for simple PR-only workflows. Review timing, retention policy and cancellation safety before applying changes. Anchored, ambiguous and unsupported cases are skipped. The preview never writes files.

### Apply or undo local changes

Run from a trusted repository root. `--apply` prints the exact diff to stderr and asks for `yes` or `sim`. `--yes` is explicit advance consent. Use `--backup-dir PATH` inside the workspace and repeat that option with `--rollback`. Backups and logs default to `.ci-cost-guardian/backups/`. Keep them private.

Only safe CCG003 and CCG004 insertions are eligible. A rule filter such as `--rules CCG001,CCG003` keeps CCG001 preview-only because its proposed cancellation could stop runs. Release, deployment, publishing and privileged workflows are excluded. Check scripts and custom actions yourself before approving a diff. See [security boundaries](SECURITY.md).

HTML is a standalone dark report. Severity, rule and text filters run locally. With JavaScript disabled all cards remain readable. Treat reports as sensitive because they contain literal workflow snippets.

Findings include severity, confidence, change risk, validation steps, literal YAML evidence, derived facts, and explicit assumptions.

### Report formats

The CLI supports four formats.

```bash
ci-cost-guardian . --format text
ci-cost-guardian . --format html
ci-cost-guardian . --format json
ci-cost-guardian . --format sarif
```

In a UTF-8 terminal, `text` shows the scan mode, local scan time (excluding GitHub requests) and counts. The highest-severity finding includes numbered YAML, a suggestion and validation steps. The remaining findings appear in severity order with line numbers and change risk. The footer summarizes severity and suggests a next step. Use `-v` or `--verbose` for the complete report. Use `--no-color` or set `NO_COLOR=1` to turn off ANSI styling. The layout targets 80–100 columns.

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

The examples require the `v4.0.0` tag to be published. See the [Action guide](docs/action.md) for permissions and artifact handling.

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
  uses: aishiteru-labs/ci_cost_guardian@v4.0.0
  with:
    target: .
    format: terminal
    fail-on: high
```

For a portable HTML report, use this analysis step. It writes `ci-cost-guardian.html` in the workspace and sets `html-file` without uploading anything.

```yaml
- uses: aishiteru-labs/ci_cost_guardian@v4.0.0
  id: report
  with:
    format: html
    fail-on: none
```

In SARIF mode, the Action writes `ci-cost-guardian.sarif` to the workspace, prints the report and sets the workspace-relative `sarif-file` output. It keeps the report even when the severity threshold fails. Other formats leave the output empty. Uploading is a separate, optional step.

```yaml
- name: Analyze workflows as SARIF
  id: guardian
  uses: aishiteru-labs/ci_cost_guardian@v4.0.0
  with:
    target: .
    format: sarif
    fail-on: none
- name: Verify local report
  env:
    REPORT: ${{ steps.guardian.outputs.sarif-file }}
  run: test -s "$REPORT"
```

For history, grant the job `contents: read` and `actions: read`. With `with-usage: true` or `forecast-days`, the Action passes an existing `env.GITHUB_TOKEN` or the job's `github.token` through the environment. There is no token input. The job token may lack Billing access. The report keeps available history and estimates in that case.

```yaml
- name: Project the next 30 days for this repository
  uses: aishiteru-labs/ci_cost_guardian@v4.0.0
  with:
    forecast-days: "14"
    format: json
    # max-projected-minutes: "3000"
    # budget-warn-pct: "80"
    # fail-on-budget: "true"
    # no-billing: true
```

```yaml
- name: Analyze usage history
  uses: aishiteru-labs/ci_cost_guardian@v4.0.0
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
| `format` | `terminal` | `terminal` or `text`, `json`, `html` or `sarif`. |
| `fail-on` | `high` | Exit 1 at or above `info`, `low`, `medium` or `high`. Use `none` for reporting only. |
| `with-usage` | `false` | Enable GitHub API calls for a date range. |
| `forecast-days` | — | Enable usage for the last 1–90 complete UTC days and project 30 days. |
| `max-projected-minutes` | — | Set a non-negative baseline minute limit. Requires `forecast-days`. |
| `max-projected-usd` | — | Set a non-negative baseline estimate limit in USD. Requires `forecast-days`. |
| `max-observed-minutes` | — | Limit measured job minutes in the selected window. |
| `max-billed-usd` | — | Limit official Actions compute net USD. |
| `max-storage-usd` | — | Limit directly attributable storage, artifact and cache net USD. |
| `max-total-usd` | — | Limit net USD across directly attributable Actions items. |
| `include-costs` | `false` | Allow financial metadata in SARIF. Review the report before sharing. |
| `budget-warn-pct` | `80` with a limit | Warn at or above this percentage (1–100). |
| `fail-on-budget` | `false` | Exit 1 if any configured limit is exceeded. |
| `no-billing` | `false` | Disable automatic billing. Incompatible with an explicit billing scope. |
| `repo` | — | Required `OWNER/REPO` for dated history. Forecasts default to the current repository. |
| `since` | — | Inclusive start for dated history. Omit for forecasts. |
| `until` | — | Exclusive end for dated history. Omit for forecasts. |
| `billing-scope` | — | Optional `organization`, `user` or `enterprise` query for whole UTC days. |
| `billing-account` | — | Requires a scope. Use the repository owner for user or organization, or provide the enterprise slug for enterprise. |
| `max-pages` | `10` | Limit each history listing to 1–100 pages. |
| `public` | `false` | Estimate usage under public repository pricing. |
| `allowance-usd` | `0` | Compute allowance in USD. Choose this or `allowance-minutes`. |
| `allowance-minutes` | `0` | Legacy allowance in weighted minutes. |
| `credits` | `0` | Available credits in USD for the selected period. |

### Opt-in usage and billing analysis

In the CLI, only `--with-usage` enables GitHub requests. The provider checks an explicit in-memory token, `GITHUB_TOKEN`, `GH_TOKEN`, then `gh auth token`. Public history can run anonymously (60 requests/hour). For private repositories or Billing, use credentials with the required read access. The report exposes only `cost_analysis.auth_source`. The static scan and demo never invoke GitHub CLI. Use `--public` to model public repository pricing independently of authentication.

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

### Forecast the next 30 days

Choose a lookback of 1–90 complete UTC days instead of `--since` and `--until`. The window ends at today's UTC midnight. Authenticated forecasts query Billing for the same window, trying the organization first and then the same owner as a user if access fails. Specify one scope with `--billing-scope` or skip Billing with `--no-billing`. Dated history only queries Billing with an explicit scope.

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 14
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 14 --no-billing
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 30 --billing-scope organization --format json
```

With at least 21 complete daily observations and a priced estimate, the model averages matching weekdays across up to four weeks. Otherwise the baseline scales the window by duration. The 80%, 100% and 125% scenarios do not express probability. The [model notes](docs/usage.md#what-the-error-measures) cover allowances, historical discounts, storage and missing data.

The target is daily mean absolute percentage error of at most 10% against matching GitHub Billing. We have no verified live result for this target. Inspect the number of comparable days and uncertainty reasons alongside the score.

The signed calibration error is `(priced_subtotal - gross_amount) / gross_amount × 100` for the historical window. Positive values mean the subtotal exceeded gross billing. The subtotal includes any weighted minute allowance and precedes USD allowances and credits. Calibration requires a complete estimate and comparable positive gross billing. It neither adjusts projected amounts nor indicates actual payment.

### Optional Budget Gate

Compare the 30-day baseline against either or both limits. For example, set a minutes limit and supply your own USD budget:

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 14 \
  --max-projected-minutes 3000 --max-projected-usd "$MONTHLY_USD_LIMIT" \
  --budget-warn-pct 80 --fail-on-budget
```

Omit `--fail-on-budget` for advisory checks. Both that flag and an explicit warning percentage require a limit. The gate compares decimal values before display rounding. Exactly 80% at the default threshold and exactly 100% produce `WARN`. Only an overage produces `FAIL`. With a zero limit, measured zero passes and any positive projection fails. The percentage is undefined for zero limits.

Missing data produces `UNAVAILABLE` and a stderr warning, with no budget failure for that metric. JSON adds `forecast.budget_checks` only when a limit is set. Amounts and ratios are decimal strings or `null`. The composite Action appends a Markdown forecast to the job summary even if a limit fails. It never edits workflows or cancels runs. An enforced failure can affect subsequent steps under normal CI dependency rules.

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

- `0` means analysis completed without triggering an enforced gate.
- `1` means a finding met the `--fail-on` severity or a limit was exceeded with `--fail-on-budget`.
- `2` means the target or CLI arguments were invalid.

## Offline benchmark

The [benchmark report](docs/benchmark-findings.md) covers 66 pinned workflows and three synthetic fixtures. It records 44 inherited cases and 184 agent-reviewed cases, including six corrected negatives and three CCG009 installs. These observations do not quantify spend or historical savings.

```bash
python3 benchmarks/run_benchmark.py
```

The benchmark does not use the network.

## Known limitations

> **Live validation pending.** The test suite uses offline fixtures for the GitHub Billing API. A live billing query and an end-to-end SARIF upload to GitHub Code Scanning still need verification. SARIF generation is covered by local tests.

- Patches and TSV remain static. HTML can include financial data. SARIF requires `--include-costs` to embed it. Do not upload financial reports to public systems.
- The dashboard requires operator configuration and has been tested with simulated GitHub and Vault responses. It is intended for a single owner.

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

Pushing a `v*` tag runs the same checks as CI, including the local composite Action. The release job checks that the tag matches the version in `pyproject.toml` before running `python -m build`. Download the source distribution and wheel from the `python-distributions` workflow artifact within 14 days. A separate `publish` job downloads that artifact and uses OIDC via `pypa/gh-action-pypi-publish`, pinned to a full commit SHA from `release/v1`. Before pushing a release tag, configure the PyPI Trusted Publisher for `aishiteru-labs/ci_cost_guardian`, workflow `release.yml` and environment `pypi`. Restrict the environment to trusted release tags. No PyPI API token is needed. The workflow does not create a GitHub Release.

## License

Apache-2.0. See [LICENSE](LICENSE).
