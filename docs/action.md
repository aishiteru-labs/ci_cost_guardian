# GitHub Action

The composite Action analyzes a checkout with Bash, Python 3.11+ and PyYAML 6.0.1+. Prepare these on the runner. Use the tagged reference below after publication, or `uses: ./` to test this checkout.

```yaml
permissions:
  contents: read
  actions: read
steps:
  - uses: actions/checkout@v7
    with:
      persist-credentials: false
  - uses: aishiteru-labs/ci_cost_guardian@v4.0.0
    with:
      target: .
      format: html
      forecast-days: "30"
      max-observed-minutes: "1000"
      fail-on-budget: "false"
```

The limit above is illustrative. Remove the three forecast and budget inputs for a static offline scan. No workflow edits, cancellation, automatic report upload or token arguments are supported. Usage requests take the token from the runner environment or the workflow token. A default workflow token may lack Billing permission. Missing billing evidence is not zero.

Budget input names match CLI options without the leading dashes. See the [input table](../README.md#action-inputs). Set `include-costs: "true"` only for financial SARIF in a controlled destination. The `html-file` and `sarif-file` outputs are workspace-relative paths. Static SARIF is preferable for Code Scanning. Forecast summaries can contain sensitive amounts. Review who can see the job before enabling usage.
