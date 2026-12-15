# Changelog

All notable changes to `pr-risk` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.0] - 2026-12-15

### Added
- Structured deterministic `EvidenceItem` model in `risk.py` (`id`, `kind`, `rule`, `category`, `file`, `old_file`, `old_lines`, `new_lines`, `observation`, `points`, `confidence`, `related_ids`) with stable category-prefixed IDs (`CMAKE-NNN`, `API-NNN`, `SRC-NNN`, `DIR-NNN`, `TEST-NNN`, `DIFF-NNN`, `EXEC-NNN`) and `uncapped_score` accounting (`sum(item.points) == uncapped_score`) across JSON, terminal text, and Markdown reports (#8, PR #32).
- Isolated optional LLM provider abstraction (`llm_provider.py`) and minimized structured-evidence prompt contract (`llm_summary.py`) behind the optional `pr-risk[llm]` extra (`httpx>=0.27`), enforcing strict `https://` (or loopback `http://`) endpoint validation, `OPENAI_API_KEY` official-endpoint scoping, zero-tool requests, async cancellable deadlines, response byte/char caps, `<untrusted_pr_evidence>` delimiters, and strict evidence-ID citation validation (#9, PR #33).
- Opt-in `--explain` CLI workflow with `ExplanationResult` graceful fallback (`status: "unavailable"`) across text, Markdown, and JSON reports, Markdown/HTML escaping for advisory output, and strict deterministic invariance so `--explain` never alters `score`, `uncapped_score`, `level`, `recommendation`, `evidence`, or `--ci` exit status (#10, PR #34).
- Dedicated `Test LLM extra` GitHub Actions CI job verifying `httpx` mock-transport tests and the full suite under `pr-risk[dev,llm]` (#10, PR #34).

### Changed
- Updated `README.md`, `docs/github-actions.md`, `docs/gitlab-ci.md`, and `AGENTS.md` to document structured evidence fields, `--explain` configuration, privacy boundaries, non-authoritative guardrails, and `v0.9.0` pinned installation tags (#11, PR #39, #35).

## [0.8.1] - 2026-12-09

### Added
- Trusted configuration loading independent of the PR checkout via `--config <path>` and `--config-ref <ref>`, preventing PRs from weakening their own policy weights, thresholds, `[ci].fail_on`, or `[commands]`.
- Explicit merge-base comparison mode (`--diff-mode merge-base` and `--head <ref>`) while keeping `working-tree` as the backward-compatible default.
- Resolved analysis metadata (`diff_mode`, `base_ref`, `base_sha`, `head_ref`, `head_sha`, `merge_base_sha`, and `config_source`) across JSON, terminal text, and Markdown reports.
- Cross-platform GitHub Actions CI matrix running `pytest`, CLI smoke checks, and package builds on Linux, Windows, and macOS (Python 3.11–3.13).
- Hunk line number tracking (`PatchLine.line_number`) from unified diff `@@` headers.
- MIT `LICENSE`, `CHANGELOG.md`, and complete PEP 621 build metadata in `pyproject.toml`.

### Changed
- Removed unused runtime dependencies `typer` and `gitpython` from `pyproject.toml` (retaining `rich`).
- Updated `README.md`, `AGENTS.md`, `docs/github-actions.md`, and `docs/gitlab-ci.md` to reflect `v0.8.1` flags, structured `ConfigError` handling, and the updated roadmap.

### Fixed
- Hardened Git diff, numstat, and patch parsing (`-c core.quotePath=false`, `-z`, explicit UTF-8 decoding) for renames, deleted files, quoted/non-ASCII paths, spaces, `" b/"` substrings, mode-only diffs, and binary files.
- Fixed nested `subdir/CMakeLists.txt` files not emitting CMake patch signals in `cmake_analysis.py`.

## [0.8.0] - 2026-12-01

### Added
- Configurable team risk policies in `.pr-risk.toml` (`[policy.weights]`, `[policy.thresholds]`, `[policy.limits]`) with strict validation and clean `ConfigError` exit code `1` handling.

## [0.7.0]

### Added
- Markdown report output (`--format markdown`).
- CI mode (`--ci`) and configurable fail thresholds (`--fail-on never|medium|high` and `[ci].fail_on`).
- GitHub Actions and GitLab CI integration guides (`docs/github-actions.md`, `docs/gitlab-ci.md`).

## [0.6.0]

### Added
- Docker command execution (`--executor docker`, `[docker].image`, `[docker].workdir`) alongside local execution.

## [0.5.1]

### Fixed
- Stability and reporting polish for execution-aware risk scoring.

## [0.5.0]

### Added
- Execution-aware risk scoring penalties for failed and timed-out build/test commands and merge/review recommendations.

## [0.4.0]

### Added
- Opt-in local build/test check execution (`--run-checks`) configured through `.pr-risk.toml`.

## [0.3.0]

### Added
- Heuristic CMake and C++ header/API patch signal detection from unified Git diffs.

## [0.2.0]

### Added
- Git numstat parsing, diff-size/churn-aware scoring, and JSON output (`--format json`).

## [0.1.0]

### Added
- Initial deterministic file-path risk classification CLI for C++/CMake repositories.
