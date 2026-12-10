from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.markdown_report import render_markdown_report
from pr_risk.risk import EvidenceItem, RiskResult
from pr_risk.runner import CommandResult, ExecutionResult


def test_render_markdown_report_includes_core_sections():
    output = render_markdown_report(
        risk_result=RiskResult(
            score=82,
            level="HIGH",
            reasons=[
                "CMake/build files changed",
                "API-like header changes detected",
                "Build failed",
            ],
        ),
        changed_files=["src/foo.cpp", "include/foo.hpp"],
        diff_stats=DiffStats(
            files_changed=2,
            lines_added=120,
            lines_deleted=20,
            total_churn=140,
            binary_files_changed=0,
        ),
        cmake_signals=["build target changed"],
        api_signals=["public header changed"],
        execution_result=ExecutionResult(
            build=_command_result("build", exit_code=1, duration_seconds=8.2),
            test=None,
            executor="docker",
            test_skipped=True,
            test_skip_reason="Build failed",
        ),
        recommendation="do_not_merge_until_build_passes",
    )

    assert "## PR Risk Report" in output
    assert "**Risk:** HIGH - 82/100" in output
    assert "**Recommendation:** Do not merge until build passes." in output
    assert "### Reasons" in output
    assert "- CMake/build files changed" in output
    assert "- API-like header changes detected" in output
    assert "- Build failed" in output
    assert "### Changed Files" in output
    assert "- src/foo.cpp" in output
    assert "- include/foo.hpp" in output
    assert "### Diff Stats" in output
    assert "- Files changed: 2" in output
    assert "- Lines added: 120" in output
    assert "- Lines deleted: 20" in output
    assert "- Total churn: 140" in output
    assert "- Binary files changed: 0" in output
    assert "### Patch Signals" in output
    assert "- CMake: build target changed" in output
    assert "- API: public header changed" in output
    assert "### Execution Checks" in output
    assert "Executor: docker" in output
    assert "- Build: failed (exit code 1, 8.2s)" in output
    assert "- Test: skipped (Build failed)" in output
    assert "### Limitations" in output
    assert "- Static heuristic analysis only." in output
    assert "- Configured checks depend on repository-provided commands." in output
    assert "- stdout/stderr are not included in this report." in output


def test_render_markdown_report_says_no_changed_files():
    output = render_markdown_report(
        risk_result=RiskResult(score=0, level="LOW", reasons=["No changed files"]),
        changed_files=[],
        diff_stats=DiffStats(0, 0, 0, 0),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Changed Files\n_No changed files._" in output


def test_render_markdown_report_no_patch_signals_exact_text():
    output = render_markdown_report(
        risk_result=RiskResult(score=0, level="LOW", reasons=["No changed files"]),
        changed_files=[],
        diff_stats=DiffStats(0, 0, 0, 0),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Patch Signals\n_None detected._" in output


def test_render_markdown_report_omits_execution_checks_when_not_run():
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Execution Checks" not in output
    assert "Executor:" not in output


def test_render_markdown_report_does_not_include_stdout_or_stderr():
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=ExecutionResult(
            build=_command_result(
                "build",
                exit_code=0,
                duration_seconds=1.2,
                stdout="secret stdout",
                stderr="secret stderr",
            ),
            test=None,
        ),
        recommendation="normal_review",
    )

    assert "secret stdout" not in output
    assert "secret stderr" not in output


def test_render_markdown_report_includes_analysis_metadata_when_provided():
    metadata = DiffMetadata(
        diff_mode="merge-base",
        base_ref="origin/main",
        base_sha="a" * 40,
        head_ref="HEAD",
        head_sha="b" * 40,
        merge_base_sha="c" * 40,
    )
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
        diff_metadata=metadata,
        config_source=ConfigSource(kind="git-ref", location="origin/main:.pr-risk.toml", commit_sha="a" * 40),
    )

    assert "### Analysis Metadata" in output
    assert "- Diff mode: `merge-base`" in output
    assert f"- Base: `origin/main` (`{'a' * 40}`)" in output
    assert f"- Head: `HEAD` (`{'b' * 40}`)" in output
    assert f"- Merge base: `{'c' * 40}`" in output
    assert f"- Config source: `git-ref` (`origin/main:.pr-risk.toml`, `{'a' * 40}`)" in output


def test_render_markdown_report_includes_structured_evidence_table():
    output = render_markdown_report(
        risk_result=RiskResult(
            score=40,
            level="MEDIUM",
            reasons=["Header/API files changed", "API-like header changes detected"],
            evidence=[
                EvidenceItem(
                    id="API-001",
                    rule="header_api_files_changed",
                    category="api",
                    file="include/widget.hpp",
                    lines=(),
                    observation="Header/API files changed (include/widget.hpp)",
                    points=25,
                    confidence="deterministic",
                ),
                EvidenceItem(
                    id="API-002",
                    rule="api_patch_signals",
                    category="api",
                    file="include/widget.hpp",
                    lines=(42, 48),
                    observation="API-like header change detected in include/widget.hpp (function)",
                    points=15,
                    confidence="heuristic",
                ),
                EvidenceItem(
                    id="TEST-001",
                    rule="missing_tests",
                    category="tests",
                    file=None,
                    lines=(),
                    observation="No test files changed",
                    points=0,
                    confidence="heuristic",
                ),
            ],
        ),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 0, 2),
        cmake_signals=[],
        api_signals=["API-like header change detected in include/widget.hpp"],
        execution_result=None,
        recommendation="careful_review",
    )

    assert "### Evidence" in output
    assert "| ID | Rule | Points | Confidence | Location | Observation |" in output
    assert "| `API-001` | `header_api_files_changed` | +25 | deterministic | `include/widget.hpp` | Header/API files changed (include/widget.hpp) |" in output
    assert "| `API-002` | `api_patch_signals` | +15 | heuristic | `include/widget.hpp:42,48` | API-like header change detected in include/widget.hpp (function) |" in output
    assert "| `TEST-001` | `missing_tests` | +0 | heuristic | — | No test files changed |" in output


def _command_result(
    name: str,
    exit_code: int | None,
    duration_seconds: float,
    timed_out: bool = False,
    stdout: str = "",
    stderr: str = "",
) -> CommandResult:
    return CommandResult(
        name=name,
        command=f"{name} command",
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        duration_seconds=duration_seconds,
    )
