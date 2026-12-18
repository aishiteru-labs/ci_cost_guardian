# Using CI Cost Guardian 3.0

Install from the checkout with `python3 -m pip install .` on Python 3.11+. For tests use `python3 -m pip install -e ".[dev]"`.

## Local checks

```bash
ci-cost-guardian demo
ci-cost-guardian . --repository OWNER/REPO --verbose
ci-cost-guardian . --lang pt-BR --no-color
ci-cost-guardian . --patch > changes.diff
ci-cost-guardian . --format html > review.html
ci-cost-guardian . --format sarif > review.sarif
ci-cost-guardian . --plain
```

The shell handles redirection. Choose a fresh output path outside workflow directories. The scanner reads YAML only and never runs jobs. Symlinks are excluded. Use `--repository` to supply the checkout identity for CCG008. No Git metadata or remote lookup is required. See the [rule list](../README.md#capabilities) for Actions, GitLab CI and CircleCI.

Review each suggested timeout (60 minutes), retention period (7 days) and PR cancellation group against actual policy. Only unambiguous insertions are proposed. Each candidate file is parsed again in memory. A demo patch refers to the bundled sample by basename. Text diagnostics and skipped edits go to stderr. The six TSV columns are path, line, rule ID, severity, change risk and summary. Empty output is zero bytes. Exit codes are 0 for completion, 1 for a breached severity threshold and 2 for an invalid invocation or target. Inspect report errors separately.

## GitHub history and billing

The CLI checks `GITHUB_TOKEN`, `GH_TOKEN`, then `gh auth token` only for usage requests. Anonymous public access is limited to 60 requests/hour. Select `--public` separately for public repository pricing. The report shows the authentication source only.

Use `ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 14` for a 30-day projection. Choose 1–90 complete UTC days instead of explicit dates. Authenticated forecasts try organization billing and can fall back to the same owner's user scope. Set one explicit scope to bypass discovery or use `--no-billing` to skip the query. A missing price leaves the cost projection unknown. The signed calibration error compares the historical subtotal to positive gross billing and never adjusts the forecast.

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --since 2026-11-01 --until 2026-12-01 --format json
ci-cost-guardian . --with-usage --repo OWNER/REPO --since 2026-11-01 --until 2026-12-01 --billing-scope organization
```

Set `GITHUB_TOKEN` through a secret manager in the environment. Never pass it as a CLI argument. The optional provider uses HTTPS GET requests. Check that the local checkout matches `--repo`. History accepts a half-open UTC interval. Billing requires whole UTC days and separate access. Use `user` or `organization` for the owner, or `enterprise` with `--billing-account`. A 403 can leave usage available while billing is unavailable. Use text or JSON for these reports.

- **ObservedUsage** deduplicates attempts and jobs. A skipped job contributes nothing. Cancelled jobs with measured intervals count. Two simultaneous jobs lasting 61 seconds each yield 61 seconds of wall time, 122 job seconds and four rounded minutes.
- **EstimatedCost** uses the local versioned Decimal rate at job start. Inspect `estimated.evidence.metadata.lines` for SKUs, quantities and rates. Confirm rates before making financial decisions. Missing inputs can make the total null. `--public` models a public repository. Self-hosted infrastructure costs are excluded.
- **BilledCost** uses only attributable API items. Never treat `net_amount` as proof of payment. `effective_paid_amount` remains null without separate evidence.

Choose `--allowance-usd` or `--allowance-minutes` for the whole window. Legacy weights are 1 for Linux, 2 for Windows and 10 for macOS. Larger runners receive no legacy minute allowance. `--credits` applies after allowances up to the remaining amount. Balances do not renew automatically.

The provider requests up to 100 items per Actions page and defaults to ten pages per listing. Set `--max-pages` between 1 and 100. Shorten the window if results are truncated. Respect retry delays and inspect missing-data notes. Partial billing remains a subtotal. Live Billing API and GitHub Code Scanning uploads remain unverified.
