# pr-risk

`pr-risk` is a Python CLI tool for deterministic PR risk analysis in C++/CMake repositories.

It compares local changes against a base Git reference, collects changed file paths, diff statistics, and selected patch signals from Git, and calculates a deterministic risk score. Reports include changed files, diff statistics, patch signals, the score, the risk level, and the reasons.

The current version is v0.8.1.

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

## Current Risk Signals

Risk scoring is deterministic and based on changed file paths, diff statistics, and heuristic patch signals:

- CMake/build files: `CMakeLists.txt` and `*.cmake` add build-system risk.
- C++ header/API files: `.h`, `.hh`, `.hpp`, and `.hxx` add API risk.
- C/C++ source files: `.c`, `.cc`, `.cpp`, and `.cxx` add implementation risk, capped across changed source files.
- Directory-aware signals: top-level `src/` and `lib/` indicate production code, `include/` indicates public API, `cmake/` indicates build configuration, and `third_party/` or `vendor/` indicate vendored dependencies.
- Test-file detection: paths under `tests/`, filenames starting with `test_`, and common `_test` suffixes count as test changes.
- Docs-only changes: files under `docs/`, README files, `.md`, and `.markdown` changes stay low risk and do not trigger the missing-tests signal.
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
- `git_diff.py`: Git diff and changed-file detection.
- `risk.py`: deterministic risk scoring.
- `report.py`: terminal report output.
- `markdown_report.py`: Markdown report rendering.

## Installation

Local development install:

```bash
pip install -e ".[dev]"
```

Pinned Git release install:

```bash
pip install "git+https://github.com/Tudoroku/pr-risk.git@v0.8.1"
```

## Running Tests

```bash
python -m pytest
```

## Running the CLI

```bash
pr-risk analyze --repo . --base main
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main
pr-risk analyze --repo . --base main --format json
pr-risk analyze --repo . --base main --run-checks
pr-risk analyze --repo . --base main --run-checks --executor local
pr-risk analyze --repo . --base main --run-checks --executor docker
pr-risk --version
```

By default, analysis uses `--diff-mode working-tree` (`git diff <base>`), reads `.pr-risk.toml` from the repository checkout when present, and does not run local commands. Use `--run-checks` to add configured build/test execution evidence.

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

See the [GitHub Actions guide](docs/github-actions.md) for PR workflows with Markdown step summaries, JSON artifacts, CI fail thresholds, and trusted Docker execution checks.

See the [GitLab CI guide](docs/gitlab-ci.md) for merge request pipelines with Markdown and JSON artifacts, CI fail thresholds, and Docker runner requirements.

These examples have been validated locally; hosted CI execution remains unverified.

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

### Team risk policies in v0.8.0

Add policy settings to `.pr-risk.toml` in the analyzed checkout. Every setting is optional and omitted values keep the defaults shown below.

```toml
[policy.weights]
cmake = 25
header_api = 25
source_file = 5
missing_tests = 25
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

Build and test commands require `--run-checks` and a trusted checkout. Never use `--run-checks` in a GitHub Actions `pull_request_target` workflow for PR code.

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
Risk score: 100/100
Risk level: HIGH
Recommendation:
- Require senior review.
Reasons:
- Build system files changed
- Header/API files changed
- Source implementation files changed
- Production code changed
- Public API directory changed
- Large diff: 145 changed lines
- No test files changed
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

## JSON Output

```bash
pr-risk analyze --repo . --base main --format json
pr-risk analyze --repo . --base main --format json --run-checks
```

The JSON output contains:

- `score`: integer risk score from `0` to `100`
- `level`: `LOW`, `MEDIUM`, or `HIGH`
- `recommendation`: merge/review recommendation string
- `changed_files`: changed file paths from Git
- `diff_stats`: diff statistics object
- `patch_signals`: heuristic CMake and API-like patch signals
- `reasons`: deterministic reasons contributing to the score
- `execution`: configured build/test execution evidence
- `metadata`: resolved Git comparison metadata (`diff_mode`, `base_ref`, `base_sha`, `head_ref`, `head_sha`, `merge_base_sha`) and `config_source` (`kind`, `location`, `commit_sha`)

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
  "score": 100,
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
  "patch_signals": {
    "cmake": ["Link dependencies changed"],
    "api": ["API-like header change detected in include/widget.hpp"]
  },
  "reasons": [
    "Build system files changed",
    "Header/API files changed",
    "Source implementation files changed",
    "Production code changed",
    "Public API directory changed",
    "Large diff: 145 changed lines",
    "CMake patch signals detected",
    "Build/link/package configuration changed",
    "API-like header changes detected",
    "No test files changed"
  ],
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

## Current Limitations

- Deterministic heuristic analysis only.
- CLI output for local and CI workflows; no GitHub/GitLab App or API integration.
- No automatic PR/MR comments, OAuth, or webhooks.
- No hosted dashboard.
- No LLM summaries.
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

## Roadmap

- `v0.8.1` (current) = Reliability & Trust (trusted config sources, merge-base mode, hardened Git/patch parsing, cross-platform CI, packaging & releases)
- `v0.9.0` (next) = Structured Deterministic Evidence & Optional LLM Evidence Summaries (`--explain`)
- `v0.9.1` = Real-World Evaluation & Calibration (`BENCHMARKS.md`)
- `v1.0.0` = Production CLI (versioned JSON schema, `init`/`config validate`/`doctor`, PyPI distribution, verified CI, demo C++ repo)
- `v1.1.0`–`v2.0.0` = CMake Dependency Impact Analysis, Differential Execution, Optional Semantic & Coverage Analysis, Reusable GitHub Action, and Extensible Risk Engine
