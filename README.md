# CI Cost Guardian

**CI Cost Guardian — Static CI Waste & Risk Analysis for GitHub Actions.**

CI Cost Guardian is a **100% read-only, offline** Python CLI and static analysis engine that inspects `.github/workflows/*.yml` files *before* execution to surface potentially inefficient configurations, trigger overlaps, and operational risks — with verifiable YAML evidence, explicit assumptions, and zero automatic file modifications.

> **Important:** CI Cost Guardian performs static YAML analysis only. It does **not** execute workflows, access GitHub APIs, or measure actual billing spend without execution history.

## Architecture (v0.2)

```text
YAML Files (.github/workflows/*.yml)
  -> Workflow Parser (SafeLoader, merge keys, duplicate key detection, 2 MiB limit)
  -> Context Engine (immutable WorkflowContext + RepositoryContext, DAG & matrix cardinality)
  -> Waste Analyzer (CCG001-CCG007)
  -> Risk Analyzer (change_risk: safe | moderate | high + validation steps)
  -> Evidence & Recommendation Engine (verbatim YAML snippets, derived facts, assumptions)
  -> Reporters (Terminal / JSON)
```

## Rules (v0.2)

| Rule | Focus | Category | Default Risk |
| --- | --- | --- | --- |
| `CCG001` | Pull request `concurrency` checks & static `group` conflicts | `config_verifiable` / `contextual_heuristic` / `informational` | Context-dependent (`safe` to `high`) |
| `CCG002` | `macos-*` / `windows-*` runners without OS-specific hints | `contextual_heuristic` | `moderate` |
| `CCG003` | Executable jobs missing `timeout-minutes` (skips reusable & `ubuntu-slim`) | `preventive` | `safe` |
| `CCG004` | `actions/upload-artifact` without `retention-days` | `informational` | `safe` |
| `CCG005` | Probable overlap between `push` and `pull_request` triggers | `contextual_heuristic` | `moderate` (`high` on deploy) |
| `CCG006` | Static PR matrix (`>= 4` combinations) without `paths`/`paths-ignore` | `contextual_heuristic` | `moderate` (Required Status Check alert) |
| `CCG007` | Repeated dependency setup across jobs without caching | `contextual_heuristic` | `safe` |

## Installation

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### Windows (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

## Usage

```bash
# Analyze current repository (.github/workflows/)
ci-cost-guardian .

# JSON output for automation or audit
ci-cost-guardian . --format json

# Fail CI with exit code 1 if medium or high findings exist
ci-cost-guardian . --fail-on medium
```

## GitHub Action

Use the composite action to analyze workflows in another repository:

```yaml
steps:
  - uses: actions/checkout@v4
  - uses: aishiteru-labs/ci_cost_guardian@v0.2.0
    with:
      target: .
      format: terminal
      fail-on: high
```

Inputs:

- `target` (default: `.`): a workflow file, workflow directory, or repository root to analyze.
- `format` (default: `terminal`): `terminal` or `json`.
- `fail-on` (default: `high`): fail the step when a finding meets or exceeds this severity (`none`, `info`, `low`, `medium`, or `high`).

### Exit Codes
- `0`: Analysis completed without breaching `--fail-on` threshold.
- `1`: Findings met or exceeded `--fail-on` severity threshold.
- `2`: Target path does not exist or CLI argument error.

## Example Output (Terminal & JSON)

```text
1. [MEDIUM | confidence: medium | change risk: moderate] CCG006 — Static PR matrix with 18 combinations and no paths filter
   Location: benchmarks/workflows/expressjs__express/.github/workflows/ci.yml:30 (jobs.test.strategy.matrix)
   Category: contextual_heuristic
   Evidence: Job 'test' defines a static matrix with 18 combinations on pull_request without a paths filter.
   Risk: ATTENTION to Required Status Checks: if this workflow is required by branch protection...
```

JSON output preserves all v0.1 top-level keys (`target`, `workflows_scanned`, `summary`, `findings`, `errors`, `disclaimer`) and adds `change_risk`, `risk_notes`, `expected_impact`, `validation_steps`, and `evidence_bundle` (`locations`, `derived_facts`, `assumptions`) to each finding.

## Offline Benchmark

A reproducible, SHA-pinned local corpus and manual label set live under `benchmarks/`:

```bash
python3 benchmarks/run_benchmark.py
```

The benchmark runs **100% offline** against local workflows and never downloads or auto-labels unlabeled findings as true positives.

## Known Limitations

- Static YAML cannot measure job duration, run frequency, or real billing cost.
- Dynamic matrices (`${{ fromJson(...) }}`) are intentionally skipped by `CCG006` rather than guessed.
- External reusable workflows (`org/repo/.github/workflows/...@ref`) and external shell scripts (`./scripts/setup.sh`) are not fetched or inspected offline.
- Branch Protection / Required Status Check rules live in GitHub settings outside YAML; `CCG005` and `CCG006` flag this explicitly in `risk_notes` and `assumptions`.

## Development & Tests

```bash
pip install -e ".[dev]"
python3 -m pytest -v
python3 -m ruff check .
```

## License

Apache-2.0 — see [LICENSE](LICENSE).
