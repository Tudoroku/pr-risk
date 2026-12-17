# pr-risk

`pr-risk` is a Python CLI tool for deterministic PR risk analysis in C++/CMake repositories.

It compares local changes against a base Git reference, collects changed file paths, diff statistics, and selected patch signals from Git, and calculates a deterministic risk score backed by structured evidence. Reports include changed files, diff statistics, patch signals, the score (`score` and `uncapped_score`), the risk level, the recommendation, structured evidence items, and the reasons.

The current version is v0.9.0.

- Command-line analysis for local and CI workflows.
- Deterministic scoring based on changed file paths and diff churn.
- C++ source/header and CMake file awareness.
- Heuristic C++/CMake patch signal detection.
- Execution-aware risk scoring from configured build/test commands.
- Test-file detection for common test naming patterns.
- Text, JSON, and Markdown output with analyzed commit and config-source metadata.
- CI fail thresholds and GitHub Actions/GitLab CI integration guides.
- Configurable team weights, risk-level thresholds, and source-file score limit.
- Trusted configuration sources (`--config` / `--config-ref`) independent of the PR checkout.
- Explicit merge-base comparison mode (`--diff-mode merge-base`, `--head`) alongside local working-tree analysis.
- Structured deterministic `evidence` items with stable IDs and `uncapped_score` accounting across text, Markdown, and JSON reports.
- Formal versioned JSON Schema (`schema_version: "1.0"`, [`docs/schemas/report-v1.schema.json`](docs/schemas/report-v1.schema.json)) and hardened untrusted content rendering across Markdown, terminal text, and JSON ([Security & Threat Model](docs/security.md)).
- Developer ergonomics subcommands: `pr-risk init`, `pr-risk config validate`, and `pr-risk doctor`.
- Optional, non-authoritative AI evidence summaries (`--explain`) via an isolated `pr-risk[llm]` extra that degrades gracefully without affecting deterministic scoring or CI status.

## Quickstart

Get started on a C++/CMake repository in a few commands:

### 1. Install `pr-risk`

To use the full `v1.0.0` workflow shown below (`doctor`, `init`, `config validate`, `schema_version: "1.0"`, and hardened report rendering), install from `main` (or a local checkout with `pip install -e ".[dev]"`) until `v1.0.0` is tagged:

```bash
pip install "git+https://github.com/Tudoroku/pr-risk.git@main"
```

*(For the last tagged release supporting `pr-risk analyze` only, pin `@v0.9.0`. Add the `[llm]` extra only if you plan to use optional `--explain` summaries.)*

### 2. Check your environment (`pr-risk doctor`)

```bash
pr-risk doctor --repo .
```

`pr-risk doctor` verifies required prerequisites (Python `>=3.11`, `git`, and a healthy Git working tree) and reports optional readiness for Docker (`--executor docker`) and LLM explanations (`--explain`) without printing secret values or executing build/test commands.

### 3. Generate and validate `.pr-risk.toml` (`pr-risk init` & `config validate`)

```bash
pr-risk init --repo .
pr-risk config validate --repo .
```

`pr-risk init` safely inspects `CMakePresets.json` / `CMakeUserPresets.json` (pure JSON parsing, no commands executed) and writes a commented starter `.pr-risk.toml` with `[commands]` commented out until you review them. Pass `--force` to overwrite an existing file.

`pr-risk config validate` checks TOML syntax, section/key allowlists, `[policy]` ranges, `[execution]`, `[docker]`, and `[ci]` settings. In CI, validate directly from a trusted ref with:

```bash
pr-risk config validate --repo . --config-ref origin/main
```

### 4. Run risk analysis locally and in CI

Analyze uncommitted/branch changes against `main` locally:

```bash
pr-risk analyze --repo . --base main
```

Analyze strictly PR-introduced commits in CI using a trusted base-branch policy, Markdown output, and a CI risk gate:

```bash
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main --format markdown --ci --fail-on high
```

Emit schema-validated JSON (`schema_version: "1.0"`, see [`docs/schemas/report-v1.schema.json`](docs/schemas/report-v1.schema.json)):

```bash
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main --format json > pr-risk.json
```

**Next steps:**
- [GitHub Actions integration guide](docs/github-actions.md) (verified on hosted GitHub Actions runners)
- [GitLab CI integration guide](docs/gitlab-ci.md) (syntax- and behavior-verified)
- [Security & Threat Model](docs/security.md) (fork PRs, `pull_request_target`, `--config-ref`, Docker mounts, `--explain`, and report rendering defenses)
- [Troubleshooting](#troubleshooting)

## Current Risk Signals

Risk scoring is deterministic and based on changed file paths, diff statistics, and heuristic patch signals:

- CMake/build files: `CMakeLists.txt` and `*.cmake` add build-system risk.
- C++ header/API files: `.h`, `.hh`, `.hpp`, and `.hxx` add API risk.
- C/C++ source files: `.c`, `.cc`, `.cpp`, and `.cxx` add implementation risk, capped across changed source files.
- Directory-aware signals: top-level `src/` and `lib/` indicate production code, `include/` indicates public API, `cmake/` indicates build configuration, and `third_party/` or `vendor/` indicate vendored dependencies.
- Test-file detection: paths under `tests/`, filenames starting with `test_`, and common `_test` suffixes count as test changes.
- Docs-only changes: documentation files under `docs/`, README files, `.md`, and `.markdown` changes (excluding CMake/C++ build, header, and source files) bypass static file, churn, and missing-tests penalties; execution failures/timeouts still apply when `--run-checks` is used.
- Churn-aware scoring: large total line churn increases risk at fixed thresholds.
- File-count scoring: broad changes across many files increase risk at fixed thresholds.
- v0.5.0 execution-aware scoring: configured build/test results can add risk when `--run-checks` is used.
- v0.6.0 Docker-based execution: configured checks can run through Docker when selected.

Diff statistics are parsed from Git numstat output and include:

- files changed
- lines added
- lines deleted
- total churn
- binary files changed

## Patch Signals

v0.3.0 adds heuristic C++/CMake patch signals. Patch extraction uses Git unified diff.

CMake patch signal detection covers added or removed patch lines containing:

- `add_library`
- `add_executable`
- `target_link_libraries`
- `target_include_directories`
- `target_compile_options`
- `target_compile_definitions`
- `find_package`

Header/API-like patch detection covers:

- class declarations
- struct declarations
- enum declarations
- simple function declarations
- trailing return type declarations

Patch signals affect risk scoring conservatively at the category level. They are heuristics only: `pr-risk` is not a compiler, does not perform full C++ parsing, does not perform ABI analysis, and does not prove breaking changes.

## Execution-Aware Scoring

v0.5.0 adds execution-aware risk scoring for configured local build/test commands.

Execution penalties:

- Build failed: `+30`
- Tests failed: `+25`
- Build timed out: `+20`
- Tests timed out: `+20`
- Timeouts are not double-counted as failures.
- Tests skipped because the build failed or timed out do not receive a test penalty.
- Execution not run, or no commands configured, means no execution penalty.
- The final score remains capped at `100`.

A failing configured command is evidence, not proof that the PR itself is wrong.

Recommendations:

- `do_not_merge_until_build_passes`: build command failed.
- `do_not_merge_until_tests_pass`: test command failed.
- `investigate_execution_timeout`: build or test command timed out.
- `require_senior_review`: risk level is `HIGH`.
- `careful_review`: risk level is `MEDIUM`.
- `normal_review`: risk level is `LOW`.

## v0.6.0

v0.6.0 adds Docker-based execution for configured checks. The local executor remains the default, and normal local execution still exists.

Use `--executor local` to run configured checks through the local system shell:

```bash
pr-risk analyze --repo . --base main --run-checks --executor local
```

Use `--executor docker` to run configured checks in Docker:

```bash
pr-risk analyze --repo . --base main --run-checks --executor docker
```

Executor settings can also be configured in `.pr-risk.toml`:

```toml
[commands]
build = "cmake --build build"
test = "ctest --test-dir build --output-on-failure"

[execution]
timeout_seconds = 300
executor = "docker"

[docker]
image = "my-cpp-cmake-image:latest"
workdir = "/workspace"
```

- `[execution].executor` is optional and defaults to `local`.
- `docker.image` is required when the selected executor is `docker`.
- `docker.workdir` is optional.
- CLI `--executor` overrides only the configured executor.
- CLI `--executor` does not replace `docker.image` or `docker.workdir`.
- Docker must be installed and running for Docker execution.
- The Docker image must contain the needed build/test tools.
- Docker improves execution separation but is not perfect security sandboxing.
- stdout/stderr are still captured internally but are not printed or serialized in reports.
- Automatic Docker image building is not implemented yet.

## Architecture

- `cli.py`: command-line arguments, orchestration, and output format selection, including JSON rendering.
- `git_diff.py`, `diff_stats.py`, `patch.py`: Git diff, numstat, and unified patch extraction.
- `cmake_analysis.py`, `api_change.py`: heuristic CMake and header/API patch signal detection.
- `risk.py`, `recommendation.py`: deterministic risk scoring, structured `EvidenceItem` generation, and merge/review recommendation policy.
- `config.py`, `init_config.py`, `doctor.py`, `runner.py`, `docker_runner.py`: `.pr-risk.toml` loading/validation, starter config generation (`init`), environment diagnostics (`doctor`), and optional local/Docker check execution.
- `report.py`, `markdown_report.py`: hardened terminal text and Markdown report rendering.
- `llm_provider.py`, `llm_summary.py`: optional, isolated LLM provider adapter and advisory evidence-summary contract (only imported when `--explain` is passed).

## Installation

Local development install (deterministic core):

```bash
pip install -e ".[dev]"
```

Local development install with optional `--explain` LLM support (`httpx`):

```bash
pip install -e ".[dev,llm]"
```

Pinned Git release install (deterministic core):

```bash
pip install "git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
```

Pinned Git release install with optional `--explain` LLM support (`httpx`):

```bash
pip install "pr-risk[llm] @ git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
```

## Running Tests

```bash
python -m pytest
```

## Running the CLI

```bash
pr-risk doctor --repo .
pr-risk init --repo .
pr-risk config validate --repo .
pr-risk config validate --repo . --config-ref origin/main
pr-risk analyze --repo . --base main
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main
pr-risk analyze --repo . --base main --format json
pr-risk analyze --repo . --base main --format markdown
pr-risk analyze --repo . --base main --explain
pr-risk analyze --repo . --base main --run-checks
pr-risk analyze --repo . --base main --run-checks --executor local
pr-risk analyze --repo . --base main --run-checks --executor docker
pr-risk --version
```

By default, analysis uses `--diff-mode working-tree` (`git diff <base>`), reads `.pr-risk.toml` from the repository checkout when present, does not run local commands, and does not contact any external LLM provider. Use `--run-checks` to add configured build/test execution evidence and `--explain` to append an optional advisory AI evidence summary.

## v0.9.0: Structured Evidence & Optional AI Explanations (`--explain`)

### Structured Deterministic Evidence

Every scoring contribution maps to a deterministic `EvidenceItem` in `evidence`, paired with `uncapped_score` (the exact sum of all `evidence[].points` before capping `score` at `100`):

- **`id` conventions:** Stable per-category prefix plus a zero-padded 3-digit sequence number (`PREFIX-001`, `PREFIX-002`, ...):
  - `CMAKE-NNN`: CMake file changes, individual CMake patch observations, and CMake patch scoring items.
  - `API-NNN`: C++ header/API file changes, individual header patch observations, and API patch scoring items.
  - `SRC-NNN`: C/C++ source implementation file changes.
  - `DIR-NNN`: Sensitive top-level directory changes (`src/`, `lib/`, `include/`, `cmake/`, `third_party/`, `vendor/`).
  - `TEST-NNN`: Missing test-file change signal.
  - `DIFF-NNN`: Large diff churn and many-files-changed thresholds.
  - `EXEC-NNN`: Configured build/test failure and timeout penalties.
- **`kind`:** `"scoring"` (contributes `points` to `uncapped_score`) or `"observation"` (`points: 0`, granular patch-level detail referenced from scoring items via `related_ids`).
- **`confidence`:** `"deterministic"` (file-path, directory, and numstat rules), `"heuristic"` (missing-tests and CMake/API patch signals), or `"execution"` (configured build/test results).
- **`file`, `old_file`, `old_lines`, `new_lines`:** File-level or hunk-line-level provenance where applicable (`null` / `[]` for PR-wide or multi-file aggregate rules).

### Optional Advisory AI Explanations (`--explain`)

Pass `--explain` to append an advisory summary grounded strictly in the deterministic `evidence` list. AI explanations are **off by default** and require the optional `[llm]` extra (`httpx>=0.27`):

```bash
pip install -e ".[llm]"
export PR_RISK_LLM_API_KEY="your-api-key"
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --explain
```

Provider configuration uses environment variables:

| Environment variable | Default | Purpose / Validation |
| --- | --- | --- |
| `PR_RISK_LLM_API_KEY` | *(unset)* | Primary API key for the configured provider (required for custom endpoints). |
| `OPENAI_API_KEY` | *(unset)* | Fallback API key used **only** when `PR_RISK_LLM_PROVIDER=openai` and `PR_RISK_LLM_BASE_URL` is the default `https://api.openai.com/v1` endpoint (never forwarded to custom URLs). |
| `PR_RISK_LLM_PROVIDER` | `openai` | Provider adapter (`openai` OpenAI-compatible Chat Completions). |
| `PR_RISK_LLM_MODEL` | `gpt-4o-mini` | Non-empty model identifier. |
| `PR_RISK_LLM_BASE_URL` | `https://api.openai.com/v1` | Endpoint base URL. Must use `https://` (`http://` is allowed only for `localhost`, `127.0.0.1`, or `::1`) and must not contain embedded credentials. |
| `PR_RISK_LLM_TIMEOUT` | `20` | Total request deadline in seconds (`0 < timeout <= 120`). |
| `PR_RISK_LLM_MAX_TOKENS` | `600` | Completion token cap (`1`–`2000`). |
| `PR_RISK_LLM_MAX_INPUT_CHARS` | `12000` | Character budget for the minimized user prompt (`500`–`50000`). |

### Privacy Boundaries & Non-Authoritative Guardrails

- **Minimized outbound payload (only when `--explain` is passed):** `pr-risk` sends only a minimized structured JSON payload wrapped in `<untrusted_pr_evidence>` delimiters containing `score`, `uncapped_score`, `level`, `recommendation`, `diff_stats`, sanitized/truncated `changed_files` (up to `50` entries, `240` chars per text field), prioritized/sanitized `evidence` items (up to `60`, preserving execution and scoring items ahead of observations within `PR_RISK_LLM_MAX_INPUT_CHARS`), truncation counters (`changed_files_truncated`, `evidence_truncated`), and high-level execution status (`run`, `executor`, `build_status`, `test_status`, `test_skip_reason`). Best-effort control-character stripping, delimiter escaping, and common secret-prefix redaction are applied as defense-in-depth.
- **Never sent to external LLM providers:** Raw repository source code, raw unified Git diffs/patches, captured build/test `stdout`/`stderr`, configured shell command strings (`[commands].build` / `[commands].test`), and local secrets/credentials.
- **Zero-tool & strict citation contract:** Requests pass no tools or functions to the model. When deterministic `evidence` is present, every claim in `reviewer_focus_areas`, `potential_regression_hypotheses`, and `suggested_tests` must cite valid deterministic `evidence` IDs present in the analyzed payload; unknown or fabricated IDs are always rejected.
- **Advisory only — never authoritative:** AI summaries are qualitative review aids, not formal verification, not ABI analysis, and never score determinants. Enabling `--explain`, disabling it, or hitting an LLM error never changes `score`, `uncapped_score`, `level`, `recommendation`, `reasons`, `evidence`, or `--ci` exit status.
- **Graceful degradation:** If `httpx` is not installed, credentials or env settings are missing/invalid, the provider times out or returns HTTP/network errors, or the response fails strict JSON/evidence-ID validation, `pr-risk` still emits the full deterministic report with an explicit `unavailable` advisory notice (`error_type`: `configuration`, `timeout`, `provider`, `response`, or `unexpected`) and exits using only the deterministic CLI/CI rules.

## v0.8.1: Reliability & Trust

v0.8.1 hardens policy integrity, Git comparison correctness, cross-platform CI, and packaging before LLM integration:

- **Trusted configuration sources:** Pass `--config <path>` to load `.pr-risk.toml` from an explicit external file, or `--config-ref <ref>` (for example `origin/main`) to read `.pr-risk.toml` directly from a trusted Git ref via `git show`. In trusted mode, a PR modifying `.pr-risk.toml` cannot lower weights, raise thresholds, weaken `[ci].fail_on`, or inject `[commands]`. Passing both `--config` and `--config-ref` fails with exit code `2`.
- **Merge-base comparison mode:** Pass `--diff-mode merge-base` (and optional `--head <ref>`, default `HEAD`) to analyze strictly changes introduced since `git merge-base <base> <head>`, isolating PR changes even when `<base>` has moved ahead. `--head` requires `--diff-mode merge-base`.
- **Analyzed commit & config metadata:** JSON, terminal text, and Markdown reports include `diff_mode`, resolved `base_sha`, `head_sha`, `merge_base_sha` (in `merge-base` mode), and `config_source` (`default`, `checkout`, `file`, or `git-ref`).
- **Hardened Git parsing:** Handles renames, deletions, quoted/UTF-8 paths, spaces, `" b/"` substrings, binary files, hunk line numbers, and nested `subdir/CMakeLists.txt` patch signals.

## v0.7.0: CI/PR Integration Output

v0.7.0 adds Markdown reports, CI mode, and fail thresholds. JSON output and local/Docker execution remain supported.

```bash
pr-risk analyze --repo . --base main --format markdown
pr-risk analyze --repo . --base main --ci --fail-on high
```

`--ci` controls exit status without changing the selected report format or automatically running configured build/test checks. Add `--run-checks` explicitly to include execution evidence.

Threshold priority is CLI `--fail-on`, then `[ci].fail_on` in `.pr-risk.toml`, then the default `never`. `--fail-on` requires `--ci`.

| Threshold | Risk levels that fail CI |
| --- | --- |
| `never` | None; analysis/configuration errors can still fail |
| `medium` | MEDIUM and HIGH |
| `high` | HIGH |

Reaching the threshold returns exit code `1`; argument validation errors return `2`. Failed configured checks affect risk scoring and only fail CI when the final risk reaches the selected threshold. Tool/configuration failures follow separate error paths; see the guides for details.

See the [GitHub Actions guide](docs/github-actions.md) for PR workflows with Markdown step summaries, JSON artifacts, CI fail thresholds, and trusted Docker execution checks. Documented GitHub Actions workflow patterns (`--diff-mode merge-base`, `--config-ref`, `GITHUB_STEP_SUMMARY`, JSON schema validation, `if: always()` artifact upload on threshold failure, and `--explain` graceful fallback) are continuously verified on GitHub-hosted runners in [`.github/workflows/verify-pr-risk-ci.yml`](.github/workflows/verify-pr-risk-ci.yml).

See the [GitLab CI guide](docs/gitlab-ci.md) for merge request pipelines with Markdown and JSON artifacts, CI fail thresholds, and Docker runner requirements. GitLab CI examples are syntax- and behavior-verified in automated tests and CI; direct execution on GitLab.com hosted runners has not yet been performed.

See the [Security & Threat Model](docs/security.md) before enabling CI gates, `--run-checks`, or `--explain` on repositories that accept external PRs.

## Configuration

v0.4.0 introduced configured build/test execution evidence through `.pr-risk.toml`. v0.5.0 uses that execution evidence in risk scoring when `--run-checks` is provided:

```toml
[commands]
build = "cmake --build build"
test = "ctest --test-dir build --output-on-failure"

[execution]
timeout_seconds = 300
executor = "local"

[ci]
fail_on = "never"
```

- `[commands].build` is optional.
- `[commands].test` is optional.
- `[execution].timeout_seconds` is optional and defaults to `300`.
- `[execution].executor` is optional and defaults to `local`.
- Commands run only when `--run-checks` is provided.
- Failed or timed-out build/test execution can increase the risk score in v0.5.0.
- `[ci].fail_on` is optional and defaults to `never`; it applies only with `--ci` and is overridden by CLI `--fail-on`.
- stdout/stderr are captured internally but are not printed or serialized in reports.

Security warning: `--run-checks` executes repository-configured commands using the selected local or Docker executor. Only run checks for trusted repositories and PRs/MRs.

Do not use `--run-checks` on untrusted PRs/MRs, including forks: their checkout can supply arbitrary commands through `.pr-risk.toml`. Docker does not make untrusted commands safe.

### Team risk policies in v0.8.0 (calibrated defaults in v0.9.1)

Add policy settings to `.pr-risk.toml` in the analyzed checkout. Every setting is optional and omitted values keep the `v0.9.1` empirically calibrated defaults shown below (see [`BENCHMARKS.md`](BENCHMARKS.md) for the calibration study, held-out evaluation, and limitations).

```toml
[policy.weights]
cmake = 15
header_api = 20
source_file = 5
missing_tests = 10
build_failure = 30
test_failure = 25
build_timeout = 20
test_timeout = 20

[policy.thresholds]
medium = 40
high = 70

[policy.limits]
max_source_score = 25
```

For example, this policy removes the missing-tests penalty, awards 10 points per source file up to 20 points total, and classifies scores from 30 as MEDIUM and scores from 60 as HIGH.

```toml
[policy.weights]
missing_tests = 0
source_file = 10

[policy.thresholds]
medium = 30
high = 60

[policy.limits]
max_source_score = 20
```

Weights and the source limit accept integers from 0 to 100. The effective thresholds must be integers satisfying `1 <= medium < high <= 100`, including when only one threshold is overridden. Unknown policy keys and invalid values such as booleans, floats, and strings cause a configuration error and exit status `1`. Directory, churn, file-count, and patch-signal points still apply. The final score is capped at 100, and a zero weight leaves the corresponding risk reason visible.

The policy applies to ordinary analysis and all report formats. With the example policy, `--ci --fail-on high` returns exit status `1` at a score of 60 or above. The CLI flag takes precedence over `[ci].fail_on`, which defaults to `never`. In CI pipelines, pass `--config-ref <trusted-base-ref>` or `--config <trusted-file>` so PR branches cannot alter their own risk gate by editing `.pr-risk.toml`.

Build and test commands require `--run-checks` and a trusted checkout. Never use `--run-checks` in a GitHub Actions `pull_request_target` workflow for PR code. See [`docs/security.md`](docs/security.md) for the complete threat model.

## Troubleshooting

### Missing base ref or shallow clone errors in CI

**Symptom:** `error: ... ambiguous argument 'origin/main'`, `unknown revision`, or `no merge base found between ...`.

**Cause:** CI checkouts default to shallow clones (`fetch-depth: 1`) or do not fetch the target branch ref.

**Fix:**
- **GitHub Actions:** Set `fetch-depth: 0` on `actions/checkout@v4`, expose `BASE_REF: origin/${{ github.base_ref }}` via `env:`, and pass `--base "$BASE_REF" --config-ref "$BASE_REF"`.
- **GitLab CI:** Set `GIT_DEPTH: "0"` and run `git fetch origin "+refs/heads/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME:refs/remotes/origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"`.

### Distinguishing exit code `1` vs. exit code `2` in CI

- **Exit code `0`:** Analysis succeeded and the risk level did not meet the `--ci` fail threshold.
- **Exit code `1`:** Either `--ci` risk threshold was reached (`medium` or `high`), **or** a handled Git, configuration, or runner validation error occurred (which writes `error: ...` to `stderr` without a traceback). Check `stderr` and any uploaded JSON report to distinguish a risk gate failure from a setup error.
- **Exit code `2`:** CLI argument validation error (for example `--fail-on` without `--ci`, `--head` without `--diff-mode merge-base`, `--config` combined with `--config-ref`, or an invalid `--executor` value).

### Configuration validation errors (`pr-risk config validate`)

**Symptom:** `Config INVALID (...)` or `error: Unknown policy setting ...` / `policy.thresholds must satisfy 1 <= medium < high <= 100`.

**Fix:**
- Run `pr-risk config validate --repo .` (or `--config-ref origin/main`) to list all schema/type errors in one pass.
- If no `.pr-risk.toml` exists yet, run `pr-risk init --repo .` to generate a valid starter file. Note that `pr-risk analyze` falls back to built-in defaults when `.pr-risk.toml` is absent, whereas `pr-risk config validate` explicitly requires a config file at the selected source.
- Ensure `[policy.weights]` and `[policy.limits]` use integers `0`–`100` (not booleans, floats, or strings) and `[policy.thresholds]` satisfies `1 <= medium < high <= 100`.

### `--run-checks` refuses to run or Docker checks fail

**Symptom:**
- `error: cannot run checks: checked-out HEAD (...) does not match analyzed head (...)` or `cannot run checks in merge-base mode: checkout has uncommitted tracked changes`: In `merge-base` mode, `--run-checks` verifies that the checked-out working tree matches the analyzed `--head` commit cleanly. Check out that commit and ensure no tracked files are modified before running checks.
- `error: docker config is required when execution.executor is docker` or `docker.image is required`: Set `[docker] image = "..."` in `.pr-risk.toml`. CLI `--executor docker` overrides the executor but does not supply an image.
- Docker daemon unreachable or missing executable: Run `pr-risk doctor --repo .` to check Docker CLI and daemon availability. Remember that a missing Docker executable during `--run-checks` is recorded as a failed command (exit code `127`) in execution evidence rather than crashing the CLI.

### `--explain` reports `status: unavailable`

**Symptom:** Reports include an `AI Evidence Summary (Advisory)` section with `unavailable (<error_type>)`.

**Fix:**
- Run `pr-risk doctor --repo .` to inspect optional LLM readiness safely (never prints API keys).
- Install the optional `[llm]` extra (`pip install -e ".[llm]"` or `"pr-risk[llm] @ ..."`).
- Ensure `PR_RISK_LLM_API_KEY` is set. `OPENAI_API_KEY` is used as a fallback **only** for `PR_RISK_LLM_PROVIDER=openai` with the exact default endpoint `https://api.openai.com/v1`; custom endpoints require `PR_RISK_LLM_API_KEY` and `https://` (or loopback `http://`).
- On GitHub Actions `pull_request` events from forks, repository secrets are withheld by design—`unavailable (configuration)` is expected and deterministic scoring/CI status remain completely unaffected. Do **not** switch to `pull_request_target` to work around missing fork secrets.
- For `timeout` or `response` errors, try raising `PR_RISK_LLM_TIMEOUT` (up to `120` seconds) or verifying the endpoint supports OpenAI-compatible `/chat/completions` JSON output.

### Garbled or replaced Unicode characters on Windows terminals

`pr-risk` strips terminal control/BiDi sequences and replaces characters unencodable by narrow console encodings (such as `cp1252`) so reports never crash on Unicode filenames. To display full UTF-8 symbols in Windows terminals, set `PYTHONUTF8=1` or use a UTF-8 console code page (`chcp 65001`).

## Text Output

```text
PR Risk Report

Changed Files
+---+--------------------+
| # | File               |
+---+--------------------+
| 1 | CMakeLists.txt     |
| 2 | include/widget.hpp |
| 3 | src/widget.cpp     |
+---+--------------------+
  Diff Stats   
+----------------------+-------+
| Metric               | Value |
+----------------------+-------+
| Files changed        |     3 |
| Lines added          |   120 |
| Lines deleted        |    25 |
| Total churn          |   145 |
| Binary files changed |     0 |
+----------------------+-------+
Risk score: 100/100 (uncapped: 130)
Risk level: HIGH
Recommendation:
- Require senior review.
Reasons:
- Build system files changed
- Header/API files changed
- Source implementation files changed
- Production code changed
- Public API directory changed
- No test files changed
- CMake patch signals detected
- Build/link/package configuration changed
- API-like header changes detected
- Large diff: 145 changed lines
Evidence:
- [CMAKE-001] (+15, deterministic) Build system files changed (CMakeLists.txt) [CMakeLists.txt]
- [API-001] (+20, deterministic) Header/API files changed (include/widget.hpp) [include/widget.hpp]
- [SRC-001] (+5, deterministic) Source implementation files changed (src/widget.cpp) [src/widget.cpp]
- [DIR-001] (+10, deterministic) Production code changed (src/widget.cpp) [src/widget.cpp]
- [DIR-002] (+10, deterministic) Public API directory changed (include/widget.hpp) [include/widget.hpp]
- [TEST-001] (+10, heuristic) No test files changed
- [CMAKE-002] (observation, heuristic) CMake patch signal: Link dependencies changed (target_link_libraries) [CMakeLists.txt (new:12)]
- [CMAKE-003] (+15, heuristic) CMake patch signals detected: Link dependencies changed (refs: CMAKE-002)
- [CMAKE-004] (+20, heuristic) Build/link/package configuration changed: Link dependencies changed (refs: CMAKE-002)
- [API-002] (observation, heuristic) API-like header change detected in include/widget.hpp (function) [include/widget.hpp (new:18)]
- [API-003] (+15, heuristic) API-like header changes detected (include/widget.hpp) (refs: API-002)
- [DIFF-001] (+10, deterministic) Large diff: 145 changed lines
Patch Signals:
CMake:
- Link dependencies changed
Header/API:
- API-like header change detected in include/widget.hpp
```

With `--run-checks`, text output includes execution evidence:

```text
Recommendation:
- Do not merge until tests pass.
Execution Checks:
Executor: local
- Build: passed (exit code 0, 12.4s)
- Test: failed (exit code 8, 5.1s)
```

If the build fails or times out, the configured test command is skipped and does not add a test penalty.

With `--explain`, text output appends an `AI Evidence Summary (Advisory):` section containing either the validated evidence-cited summary or an `unavailable (<error_type>)` notice if the provider is not configured or unreachable.

## JSON Output

```bash
pr-risk analyze --repo . --base main --format json
pr-risk analyze --repo . --base main --format json --run-checks
pr-risk analyze --repo . --base main --format json --explain
```

The JSON output conforms to the formal JSON Schema (Draft 2020-12) published at [`docs/schemas/report-v1.schema.json`](docs/schemas/report-v1.schema.json) and contains:

- `schema_version`: JSON output contract version string (currently `"1.0"`)
- `score`: integer risk score from `0` to `100`
- `uncapped_score`: integer sum of all `evidence[].points` before capping `score` at `100`
- `level`: `LOW`, `MEDIUM`, or `HIGH`
- `recommendation`: merge/review recommendation string
- `changed_files`: changed file paths from Git
- `diff_stats`: diff statistics object
- `reasons`: deterministic reasons contributing to the score
- `evidence`: list of structured deterministic `EvidenceItem` objects (`id`, `kind`, `rule`, `category`, `file`, `old_file`, `old_lines`, `new_lines`, `observation`, `points`, `confidence`, `related_ids`)
- `patch_signals`: heuristic CMake and API-like patch signals
- `execution`: configured build/test execution evidence
- `metadata`: resolved Git comparison metadata (`diff_mode`, `base_ref`, `base_sha`, `head_ref`, `head_sha`, `merge_base_sha`) and `config_source` (`kind`, `location`, `commit_sha`)
- `explanation` *(present only with `--explain`)*: opt-in advisory AI summary object (`status: "ok"` with evidence-cited claims, or `status: "unavailable"` with `error_type` and sanitized `error`)

Each `evidence` entry uses this shape:

```json
{
  "id": "CMAKE-004",
  "kind": "scoring",
  "rule": "sensitive_cmake_patch_signals",
  "category": "cmake",
  "file": null,
  "old_file": null,
  "old_lines": [],
  "new_lines": [],
  "observation": "Build/link/package configuration changed: Link dependencies changed",
  "points": 20,
  "confidence": "heuristic",
  "related_ids": ["CMAKE-002"]
}
```

When `--explain` is passed, `explanation` uses one of two shapes:

```json
{
  "explanation": {
    "status": "ok",
    "advisory": true,
    "provider": "openai",
    "model": "gpt-4o-mini",
    "executive_summary": "This PR modifies CMake link dependencies and public header declarations without updating tests.",
    "reviewer_focus_areas": [
      {
        "text": "Review the target_link_libraries change in CMakeLists.txt.",
        "evidence_ids": ["CMAKE-002", "CMAKE-004"]
      }
    ],
    "potential_regression_hypotheses": [
      {
        "text": "Hypothesis: downstream targets may fail to link if public header or link dependencies changed incompatibly.",
        "evidence_ids": ["CMAKE-004", "API-002"]
      }
    ],
    "suggested_tests": [
      {
        "text": "Add unit tests covering the updated widget.hpp declarations.",
        "evidence_ids": ["API-002", "TEST-001"]
      }
    ],
    "referenced_evidence_ids": ["CMAKE-002", "CMAKE-004", "API-002", "TEST-001"]
  }
}
```

If `--explain` cannot complete (for example, missing `httpx`, missing API key, timeout, or invalid LLM JSON), deterministic output is preserved and `explanation` degrades cleanly to (with `provider` and `model` included when resolved before the failure):

```json
{
  "explanation": {
    "status": "unavailable",
    "advisory": true,
    "error_type": "configuration",
    "error": "Missing LLM API key (set PR_RISK_LLM_API_KEY or OPENAI_API_KEY)",
    "provider": "openai",
    "model": "gpt-4o-mini"
  }
}
```

Patch signals use this shape:

```json
{
  "patch_signals": {
    "cmake": ["Link dependencies changed"],
    "api": ["API-like header change detected in include/widget.hpp"]
  }
}
```

Without `--run-checks`, commands are not run and JSON includes:

```json
{
  "execution": {
    "run": false
  },
  "metadata": {
    "diff_mode": "merge-base",
    "base_ref": "origin/main",
    "base_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0",
    "head_ref": "HEAD",
    "head_sha": "787561b80790e49415fde4f82114cf43ea332776",
    "merge_base_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0",
    "config_source": {
      "kind": "git-ref",
      "location": "origin/main:.pr-risk.toml",
      "commit_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0"
    }
  }
}
```

With `--run-checks`, JSON execution evidence uses this shape:

```json
{
  "execution": {
    "run": true,
    "executor": "local",
    "build": {
      "configured": true,
      "command": "cmake --build build",
      "exit_code": 0,
      "timed_out": false,
      "duration_seconds": 12.4
    },
    "test": {
      "configured": true,
      "command": "ctest --test-dir build --output-on-failure",
      "exit_code": 8,
      "timed_out": false,
      "duration_seconds": 5.1,
      "skipped": false,
      "skip_reason": null
    }
  }
}
```

Example:

```json
{
  "schema_version": "1.0",
  "score": 100,
  "uncapped_score": 130,
  "level": "HIGH",
  "recommendation": "require_senior_review",
  "changed_files": ["CMakeLists.txt", "include/widget.hpp", "src/widget.cpp"],
  "diff_stats": {
    "files_changed": 3,
    "lines_added": 120,
    "lines_deleted": 25,
    "total_churn": 145,
    "binary_files_changed": 0
  },
  "reasons": [
    "Build system files changed",
    "Header/API files changed",
    "Source implementation files changed",
    "Production code changed",
    "Public API directory changed",
    "No test files changed",
    "CMake patch signals detected",
    "Build/link/package configuration changed",
    "API-like header changes detected",
    "Large diff: 145 changed lines"
  ],
  "evidence": [
    {
      "id": "CMAKE-001",
      "kind": "scoring",
      "rule": "cmake_files_changed",
      "category": "cmake",
      "file": "CMakeLists.txt",
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Build system files changed (CMakeLists.txt)",
      "points": 15,
      "confidence": "deterministic",
      "related_ids": []
    },
    {
      "id": "API-001",
      "kind": "scoring",
      "rule": "header_api_files_changed",
      "category": "api",
      "file": "include/widget.hpp",
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Header/API files changed (include/widget.hpp)",
      "points": 20,
      "confidence": "deterministic",
      "related_ids": []
    },
    {
      "id": "SRC-001",
      "kind": "scoring",
      "rule": "source_files_changed",
      "category": "source",
      "file": "src/widget.cpp",
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Source implementation files changed (src/widget.cpp)",
      "points": 5,
      "confidence": "deterministic",
      "related_ids": []
    },
    {
      "id": "DIR-001",
      "kind": "scoring",
      "rule": "production_directory_changed",
      "category": "directory",
      "file": "src/widget.cpp",
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Production code changed (src/widget.cpp)",
      "points": 10,
      "confidence": "deterministic",
      "related_ids": []
    },
    {
      "id": "DIR-002",
      "kind": "scoring",
      "rule": "public_api_directory_changed",
      "category": "directory",
      "file": "include/widget.hpp",
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Public API directory changed (include/widget.hpp)",
      "points": 10,
      "confidence": "deterministic",
      "related_ids": []
    },
    {
      "id": "TEST-001",
      "kind": "scoring",
      "rule": "missing_tests",
      "category": "tests",
      "file": null,
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "No test files changed",
      "points": 10,
      "confidence": "heuristic",
      "related_ids": []
    },
    {
      "id": "CMAKE-002",
      "kind": "observation",
      "rule": "cmake_patch_signal",
      "category": "cmake",
      "file": "CMakeLists.txt",
      "old_file": null,
      "old_lines": [],
      "new_lines": [12],
      "observation": "CMake patch signal: Link dependencies changed (target_link_libraries)",
      "points": 0,
      "confidence": "heuristic",
      "related_ids": []
    },
    {
      "id": "CMAKE-003",
      "kind": "scoring",
      "rule": "cmake_patch_signals",
      "category": "cmake",
      "file": null,
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "CMake patch signals detected: Link dependencies changed",
      "points": 15,
      "confidence": "heuristic",
      "related_ids": ["CMAKE-002"]
    },
    {
      "id": "CMAKE-004",
      "kind": "scoring",
      "rule": "sensitive_cmake_patch_signals",
      "category": "cmake",
      "file": null,
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Build/link/package configuration changed: Link dependencies changed",
      "points": 20,
      "confidence": "heuristic",
      "related_ids": ["CMAKE-002"]
    },
    {
      "id": "API-002",
      "kind": "observation",
      "rule": "api_patch_signal",
      "category": "api",
      "file": "include/widget.hpp",
      "old_file": null,
      "old_lines": [],
      "new_lines": [18],
      "observation": "API-like header change detected in include/widget.hpp (function)",
      "points": 0,
      "confidence": "heuristic",
      "related_ids": []
    },
    {
      "id": "API-003",
      "kind": "scoring",
      "rule": "api_patch_signals",
      "category": "api",
      "file": null,
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "API-like header changes detected (include/widget.hpp)",
      "points": 15,
      "confidence": "heuristic",
      "related_ids": ["API-002"]
    },
    {
      "id": "DIFF-001",
      "kind": "scoring",
      "rule": "large_diff",
      "category": "diff",
      "file": null,
      "old_file": null,
      "old_lines": [],
      "new_lines": [],
      "observation": "Large diff: 145 changed lines",
      "points": 10,
      "confidence": "deterministic",
      "related_ids": []
    }
  ],
  "patch_signals": {
    "cmake": ["Link dependencies changed"],
    "api": ["API-like header change detected in include/widget.hpp"]
  },
  "execution": {
    "run": false
  },
  "metadata": {
    "diff_mode": "merge-base",
    "base_ref": "origin/main",
    "base_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0",
    "head_ref": "HEAD",
    "head_sha": "787561b80790e49415fde4f82114cf43ea332776",
    "merge_base_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0",
    "config_source": {
      "kind": "git-ref",
      "location": "origin/main:.pr-risk.toml",
      "commit_sha": "c0e9c7eeb676658d80a23532ecb70d9c686e25a0"
    }
  }
}
```

### Schema & Compatibility Guarantees

- **Formal schema:** [`docs/schemas/report-v1.schema.json`](docs/schemas/report-v1.schema.json) defines the exact v1.0 JSON report contract (Draft 2020-12) and is continuously validated by automated contract tests in `tests/test_json_schema.py`.
- **Versioning policy (`schema_version`):**
  - The current contract version is `"1.0"` (`MAJOR.MINOR`).
  - **Minor updates (`1.x`):** Strictly additive and backward-compatible. Existing top-level and nested keys keep their names, types, and meanings; only new optional fields or additive values may be introduced.
  - **Major updates (`2.0`+):** Reserved for breaking structural changes (removing or renaming existing keys, changing field types, or altering existing field semantics) and accompanied by a new schema file (`report-v2.schema.json`).
  - **Consumer guidance:** CI integrations should verify the major version of `schema_version` (e.g., starts with `"1."`) and treat unrecognized additive properties gracefully across `1.x` minor releases.

## Current Limitations

- Deterministic heuristic risk scoring only; optional `--explain` LLM summaries are strictly advisory and never alter scores, levels, recommendations, or CI status.
- CLI output for local and CI workflows; no GitHub/GitLab App or API integration.
- No automatic PR/MR comments, OAuth, or webhooks.
- No hosted dashboard.
- Commands can run locally through the system shell or through Docker when configured.
- Only trusted repository configs should be run.
- Docker execution is not perfect security sandboxing.
- No automatic Docker image building yet.
- No automatic build discovery yet.
- No artifact storage; CI platforms can store generated report files.
- No printing or serialization of captured build/test stdout/stderr.
- No coverage parsing yet.
- Not a compiler.
- Not full C++ parsing.
- Not ABI analysis.
- Does not prove breaking changes.

## Sample C++/CMake Demo Repository

Want to try `pr-risk` on a real C++17/CMake project without setting up your own repository? Clone the companion demonstration repository at [`Tudoroku/pr-risk-cpp-demo`](https://github.com/Tudoroku/pr-risk-cpp-demo).

It provides a minimal CMake/CTest library (`mathlib`), a trusted `.pr-risk.toml` policy, GitHub Actions CI checks, and 5 reproducible PR/branch scenarios spanning `LOW`, `MEDIUM`, and `HIGH` risk:

| # | Branch & Demo PR | Scenario | Verified Result (`--config-ref origin/main`, demo repo's pinned `.pr-risk.toml`) |
| --- | --- | --- | --- |
| 1 | [`scenario/1-docs-only`](https://github.com/Tudoroku/pr-risk-cpp-demo/pull/1) | Docs-only update (`docs/overview.md`) | `0/100` (`LOW`, `normal_review`) |
| 2 | [`scenario/2-routine-impl-with-tests`](https://github.com/Tudoroku/pr-risk-cpp-demo/pull/2) | Routine `src/` fix with matching `tests/` update | `20/100` (`LOW`, `normal_review`) |
| 3 | [`scenario/3-public-header-api-no-tests`](https://github.com/Tudoroku/pr-risk-cpp-demo/pull/3) | Public header API additions in `include/` without tests | `90/100` (`HIGH`, `require_senior_review`, CI exit `1`) |
| 4 | [`scenario/4-cmake-dependency-change`](https://github.com/Tudoroku/pr-risk-cpp-demo/pull/4) | `CMakeLists.txt` package, link, and compile-definition changes with tests | `65/100` (`MEDIUM`, `careful_review`) |
| 5 | [`scenario/5-failing-check-and-policy-tamper`](https://github.com/Tudoroku/pr-risk-cpp-demo/pull/5) | Intentional build failure + `.pr-risk.toml` tampering attempt | `40/100` (`MEDIUM`) static; `70/100` (`HIGH`, `do_not_merge_until_build_passes`, CI exit `1`) with `--run-checks` |

Quick walkthrough:

```bash
git clone https://github.com/Tudoroku/pr-risk-cpp-demo.git
cd pr-risk-cpp-demo
git fetch --all

# Validate the trusted policy on origin/main
pr-risk config validate --repo . --config-ref origin/main

# Inspect a HIGH-risk public header change without tests (90/100, CI exit 1)
pr-risk analyze --repo . --base origin/main --head origin/scenario/3-public-header-api-no-tests --diff-mode merge-base --config-ref origin/main --format markdown --ci

# Inspect a MEDIUM-risk CMake dependency change as schema v1.0 JSON (65/100)
pr-risk analyze --repo . --base origin/main --head origin/scenario/4-cmake-dependency-change --diff-mode merge-base --config-ref origin/main --format json

# Compare tampered checkout config vs. trusted --config-ref origin/main on Scenario 5
git checkout scenario/5-failing-check-and-policy-tamper
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --run-checks --ci                       # untrusted checkout config: 10/100 (LOW), exit 0
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main --run-checks --ci  # trusted config (requires CMake): 70/100 (HIGH), exit 1
```

See the full scenario walkthrough and verified outputs in [`Tudoroku/pr-risk-cpp-demo`](https://github.com/Tudoroku/pr-risk-cpp-demo#readme).

## Roadmap

- `v0.8.1` = Reliability & Trust (trusted config sources, merge-base mode, hardened Git/patch parsing, cross-platform CI, packaging & releases)
- `v0.9.0` (current) = Structured Deterministic Evidence & Optional LLM Evidence Summaries (`--explain`)
- `v0.9.1` (next) = Real-World Evaluation & Calibration (`BENCHMARKS.md`)
- `v1.0.0` = Production CLI (versioned JSON schema, `init`/`config validate`/`doctor`, PyPI distribution, verified CI, demo C++ repo)
- `v1.1.0`–`v2.0.0` = CMake Dependency Impact Analysis, Differential Execution, Optional Semantic & Coverage Analysis, Reusable GitHub Action, and Extensible Risk Engine
