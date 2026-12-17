# AGENTS.md

## Project

`pr-risk` is a Python CLI tool for evidence-backed PR risk analysis in C++/CMake repositories.

The product uses deterministic heuristics for local and CI workflows.

## Release History and Roadmap

The current release is `v0.9.0`.

- `v0.1.0` = file-path risk classification
- `v0.2.0` = diff-size/churn-aware analysis + JSON output
- `v0.3.0` = heuristic C++/CMake patch signals
- `v0.4.0` = configured build/test execution evidence
- `v0.5.0` = execution-aware risk scoring
- `v0.6.0` = Docker execution for configured build/test checks, with local execution as the default
- `v0.7.0` = Markdown reporting, CI mode and fail thresholds, and GitHub Actions and GitLab CI guides
- `v0.8.0` = configurable team risk weights, thresholds, and source-file score limit
- `v0.8.1` = trusted policy/config sources (`--config`, `--config-ref`), merge-base comparison mode (`--diff-mode`, `--head`), commit/config metadata, hardened Git/patch parsing, cross-platform CI, and packaging/release hygiene
- `v0.9.0` = structured deterministic evidence (`EvidenceItem`, `uncapped_score`) and optional, non-authoritative LLM evidence summaries (`--explain`, `pr-risk[llm]`)

Planned:

- `v0.9.1` (next milestone) = Real-World Evaluation & Calibration (`BENCHMARKS.md`)
- `v1.0.0` = Production CLI (versioned JSON schema, `init`/`config validate`/`doctor`, PyPI distribution, verified CI, security docs, demo C++ repo)
- `v1.1.0` = CMake Dependency Impact Analysis
- `v1.2.0` = Differential Execution (base vs. head worktrees)
- `v1.3.0` = Optional Semantic & Coverage Analysis (requires relaxing Clang/coverage restrictions below)
- `v1.4.0` = Native PR Integration via reusable GitHub Action & Checks (requires relaxing PR comment restriction below)
- `v2.0.0` = Extensible Risk Engine

Team policies in `.pr-risk.toml` apply to every analysis (from the checkout by default, or from a trusted `--config` file / `--config-ref` Git ref). Omitted settings use the v0.9.1 calibrated scoring defaults (see `BENCHMARKS.md`). Keep policy validation independent of execution settings when those settings are inactive. Text, JSON, Markdown, and CI use the same risk result.

## Architecture

Keep code simple and modular:

- `cli.py`: CLI argument parsing, analysis orchestration, output format selection, JSON rendering, and CI exit status
- `git_diff.py`: Git diff/file change extraction only
- `diff_stats.py`: Git numstat parsing and diff statistics only
- `patch.py`: file-aware patch-line extraction only
- `cmake_analysis.py`: heuristic CMake patch signal detection only
- `api_change.py`: heuristic API-like header patch signal detection only
- `risk.py`: deterministic risk scoring and immutable risk policy types and defaults
- `recommendation.py`: merge/review recommendation policy only
- `runner.py`: local command execution, execution-check sequencing, and executor dispatch only
- `docker_runner.py`: Docker command execution and result capture only
- `config.py`: `.pr-risk.toml` loading, validation, and execution defaults
- `report.py`: terminal/text report output only
- `markdown_report.py`: Markdown report rendering only
- `llm_provider.py`: optional LLM provider protocol, config validation, and HTTP adapter (`pr-risk[llm]`) only
- `llm_summary.py`: minimized structured-evidence prompt contract, sanitization, output validation, and advisory summary generation only
- `docs/`: [GitHub Actions](docs/github-actions.md) and [GitLab CI](docs/gitlab-ci.md) usage guides, plus formal JSON report schema (`docs/schemas/report-v1.schema.json`, `schema_version` `"1.0"`)
- `tests/`: pytest tests

Important boundary:

- Keep JSON rendering in `cli.py`, terminal text rendering in `report.py`, and Markdown rendering in `markdown_report.py`.
- Keep CLI handling, report formatting, config parsing, and risk scoring outside both execution modules.
- Keep `risk.py`, `recommendation.py`, execution runners, and diff/patch analyzers completely free of LLM imports or dependencies.

## Rules

- Keep LLM/AI features strictly isolated inside `llm_provider.py` and `llm_summary.py` (opt-in only, non-authoritative). Enabling AI, disabling AI, or losing API connectivity must never change the deterministic risk score, uncapped score, risk level, recommendation, evidence, or CI exit status.
- Never allow an LLM to execute tools or commands, and never send captured build/test stdout/stderr, secrets, or raw repository source code/diffs to external providers by default.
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
- Preserve deterministic risk and execution scoring unless explicitly asked to change it.
- Do not change recommendation policy unless explicitly asked.
- Do not print or serialize captured build/test stdout or stderr in any format.

## Structured Evidence & Optional LLM Summaries

Every deterministic scoring contribution in `risk.py` emits an `EvidenceItem` (`id`, `kind`, `rule`, `category`, `file`, `old_file`, `old_lines`, `new_lines`, `observation`, `points`, `confidence`, `related_ids`), and `RiskResult.uncapped_score` equals `sum(item.points for item in evidence)` while `score = min(uncapped_score, 100)`. Evidence IDs use stable zero-padded prefixes (`CMAKE-NNN`, `API-NNN`, `SRC-NNN`, `DIR-NNN`, `TEST-NNN`, `DIFF-NNN`, `EXEC-NNN`). Granular patch matches use `kind="observation"` (`points=0`) linked via `related_ids` from their `kind="scoring"` items.

`--explain` is opt-in, requires the optional `pr-risk[llm]` extra (`httpx>=0.27`), and imports `llm_summary.py` lazily only when requested. Outbound prompts are strictly minimized to structured evidence metadata wrapped in `<untrusted_pr_evidence>` delimiters (never raw source code, raw diffs, command strings, build/test stdout/stderr, or secrets) and pass zero tools. Provider configuration reads `PR_RISK_LLM_PROVIDER`, `PR_RISK_LLM_MODEL`, `PR_RISK_LLM_BASE_URL`, `PR_RISK_LLM_API_KEY`, `PR_RISK_LLM_TIMEOUT`, `PR_RISK_LLM_MAX_TOKENS`, and `PR_RISK_LLM_MAX_INPUT_CHARS` (falling back to `OPENAI_API_KEY` only when `PR_RISK_LLM_PROVIDER=openai` and `PR_RISK_LLM_BASE_URL` is the official `https://api.openai.com/v1` endpoint). Any configuration, network, timeout, or validation failure degrades gracefully to `ExplanationResult(status="unavailable", ...)` without altering deterministic report fields or CI exit status.

## Execution Safety

`--run-checks` opts into running build/test commands from `.pr-risk.toml`. Local execution is the default and runs commands through the system shell without isolation. Docker execution requires a configured image and a running Docker installation. `--executor` overrides the executor selection, while Docker image and workdir settings come from the configuration.

- Run checks only for trusted repositories and trusted PRs/MRs. Never use `--run-checks` on untrusted PRs/MRs, including forks, or in a GitHub Actions `pull_request_target` workflow.
- Docker mounts the checkout writable and provides limited execution separation. Both executors require the same trust checks.
- Build/test failures and timeouts contribute to execution-aware risk scoring. A build failure or timeout skips the test and incurs no test penalty.

## CI Behavior

`--ci` controls exit status independently of report format. Configured commands still require `--run-checks`. The fail threshold comes from CLI `--fail-on`, then `[ci].fail_on`, then `never`. `--fail-on` requires `--ci`.

Use `medium` to fail on `MEDIUM` or `HIGH`, `high` to fail on `HIGH`, and `never` to disable risk-based failures. Meeting the selected threshold returns exit code `1`. Analysis and configuration errors can still fail independently.

## Commands

Install (deterministic core + tests):

```bash
pip install -e ".[dev]"
```

Install with optional LLM extra (`httpx`):

```bash
pip install -e ".[dev,llm]"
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

Run CLI Markdown output with merge-base comparison, trusted config ref, and a CI fail threshold:

```bash
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --config-ref origin/main --format markdown --ci --fail-on high
```

Run CLI with optional advisory AI evidence summary (requires `pr-risk[llm]` and `PR_RISK_LLM_API_KEY`; degrades gracefully if unavailable):

```bash
pr-risk analyze --repo . --base origin/main --diff-mode merge-base --explain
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
