# GitHub Actions

`pr-risk` can produce PR-friendly reports from a GitHub Actions workflow. It is
a CLI tool, not a GitHub App, and does not post PR comments automatically.
Reports can appear on the workflow run page or be downloaded as artifacts.

> **Hosted CI verification:** The documented GitHub Actions workflow patterns
> below—including `--diff-mode merge-base`, trusted `--config-ref`, Markdown
> `GITHUB_STEP_SUMMARY` output, JSON schema validation against
> [`docs/schemas/report-v1.schema.json`](schemas/report-v1.schema.json),
> `if: always()` JSON artifact upload after a `--ci --fail-on` exit code `1`,
> and `--explain` graceful fallback—are continuously verified on GitHub-hosted
> `ubuntu-latest` runners in
> [`.github/workflows/verify-pr-risk-ci.yml`](../.github/workflows/verify-pr-risk-ci.yml).
>
> **Security:** Before enabling `--run-checks`, `--explain`, or CI gates on
> public repositories, read the [Security & Threat Model](security.md) (fork
> PRs, `pull_request_target` hazards, trusted config enforcement, and untrusted
> Markdown rendering defenses).

## Basic PR workflow

Save this as `.github/workflows/pr-risk.yml` in the repository being analyzed:

```yaml
name: pr-risk
on:
  pull_request:

permissions:
  contents: read

jobs:
  pr-risk:
    runs-on: ubuntu-latest
    defaults:
      run:
        shell: bash
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.13"
      - name: Install pr-risk
        run: >-
          python -m pip install
          "git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
      - name: Write Markdown summary
        shell: bash
        env:
          BASE_REF: origin/${{ github.base_ref }}
        run: >-
          pr-risk analyze --repo . --base "$BASE_REF"
          --diff-mode merge-base --config-ref "$BASE_REF"
          --format markdown | tee -a "$GITHUB_STEP_SUMMARY"
```

The package is not published on PyPI yet. For integration into other C++/CMake
repositories, install from the pinned `v0.9.0` Git tag above for `pr-risk
analyze`. Features added ahead of `v1.0.0` (`pr-risk doctor`, `pr-risk init`,
`pr-risk config validate`, `schema_version: "1.0"`, and report-rendering
hardening) live on `main` (pin to a `main` commit SHA or `v1.0.0` once
tagged). `python -m pip install -e .` is appropriate only when the checked-out
repository is `pr-risk` itself.

`fetch-depth: 0` fetches the history and branch refs needed for the comparison.
Passing `BASE_REF: origin/${{ github.base_ref }}` through `env:` avoids shell
expression interpolation and selects the PR's target branch instead of assuming
its name. `--diff-mode merge-base` compares strictly from the Git merge-base to
`HEAD`, isolating PR-introduced changes even when the target branch has moved
ahead. `--config-ref "$BASE_REF"` loads `.pr-risk.toml` from the trusted target
branch instead of the PR checkout so a PR cannot weaken its own policy weights,
thresholds, or CI settings. Local runs continue to default to
`--diff-mode working-tree` (`git diff BASE`).

To check runner prerequisites or validate `.pr-risk.toml` in CI, you can also
run `pr-risk doctor --repo .` and
`pr-risk config validate --repo . --config-ref "$BASE_REF"` (for repositories
that commit a `.pr-risk.toml`). To bootstrap a starter config locally without
running build commands, run `pr-risk init --repo .`.

`--format markdown` writes the report to stdout, including the deterministic
risk score (and `uncapped_score` when capped), recommendation, reasons,
structured `Evidence` table (`ID`, `Kind`, `Rule`, `Points`, `Confidence`,
`Location`, `Observation`), changed files, diff stats, and patch signals. `tee`
both shows it in the job log and appends it to `GITHUB_STEP_SUMMARY`, which
GitHub renders on the run summary page. Writing a summary requires no API call
or additional token. Explicit `shell: bash` enables `pipefail`, preserving
analysis failures through the pipeline to `tee`.

## CI thresholds and exit codes

To fail on HIGH risk, add this step after installation:

```yaml
- name: Enforce risk threshold
  env:
    BASE_REF: origin/${{ github.base_ref }}
  run: >-
    pr-risk analyze --repo . --base "$BASE_REF"
    --diff-mode merge-base --config-ref "$BASE_REF"
    --ci --fail-on high
```

`--ci` controls the exit status; it does not change the report format or run
build/test commands. The default format remains text. Add `--format markdown`
or `--format json` when needed. The report is emitted before the threshold
determines the exit status.

| Option | Fails for |
| --- | --- |
| `--fail-on never` | No risk level; analysis/configuration errors can still fail |
| `--fail-on medium` | MEDIUM and HIGH |
| `--fail-on high` | HIGH |

Without `--fail-on`, `--ci` reads `[ci].fail_on` from `.pr-risk.toml`, defaulting
to `never` when absent. An explicit `--fail-on` overrides that setting. Set the
threshold explicitly in the workflow to keep it independent of PR config.
`--fail-on` without `--ci` is rejected.

| Exit code | Meaning |
| --- | --- |
| `0` | Analysis succeeded and the selected threshold did not fail |
| `1` | Risk met or exceeded the threshold, or a handled Git, configuration, or runner validation error occurred |
| `2` | Argument parsing/validation failed (e.g., `--fail-on` without `--ci`, `--head` without `--diff-mode merge-base`, or `--config` with `--config-ref`) |

Failed or timed-out configured build/test commands are execution evidence
used in risk scoring, not necessarily fatal CLI errors. With `--ci`, they
fail the CLI only when the final risk level reaches the selected threshold.
For example, a missing Docker executable is recorded as a failed command;
it does not automatically make `--ci --fail-on high` return `1`. Without
`--ci`, completed analysis returns `0` regardless of risk level or failed
configured checks.

Handled Git errors, configuration errors (invalid TOML, invalid policy/execution
values, missing explicit `--config` files, or invalid `--config-ref` refs), and
runner validation errors return exit code `1` and write a structured `error: ...`
message to stderr without a Python traceback. Inspect the report and stderr to
distinguish analysis or configuration errors from a risk threshold failure.
Successful stdout contains only the requested report; captured build/test stdout
and stderr are neither printed nor serialized into reports.

## Keep JSON artifacts when the threshold fails

Replace the summary step with the following steps, or add them after it.
Generate the JSON report before enforcing the threshold:

```yaml
- name: Write JSON report
  env:
    BASE_REF: origin/${{ github.base_ref }}
  run: >-
    pr-risk analyze --repo . --base "$BASE_REF"
    --diff-mode merge-base --config-ref "$BASE_REF"
    --format json > pr-risk.json
- name: Enforce risk threshold
  env:
    BASE_REF: origin/${{ github.base_ref }}
  run: >-
    pr-risk analyze --repo . --base "$BASE_REF"
    --diff-mode merge-base --config-ref "$BASE_REF"
    --ci --fail-on high
- name: Upload JSON report
  uses: actions/upload-artifact@v4
  if: always()
  with:
    name: pr-risk
    path: pr-risk.json
    if-no-files-found: warn
```

`if: always()` lets the upload run even when the earlier threshold step fails.
Without it, the existing report would not be uploaded when it matters most.
An artifact cannot provide a valid report if analysis itself failed before
producing one.

The emitted JSON on `main` / upcoming `v1.0.0` conforms to the versioned v1.0
contract (`schema_version: "1.0"`) formally defined in
[`docs/schemas/report-v1.schema.json`](schemas/report-v1.schema.json).

## Docker checks on trusted branches or internal PRs

Security warning: without `--config` or `--config-ref`, `.pr-risk.toml` is
read from the PR's own checkout, so a PR can define arbitrary build/test
commands. Even with `--config-ref`, build/test commands still execute code from
the PR checkout (such as `CMakeLists.txt` and C++ test binaries). Do not use
`--run-checks` on untrusted PRs, including forks. Never combine `--run-checks`
with `pull_request_target`. Use it only on trusted branches or internal PRs
whose authors and repository configuration you trust. Docker execution does not
make untrusted commands safe: the repository is mounted writable, and Docker
is not a complete security sandbox.

For a workflow restricted to trusted PRs, replace the summary step with:

```yaml
- name: Run trusted checks and write summary
  shell: bash
  env:
    BASE_REF: origin/${{ github.base_ref }}
  run: |
    pr-risk analyze --repo . --base "$BASE_REF" \
      --diff-mode merge-base --config-ref "$BASE_REF" \
      --run-checks --executor docker --format markdown \
      --ci --fail-on high | tee -a "$GITHUB_STEP_SUMMARY"
```

This step has no trust filter of its own. Restrict the workflow to trusted
contributors before adding it; being an internal PR alone is not a security
guarantee.

GitHub-hosted `ubuntu-latest` runners provide Docker. Set `docker.image` in
`.pr-risk.toml`; the image must contain `sh`, CMake, the compiler, and every
other tool your configured build/test commands need. For example:

```toml
[commands]
build = "cmake -S . -B build && cmake --build build"
test = "ctest --test-dir build --output-on-failure"

[execution]
timeout_seconds = 300
executor = "docker"

[docker]
image = "my-cpp-cmake-image:latest"
workdir = "/workspace"
```

Replace the image name with your available build image. `pr-risk` does not
build images automatically. CLI `--executor docker` overrides the executor,
but does not supply or replace the image configuration. Failed or timed-out
checks contribute to the existing execution-aware risk score; `--ci` applies
the risk threshold to that final score.

## Optional advisory AI evidence summaries (`--explain`)

`pr-risk` can optionally append a non-authoritative
`AI Evidence Summary (Advisory)` section grounded in the deterministic
`evidence` items. This feature is off by default and requires installing the
`[llm]` extra (`httpx`) plus setting an API key secret:

```yaml
- name: Install pr-risk with optional LLM support
  run: >-
    python -m pip install
    "pr-risk[llm] @ git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
- name: Write Markdown summary with advisory explanation
  shell: bash
  env:
    BASE_REF: origin/${{ github.base_ref }}
    PR_RISK_LLM_API_KEY: ${{ secrets.PR_RISK_LLM_API_KEY }}
    # Optional overrides:
    # PR_RISK_LLM_MODEL: gpt-4o-mini
    # PR_RISK_LLM_BASE_URL: https://api.openai.com/v1
    # PR_RISK_LLM_TIMEOUT: "20"
  run: >-
    pr-risk analyze --repo . --base "$BASE_REF"
    --diff-mode merge-base --config-ref "$BASE_REF"
    --format markdown --explain | tee -a "$GITHUB_STEP_SUMMARY"
```

Privacy, security, and CI guarantees for `--explain`:

- **Minimized data only:** `pr-risk` sends only a minimized JSON payload
  containing the deterministic score/level/recommendation, diff stats, sanitized
  changed file paths, prioritized structured `evidence` items, and high-level
  execution status (`passed`/`failed`/`timed_out`/`skipped`/`not_configured`).
  It never sends raw repository source code, raw unified diffs, configured
  build/test command strings, or captured build/test stdout/stderr.
- **Advisory and CI-invariant:** `--explain` never modifies `score`,
  `uncapped_score`, `level`, `recommendation`, `evidence`, or `--ci --fail-on`
  exit status. Requests pass zero tools to the model, and every claim must cite
  valid deterministic evidence IDs.
- **Graceful fallback (including fork PRs):** On `pull_request` events from
  forks, GitHub withholds repository secrets, so `PR_RISK_LLM_API_KEY` is empty.
  `pr-risk` degrades cleanly: it still emits the full deterministic report with
  an `unavailable` advisory notice and preserves the deterministic exit code.
  Never use `pull_request_target` to expose API keys to untrusted PRs.
- **Endpoint key scoping:** `OPENAI_API_KEY` is used as a fallback only for the
  default `https://api.openai.com/v1` endpoint. For custom OpenAI-compatible
  endpoints (`PR_RISK_LLM_BASE_URL`), set `PR_RISK_LLM_API_KEY` explicitly;
  non-loopback endpoints must use `https://`.

## References

- [pr-risk Security & Threat Model](security.md)
- [pr-risk v1.0 JSON Report Schema](schemas/report-v1.schema.json)
- [Hosted GitHub Actions verification workflow](../.github/workflows/verify-pr-risk-ci.yml)
- [Checkout history and PR checkout behavior](https://github.com/actions/checkout)
- [GitHub job summaries](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#adding-a-job-summary)
- [Workflow shell and failure behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
- [GitHub-hosted Ubuntu tools](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md)
