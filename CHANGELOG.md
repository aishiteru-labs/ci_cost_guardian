# Changelog

All notable changes to CI Cost Guardian are documented in this file.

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
