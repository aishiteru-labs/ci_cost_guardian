# Using CI Cost Guardian 4.0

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

Set `GITHUB_TOKEN` through a secret manager in the environment. Never pass it as a CLI argument. The optional provider uses HTTPS GET requests. Check that the local checkout matches `--repo`. History accepts a half-open UTC interval. Billing requires whole UTC days and separate access. Use `user` or `organization` for the owner, or `enterprise` with `--billing-account`. A 403 can leave usage available while billing is unavailable. Use text, JSON, standalone HTML or SARIF with explicit `--include-costs`.

- **ObservedUsage** deduplicates attempts and jobs. A skipped job contributes nothing. Cancelled jobs with measured intervals count. Two simultaneous jobs lasting 61 seconds each yield 61 seconds of wall time, 122 job seconds and four rounded minutes.
- **EstimatedCost** uses the local versioned Decimal rate at job start. Inspect `estimated.evidence.metadata.lines` for SKUs, quantities and rates. Confirm rates before making financial decisions. Missing inputs can make the total null. `--public` models a public repository. Self-hosted infrastructure costs are excluded.
- **BilledCost** uses only attributable API items. Never treat `net_amount` as proof of payment. `effective_paid_amount` remains null without separate evidence.

Choose `--allowance-usd` or `--allowance-minutes` for the whole window. Legacy weights are 1 for Linux, 2 for Windows and 10 for macOS. Larger runners receive no legacy minute allowance. `--credits` applies after allowances up to the remaining amount. Balances do not renew automatically.

The provider requests up to 100 items per Actions page and defaults to ten pages per listing. Set `--max-pages` between 1 and 100. Shorten the window if results are truncated. Respect retry delays and inspect missing-data notes. Partial billing remains a subtotal. Live Billing API and GitHub Code Scanning uploads remain unverified.

## Local edits

Use a POSIX checkout and pass its root directory. Both application and restoration print the diff to stderr before consent. JSON and SARIF keep a machine-readable stdout stream.

```bash
ci-cost-guardian . --patch
ci-cost-guardian . --apply --rules CCG001,CCG003 --backup-dir .private/backups
ci-cost-guardian . --rollback --backup-dir .private/backups
```

Type `yes` or `sim` to approve. Only use `--yes` when you already authorize all eligible changes. The CLI supports safe, unambiguous CCG003 and CCG004 insertions on Actions workflows. CCG001 stays preview-only. Release, deployment, publishing, environment, secret-bearing, reusable and privileged workflows are excluded conservatively. GitLab and CircleCI are analysis-only.

The default folder is `.ci-cost-guardian/backups/<batch>/`. Numbered backups preserve original bytes. The manifest maps them to paths, hashes and changes. The event file records each completed batch. Rollback verifies that current bytes equal the expected edited version, then restores the last outstanding batch. A conflicting edit stops the operation. Keep private backups outside version control and review any interrupted operation before continuing.

## Historical evidence

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --forecast-days 30 --save-forecast first.json
ci-cost-guardian . --history --repository OWNER/REPO
ci-cost-guardian . --reconcile
ci-cost-guardian . --compare first.json
```

A saved snapshot includes its observed window, collection time, currency and future half-open UTC interval `[forecast_start, forecast_end)`. This interval begins no earlier than the next full UTC day after collection. After it ends, supply those exact dates instead of the placeholders below.

```bash
ci-cost-guardian . --with-usage --repo OWNER/REPO --billing-scope organization \
  --since FORECAST_START --until FORECAST_END --compare first.json --format json
```

To retain actuals, collect the same dated window with `--save-forecast actuals.json` in place of `--compare first.json`. Then use `--compare first.json` offline. `--reconcile` looks for a matching earlier forecast for the latest window. Without one it reports the same-window estimate versus Billing. Saved projections require the same repository, currency and completed time window. Never compare the next 30 days with the past 30 days.

Only explicit saves write a snapshot and append local evidence to `.ci-cost-guardian/history/`. Choose a new relative JSON file. Without a collection, a save exports the latest snapshot or an unavailable record. Keep exports private. History uses the latest measurement per repository and UTC day and groups these by calendar month. The day count indicates coverage. A partial month is not a complete invoice. Records older than 48 hours are marked STALE on retrieval. This is a local freshness policy.

## What the error measures

- OBSERVED counts rounded job minutes. GitHub job intervals alone cannot establish a monetary charge. Observed cost stays null without evidence.
- ESTIMATED models compute by SKU, runner OS, public status, dates and balances. Self-hosted infrastructure is excluded. Individual job records include failures and retries. Their minutes are counted once. The daily projections for these categories are descriptive subsets.
- BILLED uses matching GitHub Actions line items. Net is separate from gross, discount, list-price estimate and proof of payment. Storage includes directly labeled artifact and cache charges. Unattributed account totals stay out. No storage rows means storage cost is unknown.
- RECONCILED indicates a comparable pair. Difference is prediction minus actual. Percentage error is `abs(prediction - actual) / actual × 100`. A zero denominator leaves the percentage undefined. PARTIAL, STALE and UNAVAILABLE block a complete comparison. No measured before/after experiment means no savings claim.

The model uses matching weekdays in the previous 28 days when at least 21 days of estimates are available. It applies the historical compute net-to-gross ratio only with complete prior rows and no explicit balances, avoiding duplicate discounts. The fallback is a linear projection. Explicit credits and allowances affect the training window. A renewal, future tariff change, new workflow or changing runner mix can invalidate that pattern. Storage is projected from its own recorded net costs. The combined projection stays unknown when storage or compute lacks coverage.

A rolling backtest trains on at least 14 earlier days and predicts one later day at a time. It reports the arithmetic mean of absolute percentage errors (MAPE) over positive comparable daily compute net amounts. Confidence is high at ≤10%, medium above 10% through 20%, and low above 20%. Incomplete evidence, missing denominators or fewer than seven test days force low confidence. These are policy thresholds. Daily MAPE does not establish accuracy for a future monthly invoice. Use saved forecasts for a prospective comparison.

## Budget gates and reports

All six limits are optional and require `--forecast-days`. The CLI options are `--max-projected-minutes`, `--max-projected-usd`, `--max-observed-minutes`, `--max-billed-usd`, `--max-storage-usd` and `--max-total-usd`. The last four apply to the observed window. Total covers directly attributable Actions items, not an entire account. A zero limit permits only zero and has no percentage. Missing or incomplete official data cannot pass a billing limit. A breach produces exit 1 only with `--fail-on-budget`. No cancellation API is used.

Static JSON keeps the previous keys. Usage JSON includes `cost_analysis.evidence`. History-only reports use `evidence`. Local edits add `changes`. SARIF puts additional data under `runs[0].properties.ciCostGuardian` and requires `--include-costs` for financial output. The HTML file renders a summary and expandable evidence. Treat both as sensitive.

See [Action configuration](action.md) and [online deployment](online.md).
