# Changelog

All notable changes to CI Cost Guardian are documented in this file.

## [Unreleased]

- Corrigido o caso de CCG002 em workflows de release macOS com ambiente de release e sinais de assinatura.
- A CLI agora degrada graciosamente quando a consulta de Billing falha.
- Relatórios de texto exibem a separação entre bruto, desconto, líquido da API e pagamento efetivo não informado.
- CCG007 distingue instalação offline de wheels de instalação que ainda acessa dependências.

## [Unreleased]

- Added opt-in GitHub usage and repository billing, versioned pricing, separate monetary and legacy minute allowances, auditable reconciliation and offline HTTP fixtures.
- Preserved offline JSON output. History mode adds cost_analysis with UTC timestamps and decimal strings.
- CCG002 now recognizes macOS signing and notarization environment keys. CCG007 skips offline pip verification with both --no-index and --no-deps when there is no other detected Python dependency installation.
- See [usage and limitations](docs/usage.md).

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
