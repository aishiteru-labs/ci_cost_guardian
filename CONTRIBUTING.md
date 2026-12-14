# Contributing to CI Cost Guardian

Thank you for helping improve CI Cost Guardian!

## Principles

- **Read-only by default:** Analysis rules must never modify user workflow files.
- **Explainable & honest:** Every rule must state its `category`, `confidence`, `line_number`, and exact `evidence`. Avoid presenting YAML-only heuristics as guaranteed financial savings.
- **False-positive tests required:** Every new rule or bug fix must include both positive tests and false-positive guard tests in `tests/`.

## Development Setup

```bash
pip install -e ".[dev]"
pytest -v
ruff check .
```

## Adding a New Rule

1. Create a module under `src/ci_cost_guardian/rules/` implementing the `Rule` protocol (`rules/base.py`).
2. Register the rule in `src/ci_cost_guardian/rules/__init__.py`.
3. Add unit tests covering normal cases, edge expressions (`${{ ... }}`), and false-positive guards.
