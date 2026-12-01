# AGENTS.md

## Project

`pr-risk` is a Python CLI tool for evidence-backed PR risk analysis in C++/CMake repositories.

The product uses deterministic heuristics for local and CI workflows.

## Release History and Roadmap

The current release is `v0.7.0`. The benchmark baseline is commit `0e507517`.

- `v0.1.0` = file-path risk classification
- `v0.2.0` = diff-size/churn-aware analysis + JSON output
- `v0.3.0` = heuristic C++/CMake patch signals
- `v0.4.0` = configured build/test execution evidence
- `v0.5.0` = execution-aware risk scoring
- `v0.6.0` = Docker execution for configured build/test checks, with local execution as the default
- `v0.7.0` = Markdown reporting, CI mode and fail thresholds, and GitHub Actions and GitLab CI guides

Planned:

- `v0.8.0` (next milestone) = configurable team policies
- `v0.9.0` = LLM evidence summaries
- `v1.0.0` = polished CLI/CI/PR risk product

For `v0.8.0`, changes to risk weights, thresholds, `.pr-risk.toml` parsing and validation, and CLI integration are explicitly permitted where needed for configurable team policies. Preserve deterministic scoring and the `v0.7.0` behavior when no team policy is configured. Keep unrelated scoring and recommendation policy changes out of scope.

## Architecture

Keep code simple and modular:

- `cli.py`: CLI argument parsing, analysis orchestration, output format selection, JSON rendering, and CI exit status
- `git_diff.py`: Git diff/file change extraction only
- `diff_stats.py`: Git numstat parsing and diff statistics only
- `patch.py`: file-aware patch-line extraction only
- `cmake_analysis.py`: heuristic CMake patch signal detection only
- `api_change.py`: heuristic API-like header patch signal detection only
- `risk.py`: deterministic risk scoring only
- `recommendation.py`: merge/review recommendation policy only
- `runner.py`: local command execution, execution-check sequencing, and executor dispatch only
- `docker_runner.py`: Docker command execution and result capture only
- `config.py`: `.pr-risk.toml` loading, validation, and defaults only
- `report.py`: terminal/text report output only
- `markdown_report.py`: Markdown report rendering only
- `docs/`: [GitHub Actions](docs/github-actions.md) and [GitLab CI](docs/gitlab-ci.md) usage guides
- `tests/`: pytest tests

Important boundary:

- Keep JSON rendering in `cli.py`, terminal text rendering in `report.py`, and Markdown rendering in `markdown_report.py`.
- Keep CLI handling, report formatting, config parsing, and risk scoring outside both execution modules.

## Rules

- Do not add AI/LLM code yet.
- Do not add a web app.
- Keep GitHub and GitLab support limited to CLI output and CI workflow guidance. Do not add platform apps, API integration, automatic PR/MR comments, OAuth, or webhooks.
- Do not add a database.
- Do not add full C++ parsing, tree-sitter, or clang tooling yet.
- Do not add coverage parsing yet.
- Do not change project structure unless explicitly asked.
- Keep functions small and testable.
- Keep analysis and risk scoring deterministic. Treat patch signals as heuristics and avoid claiming ABI analysis or proof of breaking changes.
- Add or update tests for every behavior change.
- Do not rewrite unrelated files.
- Do not change risk or execution scoring outside the `v0.8.0` team-policy scope unless explicitly asked.
- Do not change recommendation policy unless explicitly asked.
- Do not print or serialize captured build/test stdout or stderr in any format.

## Execution Safety

`--run-checks` opts into running build/test commands from `.pr-risk.toml`. Local execution is the default and runs commands through the system shell without isolation. Docker execution requires a configured image and a running Docker installation. `--executor` overrides the executor selection, while Docker image and workdir settings come from the configuration.

- Run checks only for trusted repositories and trusted PRs/MRs. Never use `--run-checks` on untrusted PRs/MRs, including forks, or in a GitHub Actions `pull_request_target` workflow.
- Docker mounts the checkout writable and provides limited execution separation. Both executors require the same trust checks.
- Build/test failures and timeouts contribute to execution-aware risk scoring. A build failure or timeout skips the test and incurs no test penalty.

## CI Behavior

`--ci` controls exit status independently of report format. Configured commands still require `--run-checks`. The fail threshold comes from CLI `--fail-on`, then `[ci].fail_on`, then `never`. `--fail-on` requires `--ci`.

Use `medium` to fail on `MEDIUM` or `HIGH`, `high` to fail on `HIGH`, and `never` to disable risk-based failures. Meeting the selected threshold returns exit code `1`. Analysis and configuration errors can still fail independently.

## Commands

Install:

```bash
pip install -e .
pip install pytest
```

Run tests:

```bash
python -m pytest
```

Run CLI text output:

```bash
pr-risk analyze --repo . --base main
```

Run CLI JSON output:

```bash
pr-risk analyze --repo . --base main --format json
```

Run CLI Markdown output with a CI fail threshold:

```bash
pr-risk analyze --repo . --base main --format markdown --ci --fail-on high
```

Run configured execution checks:

```bash
pr-risk analyze --repo . --base main --run-checks
pr-risk analyze --repo . --base main --run-checks --executor docker
```

Run configured execution checks with JSON:

```bash
pr-risk analyze --repo . --base main --run-checks --format json
```

## Development Workflow

Before starting a milestone:

```bash
git status --short
python -m pytest
pr-risk analyze --repo . --base main
pr-risk analyze --repo . --base main --format json
```

After changes:

```bash
git --no-pager diff --stat
git --no-pager diff
python -m pytest
```

Use small focused commits. Do not commit unrelated changes.
