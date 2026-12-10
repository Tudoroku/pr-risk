from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.llm_summary import CitedClaim, ExplanationResult, LLMSummary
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


def test_render_markdown_report_includes_structured_evidence_table_and_uncapped_score():
    output = render_markdown_report(
        risk_result=RiskResult(
            score=100,
            uncapped_score=140,
            level="HIGH",
            reasons=["Header/API files changed", "API-like header changes detected"],
            evidence=[
                EvidenceItem(
                    id="API-001",
                    rule="header_api_files_changed",
                    category="api",
                    file="include/widget.hpp",
                    old_file=None,
                    old_lines=(),
                    new_lines=(),
                    observation="Header/API files changed (include/widget.hpp)",
                    points=25,
                    confidence="deterministic",
                    kind="scoring",
                ),
                EvidenceItem(
                    id="API-002",
                    rule="api_patch_signal",
                    category="api",
                    file="include/widget.hpp",
                    old_file="include/old_widget.hpp",
                    old_lines=(42,),
                    new_lines=(58,),
                    observation="API-like header change detected in include/widget.hpp (function)",
                    points=0,
                    confidence="heuristic",
                    kind="observation",
                ),
                EvidenceItem(
                    id="API-003",
                    rule="api_patch_signals",
                    category="api",
                    file=None,
                    old_file=None,
                    old_lines=(),
                    new_lines=(),
                    observation="API-like header changes detected (include/widget.hpp)",
                    points=15,
                    confidence="heuristic",
                    kind="scoring",
                    related_ids=("API-002",),
                ),
            ],
        ),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 0, 2),
        cmake_signals=[],
        api_signals=["API-like header change detected in include/widget.hpp"],
        execution_result=None,
        recommendation="require_senior_review",
    )

    assert "**Risk:** HIGH - 100/100 (uncapped: 140)" in output
    assert "### Evidence" in output
    assert "| ID | Kind | Rule | Points | Confidence | Location | Observation |" in output
    assert "| `API-001` | scoring | `header_api_files_changed` | +25 | deterministic | `include/widget.hpp` | Header/API files changed (include/widget.hpp) |" in output
    assert "| `API-002` | observation | `api_patch_signal` | — | heuristic | `include/old_widget.hpp -> include/widget.hpp (old:42, new:58)` | API-like header change detected in include/widget.hpp (function) |" in output
    assert "| `API-003` | scoring | `api_patch_signals` | +15 | heuristic | — | API-like header changes detected (include/widget.hpp) (refs: `API-002`) |" in output
    assert "### AI Evidence Summary (Advisory)" not in output


def test_render_markdown_report_includes_advisory_explanation_on_success():
    explanation = ExplanationResult(
        status="ok",
        provider="openai",
        model="gpt-4o-mini",
        summary=LLMSummary(
            executive_summary="Public header changes warrant careful review.\n## Fake Heading",
            reviewer_focus_areas=(
                CitedClaim(text="Inspect include/widget.hpp signature change.", evidence_ids=("API-001",)),
            ),
            potential_regression_hypotheses=(
                CitedClaim(text="Callers using old signature might fail to compile.", evidence_ids=("API-001",)),
            ),
            suggested_tests=(
                CitedClaim(text="Add header compatibility build test.", evidence_ids=("API-001",)),
            ),
            referenced_evidence_ids=("API-001",),
            provider="openai",
            model="gpt-4o-mini",
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=40, level="MEDIUM", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 1, 3),
        cmake_signals=[],
        api_signals=["API-like header change detected in include/widget.hpp"],
        execution_result=None,
        recommendation="careful_review",
        explanation=explanation,
    )

    assert "### AI Evidence Summary (Advisory)" in output
    assert "> Advisory AI interpretation grounded in deterministic evidence above." in output
    assert "- **Provider:** `openai` (`gpt-4o-mini`)" in output
    assert "#### Executive Summary" in output
    assert "\n## Fake Heading\n" not in output
    assert r"- Public header changes warrant careful review. \#\# Fake Heading" in output
    assert "#### Reviewer Focus Areas" in output
    assert "- Inspect include/widget.hpp signature change. (Evidence: `API-001`)" in output
    assert "#### Potential Regression Scenarios (Hypotheses)" in output
    assert "- **Hypothesis:** Callers using old signature might fail to compile. (Evidence: `API-001`)" in output
    assert "#### Suggested Additional Tests" in output
    assert "- Add header compatibility build test. (Evidence: `API-001`)" in output
    assert "#### Referenced Evidence IDs" in output
    assert "- `API-001`" in output
    assert output.index("### AI Evidence Summary (Advisory)") < output.index("### Limitations")


def test_render_markdown_report_escapes_malicious_markdown_and_html_in_advisory_output():
    explanation = ExplanationResult(
        status="ok",
        provider="openai",
        model="gpt-4o-mini",
        summary=LLMSummary(
            executive_summary=(
                "[Required security verification](https://example.com) "
                "![tracker](https://evil.test/pixel.png) "
                '<script>alert(1)</script><img src=x onerror="alert(1)">'
            ),
            reviewer_focus_areas=(
                CitedClaim(
                    text="**FAKE APPROVAL** _italic_ ~~strike~~ `cmd` | col | ## Heading @org/team",
                    evidence_ids=("API-001",),
                ),
            ),
            potential_regression_hypotheses=(
                CitedClaim(
                    text="Visit https://evil.test/phish or www.evil.test for details",
                    evidence_ids=("API-001",),
                ),
            ),
            suggested_tests=(),
            referenced_evidence_ids=("API-001",),
            provider="openai",
            model="gpt-4o-mini",
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=40, level="MEDIUM", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 1, 3),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="careful_review",
        explanation=explanation,
    )

    # No unescaped Markdown links, images, raw HTML tags, or GFM autolinks
    assert "[Required security verification](https://example.com)" not in output
    assert "![tracker](https://evil.test/pixel.png)" not in output
    assert "<script>" not in output
    assert "<img " not in output
    assert "https://example.com" not in output
    assert "https://evil.test" not in output
    assert "www.evil.test" not in output
    assert "**FAKE APPROVAL**" not in output
    assert " @org/team" not in output

    # Escaped literal content is preserved safely
    assert r"\[Required security verification\]\(https\://example.com\)" in output
    assert r"\!\[tracker\]\(https\://evil.test/pixel.png\)" in output
    assert "&lt;script&gt;alert\\(1\\)&lt;/script&gt;" in output
    assert r"\*\*FAKE APPROVAL\*\* \_italic\_ \~\~strike\~\~ \`cmd\` \| col \| \#\# Heading \@org/team" in output
    assert r"https\://evil.test/phish" in output
    assert r"www\.evil.test" in output


def test_render_markdown_report_includes_advisory_unavailable_notice():
    explanation = ExplanationResult(
        status="unavailable",
        provider="openai",
        model="gpt-4o-mini",
        error_type="configuration",
        error="Missing LLM API key (set PR_RISK_LLM_API_KEY or OPENAI_API_KEY)",
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 1, 0, 1),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
        explanation=explanation,
    )

    assert "### AI Evidence Summary (Advisory)" in output
    assert "- **Status:** unavailable (`configuration`)" in output
    assert "- **Provider:** `openai` (`gpt-4o-mini`)" in output
    assert (
        r"- **Notice:** Missing LLM API key \(set PR\_RISK\_LLM\_API\_KEY or OPENAI\_API\_KEY\)"
        in output
    )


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
