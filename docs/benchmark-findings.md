# CI Cost Guardian v2.0.0 • Offline findings

Run `python3 benchmarks/run_benchmark.py` from a checkout. The benchmark reads 66 pinned GitHub Actions files from [five repositories](../benchmarks/corpus.lock.json) and three [synthetic fixtures](../benchmarks/anti_patterns). It does not fetch external code.

**69 workflows • 0 parse errors • 208 emitted findings • 0 unlabeled findings**  
One local run took **397.7 ms**, including discovery and analysis. Timing varies by machine and file cache. The corpus has no GitLab, CircleCI, Gitea or Forgejo projects. Separate fixture tests exercise those parsers and discovery paths.

## Review results

| Rule | TP | FP | TN | FN | Uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| CCG001 | 14 | 0 | 2 | 0 | 11 |
| CCG002 | 0 | 0 | 1 | 0 | 0 |
| CCG003 | 76 | 0 | 0 | 0 | 2 |
| CCG004 | 53 | 0 | 1 | 0 | 0 |
| CCG005 | 1 | 0 | 3 | 0 | 0 |
| CCG006 | 2 | 0 | 4 | 0 | 0 |
| CCG007 | 3 | 0 | 2 | 0 | 4 |
| CCG008 | 40 | 0 | 6 | 0 | 0 |
| CCG009 | 3 | 0 | 0 | 0 | 0 |
| **Total** | **192** | **0** | **19** | **0** | **17** |

The [case ledger](../benchmarks/labels/corpus_labels.json) retains 44 prior labels. An AI agent reviewed the relevant YAML blocks for 181 additional cases, tagged `v1-agent`. The v2 review rechecked six internal calls and added three `v2-agent` labels for the explicit npm install commands in Express. This review has no independent human adjudication. Each case identifies a file, rule and location. TP means the reported configuration pattern is supported. A missing job timeout or retention override can be intentional. FP means the alert misses its intended scope. A previously flagged negative becomes TN if the detector now suppresses it. Two such fixes here cover FastAPI’s closed-only draft release and label-only issue management events.

Of 228 cases, 19 are negative controls with no current finding. One historical uncertain case no longer fires because Ruff checks local wheels with `--no-index --no-deps`. The other 16 uncertain cases are included in the 208 findings. Examples include PR-specific cancellation expressions and conditional runner choices. The review started with emitted findings and selected controls. It cannot measure corpus-wide recall or support general claims about precision. **Static YAML analysis does not prove dollar spend or historical savings.**

## Five examples from the pinned files

### Express • CCG006 • true positive

[ci.yml, lines 47–49](../benchmarks/workflows/expressjs__express/.github/workflows/ci.yml#L47)

```yaml
      matrix:
        os: [ubuntu-latest, windows-latest]
        node-version: [18, 19, 20, 21, 22, 23, 24, 25, 26]
```

Two systems times nine versions gives 18 combinations. The Markdown exclusion belongs to `push`. A pull request can still start the matrix. Check required status checks before filtering the workflow.

### FastAPI • CCG004 • true positive

[test.yml, lines 319–326](../benchmarks/workflows/tiangolo__fastapi/.github/workflows/test.yml#L319)

```yaml
      - name: Store coverage HTML
        id: coverage-html
        uses: actions/upload-artifact@v7.0.2
        with:
          name: coverage-html
          path: htmlcov
          if-no-files-found: error
          overwrite: true
```

The upload leaves `retention-days` to repository or organization policy. The workflow alone cannot establish the retention period.

### fzf • CCG008 • true positive

[release.yml, lines 64–65](../benchmarks/workflows/junegunn__fzf/.github/workflows/release.yml#L64)

```yaml
      - name: Run goreleaser
        uses: goreleaser/goreleaser-action@v7
```

The external action uses a version tag. Verify the upstream commit before pinning it. No tag resolution was attempted.

### Ruff • CCG008 • corrected negative

[ci.yaml, line 920](../benchmarks/workflows/astral-sh__ruff/.github/workflows/ci.yaml#L920)

```yaml
    uses: astral-sh/ruff/.github/workflows/publish-pull-request-report.yml@main # zizmor: ignore[unpinned-uses]
```

The branch can move, but the caller is itself `astral-sh/ruff`. The benchmark passes the repository identity from the pinned manifest. All six calls now count as true negatives. The 40 external findings still fire. Without an identity, the CLI cannot infer ownership from a filename.

### Express • CCG009 • true positives

[ci.yml, line 39](../benchmarks/workflows/expressjs__express/.github/workflows/ci.yml#L39)

```yaml
        run: npm install --ignore-scripts --include=dev
```

The lint job controls scripts and dependency groups. It does not explicitly enforce lockfile consistency. The [test job](../benchmarks/workflows/expressjs__express/.github/workflows/ci.yml#L71) and [legacy job](../benchmarks/workflows/expressjs__express/.github/workflows/legacy.yml#L55) each use bare `npm install`. These labels verify command syntax only. The benchmark does not inspect lockfiles or measure resolution drift.
