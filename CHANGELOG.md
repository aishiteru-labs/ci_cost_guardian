# Changelog

All notable changes to CI Cost Guardian are documented in this file.

## [4.0.0] - 2026-12-19

- Preview and confirm safe local timeouts and retention changes. Keep per-batch backups, conflict checks and rollback. Static analysis and patch previews remain read-only.
- Add a self-hosted dashboard with GitHub App OAuth, encrypted credentials, SQLite and an independent read-only worker.
- Add directly attributed Actions billing rows, daily and monthly history, saved forecasts, weekday projections and rolling backtests. The 10% error target remains unverified with live accounts.
- Expand optional budget checks to observed minutes, compute, storage and total Actions charges. Add financial HTML and explicitly opted-in SARIF metadata.
- Keep PyYAML as the sole Python runtime dependency and retain the existing PyPI Trusted Publishing workflow.

## [3.2.0] - 2026-12-18

- Add optional 30-day baseline minute and USD limits, a configurable warning percentage and `--fail-on-budget`. Missing estimates remain unavailable.
- Report budget checks in text and JSON, and append forecast summaries to the GitHub Action job summary.

## [3.1.0] - 2026-12-18

- Show scan mode, elapsed scan time, aligned severity badges and next steps in terminal reports.
- Compare forecast scenarios side by side, with runner minute shares, billing status and caveats in English and Brazilian Portuguese.

## [3.0.0] - 2026-12-18

- Resolve GitHub credentials from memory, `GITHUB_TOKEN`, `GH_TOKEN` or GitHub CLI. Public history can run anonymously. Usage reports identify the source only.
- Authenticated forecasts try repository billing automatically. Use `--no-billing` to skip it. The composite Action accepts `forecast-days` and `no-billing`.
- Use `--with-usage --repo OWNER/REPO --forecast-days 14` to project 30 days from the last 14 complete UTC days. The lookback accepts 1–90 days in place of explicit dates.
- Text and JSON separate runner minutes and linear cost scenarios (80%, 100%, 125%) from historical usage and billing. The signed calibration error compares the window subtotal with comparable positive gross billing. It does not change the projection or establish payment.

## [2.0.0] - 2026-12-17

### Added

- Preview timeout, retention and simple pull request concurrency edits with `--patch`. The CLI validates unified diffs in memory and leaves workflows unchanged.
- Export self-contained HTML with accessible offline filters. The composite Action exposes `html-file`.
- Discover CircleCI configurations independently. Check caching, silence timeouts, resource classes, orb versions and dynamic pipeline boundaries.
- Detect project installs without explicit lockfile enforcement in Actions, GitLab and CircleCI with CCG009.

### Fixed

- Compare reusable workflow calls against a supplied checkout identity. Six Ruff cases now pass as true negatives. External step actions retain pinning checks.
- Harden YAML expansion, non-string steps, symlink handling and Decimal validation. Expand GitLab inheritance and offline regression tests.

The benchmark includes three new Express install cases. PyPI publication, live billing and Code Scanning upload checks remain pending.

## [1.0.0] - 2026-12-17

### Added

- Run `ci-cost-guardian demo` offline with a pinned Express workflow bundled in the wheel and source archive.
- Discover `.gitlab-ci.yml` separately. Check job timeouts, interruptibility, path filters and repeated dependency installs without expanding includes.
- Flag mutable external action and reusable workflow references with CCG008. Reports include the literal YAML, line number, moderate change risk and verification steps.
- Validate SARIF 2.1.0 against the bundled OASIS schema in development. Lock JSON structure, six-field TSV, exit codes and cost boundaries with contract tests.
- Add a PyPI Trusted Publishing job after version-checked builds, scoped to the `pypi` environment.
- Record 181 additional YAML reviews and document false positives and uncertain cases in [benchmark findings](docs/benchmark-findings.md).

### Changed

- Terminal output now defaults to English. Use `--lang pt-BR` for Portuguese. JSON and SARIF keep their existing report structure.
- Skip missing-concurrency advice for PR activities that exclude new commits, including closed-only and label-only automation.
- Keep the offline Action smoke test and check the expected mutable PyPA reference explicitly in the test suite.

## [0.3.0] - 2026-12-17

### Added

- Add `--version`, a headerless `--plain` TSV mode and `-v` / `--verbose` for the full text report. The default terminal view highlights the first finding by severity and lists the others compactly. Redirected text uses one line per finding.
- Discover workflows in `.github/workflows`, `.gitea/workflows`, and `.forgejo/workflows`. Each forge has its own context for local workflow references and trigger analysis.
- Export static findings as SARIF 2.1.0 with `--format sarif`. The composite Action writes the report to the workspace and exposes `sarif-file` without uploading it.
- Test the local Action and the offline benchmark in CI. Build a source distribution and wheel for matching version tags without publishing to PyPI.
- Retrieve GitHub Actions history with `--with-usage` and request billing data separately with `--billing-scope`. Reports distinguish measured `ObservedUsage`, projected `EstimatedCost`, and API-reported `BilledCost`. A net amount alone does not establish payment.
- Add versioned runner prices, allowances, credits, and reconciliation details to the [usage report](docs/usage.md). Static analysis remains offline by default and preserves the v0.2 JSON schema.

### Changed

- The terminal report lists higher-severity findings first and shows numbered YAML excerpts. Use `--no-color` or `NO_COLOR` to disable automatic terminal colors. JSON and SARIF keep their original order and schema.
- The Action runs the tagged source offline. Prepare the runner with Python 3.11+ and PyYAML 6.0.1+ before invoking it.
- Expanded the offline benchmark from 9 to 44 manually labeled cases across the existing corpus of 66 public workflows and 3 curated anti-patterns.

### Fixed

- CCG002 recognizes macOS signing and notarization evidence in tag-triggered releases.
- CCG007 no longer mistakes Rust commands such as `cargo test` for Go commands. It skips offline wheel checks using both `--no-index` and `--no-deps` while still checking other dependency installs in the same job.
- The CLI preserves static findings and available usage data when the billing provider fails. It reports unavailable billing data explicitly.

## [0.2.0] - 2026-12-14

### Added
- **Context Engine (`context.py`):** Deeply immutable `WorkflowContext` and `RepositoryContext` with `needs` dependency graph validation (missing references, invalid types, cycle detection), static/dynamic `strategy.matrix` cardinality calculation (without `fail-fast` discounting), `environment`/deploy detection, cache/path-filter hints, and local reusable workflow mapping.
- **Contextual Rules (`CCG005`–`CCG007`):**
  - `CCG005` (`rules/overlap.py`): Probable overlap between `push` and `pull_request` with guardrails for integration/release branches, tags, `event_name` conditions, and partial repositories.
  - `CCG006` (`rules/matrix.py`): Static PR matrices (`>= 4` combinations) without `paths`/`paths-ignore` or path-filter steps, skipping dynamic matrices.
  - `CCG007` (`rules/cache.py`): Repeated uncached dependency setup across jobs, recommending caching without suggesting merging parallel jobs.
- **Risk Analyzer (`analyzers/risk.py`):** Separates `severity` from operational `change_risk` (`safe`, `moderate`, `high`), adding `risk_notes`, `expected_impact`, and `validation_steps` (including deploy/environment and Required Status Check warnings).
- **Evidence & Recommendation Engine (`evidence.py`):** Populates `EvidenceBundle` with verbatim YAML snippets, line ranges, `derived_facts`, and explicit `assumptions`.
- **Offline Benchmark (`benchmarks/`):** SHA-pinned `corpus.lock.json`, 66 local public workflows, 3 curated anti-pattern fixtures, manual `corpus_labels.json`, and `run_benchmark.py`.

### Changed
- `engine.py`: Evolved to 5-stage pipeline (`Parser -> Context -> Waste -> Risk -> Evidence`) while preserving `analyze_path()` and all v0.1 contracts.
- `models.py` & `reporter.py`: Added `freeze_value()` recursive immutability and JSON-safe serialization preserving all v0.1 keys.
- `parser.py`: Added strict `_parse_needs()` validation and `raw_lines` extraction.

## [0.1.0] - 2026-12-13

### Added
- Initial read-only, offline GitHub Actions YAML analyzer with `CCG001`–`CCG004`, SafeLoader with merge-key support, duplicate key detection, 2 MiB file limit, terminal/JSON reporters, and CLI.
