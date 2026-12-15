import io
import re

from rich.console import Console

from pr_risk import report as report_module
from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.llm_summary import CitedClaim, ExplanationResult, LLMSummary
from pr_risk.report import print_report
from pr_risk.risk import EvidenceItem, RiskResult
from pr_risk.runner import CommandResult, ExecutionResult


def test_print_report_outputs_changed_files_and_risk_summary(capsys):
    risk = RiskResult(
        score=75,
        level="HIGH",
        reasons=["Changed CMake files", "No test files changed"],
    )

    print_report(["CMakeLists.txt", "src/widget.cpp"], risk)

    output = capsys.readouterr().out
    assert "PR Risk Report" in output
    assert "Changed Files" in output
    assert "CMakeLists.txt" in output
    assert "src/widget.cpp" in output
    assert "Risk score: 75/100" in output
    assert "Risk level: HIGH" in output
    assert "Recommendation:" in output
    assert "- Require senior review." in output
    assert "Reasons:" in output
    assert "- Changed CMake files" in output
    assert "- No test files changed" in output


def test_print_report_outputs_diff_stats_when_provided(capsys):
    risk = RiskResult(score=20, level="LOW", reasons=["Small change"])
    diff_stats = DiffStats(
        files_changed=3,
        lines_added=12,
        lines_deleted=5,
        total_churn=17,
        binary_files_changed=1,
    )

    print_report(["src/widget.cpp"], risk, diff_stats)

    output = capsys.readouterr().out
    assert "Diff Stats" in output
    assert "Files changed" in output
    assert "3" in output
    assert "Lines added" in output
    assert "12" in output
    assert "Lines deleted" in output
    assert "5" in output
    assert "Total churn" in output
    assert "17" in output
    assert "Binary files changed" in output
    assert "1" in output


def test_print_report_outputs_cmake_patch_signals(capsys):
    risk = RiskResult(score=25, level="LOW", reasons=["Build system files changed"])

    print_report(
        ["CMakeLists.txt"],
        risk,
        cmake_signals=["Link dependencies changed", "Package dependency changed"],
    )

    output = capsys.readouterr().out
    assert "Patch Signals:" in output
    assert "CMake:" in output
    assert "- Link dependencies changed" in output
    assert "- Package dependency changed" in output


def test_print_report_outputs_api_patch_signals(capsys):
    risk = RiskResult(score=25, level="LOW", reasons=["Header/API files changed"])

    print_report(
        ["include/widget.hpp"],
        risk,
        api_signals=["API-like header change detected in include/widget.hpp"],
    )

    output = capsys.readouterr().out
    assert "Patch Signals:" in output
    assert "Header/API:" in output
    assert "- API-like header change detected in include/widget.hpp" in output


def test_print_report_outputs_no_patch_signals_cleanly(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, cmake_signals=[], api_signals=[])

    output = capsys.readouterr().out
    assert "Patch Signals:" in output
    assert "No patch signals detected" in output
    assert "CMake:" not in output
    assert "Header/API:" not in output


def test_print_report_omits_execution_checks_when_not_provided(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk)

    output = capsys.readouterr().out
    assert "Execution Checks:" not in output
    assert "Executor:" not in output


def test_print_report_outputs_executor_when_execution_checks_are_provided(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(
            build=_command_result("build", 0, 12.4),
            test=_command_result("test", 8, 5.1),
            executor="docker",
        ),
    )

    output = capsys.readouterr().out
    assert "Execution Checks:" in output
    assert "Executor: docker" in output
    assert "- Build: passed (exit code 0, 12.4s)" in output
    assert "- Test: failed (exit code 8, 5.1s)" in output


def test_print_report_outputs_normal_review_recommendation(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk)

    output = capsys.readouterr().out
    assert "Recommendation:" in output
    assert "- Normal review." in output


def test_print_report_outputs_build_failed_recommendation(capsys):
    risk = RiskResult(score=75, level="HIGH", reasons=["Header/API files changed", "Build failed"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(
            build=_command_result("build", 1, 2.0),
            test=None,
            test_skipped=True,
            test_skip_reason="Build failed",
        ),
    )

    output = capsys.readouterr().out
    assert "Recommendation:" in output
    assert "- Do not merge until build passes." in output


def test_print_report_outputs_no_execution_commands_configured(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=None, test=None, executor="docker"))

    output = capsys.readouterr().out
    assert "Execution Checks:" in output
    assert "Executor: docker" in output
    assert "No execution commands configured" in output


def test_print_report_outputs_build_not_configured(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=None, test=_command_result("test", 0, 2.3)))

    output = capsys.readouterr().out
    assert "- Build: not configured" in output


def test_print_report_outputs_build_passed(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=_command_result("build", 0, 12.4), test=None))

    output = capsys.readouterr().out
    assert "- Build: passed (exit code 0, 12.4s)" in output


def test_print_report_outputs_build_failed(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=_command_result("build", 8, 5.1), test=None))

    output = capsys.readouterr().out
    assert "- Build: failed (exit code 8, 5.1s)" in output


def test_print_report_outputs_build_timed_out(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(build=_command_result("build", None, 10.0, timed_out=True), test=None),
    )

    output = capsys.readouterr().out
    assert "- Build: timed out (10.0s)" in output


def test_print_report_outputs_test_not_configured(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=_command_result("build", 0, 1.2), test=None))

    output = capsys.readouterr().out
    assert "- Test: not configured" in output


def test_print_report_outputs_test_passed(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(
            build=_command_result("build", 0, 1.2),
            test=_command_result("test", 0, 3.4),
        ),
    )

    output = capsys.readouterr().out
    assert "- Test: passed (exit code 0, 3.4s)" in output


def test_print_report_outputs_test_failed(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report([], risk, execution_result=ExecutionResult(build=None, test=_command_result("test", 8, 5.1)))

    output = capsys.readouterr().out
    assert "- Test: failed (exit code 8, 5.1s)" in output


def test_print_report_outputs_test_timed_out(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(build=None, test=_command_result("test", None, 10.0, timed_out=True)),
    )

    output = capsys.readouterr().out
    assert "- Test: timed out (10.0s)" in output


def test_print_report_outputs_test_skipped_with_reason(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(
            build=_command_result("build", 1, 2.0),
            test=None,
            test_skipped=True,
            test_skip_reason="Build failed",
        ),
    )

    output = capsys.readouterr().out
    assert "- Test: skipped (Build failed)" in output


def test_print_report_does_not_output_execution_stdout_or_stderr(capsys):
    risk = RiskResult(score=0, level="LOW", reasons=["No changed files"])

    print_report(
        [],
        risk,
        execution_result=ExecutionResult(
            build=_command_result("build", 0, 1.0, stdout="secret stdout", stderr="secret stderr"),
            test=None,
        ),
    )

    output = capsys.readouterr().out
    assert "secret stdout" not in output
    assert "secret stderr" not in output


def test_print_report_outputs_analysis_metadata_when_provided(capsys):
    risk = RiskResult(score=25, level="LOW", reasons=["reason"])
    metadata = DiffMetadata(
        diff_mode="merge-base",
        base_ref="origin/main",
        base_sha="a" * 40,
        head_ref="HEAD",
        head_sha="b" * 40,
        merge_base_sha="c" * 40,
    )

    print_report(
        ["src/widget.cpp"],
        risk,
        diff_metadata=metadata,
        config_source=ConfigSource(kind="git-ref", location="origin/main:.pr-risk.toml", commit_sha="a" * 40),
    )

    output = capsys.readouterr().out
    assert "Analysis Metadata:" in output
    assert "- Diff mode: merge-base" in output
    assert f"- Base: origin/main ({'a' * 40})" in output
    assert f"- Head: HEAD ({'b' * 40})" in output
    assert f"- Merge base: {'c' * 40}" in output
    assert f"- Config source: git-ref (origin/main:.pr-risk.toml, {'a' * 40})" in output


def test_print_report_outputs_structured_evidence_and_uncapped_score(capsys):
    risk = RiskResult(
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
    )

    print_report(["include/widget.hpp"], risk)

    output = capsys.readouterr().out
    assert "Risk score: 100/100 (uncapped: 140)" in output
    assert "Evidence:" in output
    assert "- [API-001] (+25, deterministic) Header/API files changed (include/widget.hpp) [include/widget.hpp]" in output
    assert "- [API-002] (observation, heuristic) API-like header change detected in include/widget.hpp (function) [include/old_widget.hpp -> include/widget.hpp (old:42, new:58)]" in output
    assert "- [API-003] (+15, heuristic) API-like header changes detected (include/widget.hpp) (refs: API-002)" in output
    assert "AI Evidence Summary (Advisory):" not in output


def test_print_report_outputs_advisory_explanation_on_success(capsys):
    risk = RiskResult(score=40, level="MEDIUM", reasons=["Header/API files changed"])
    explanation = ExplanationResult(
        status="ok",
        provider="openai",
        model="gpt-4o-mini",
        summary=LLMSummary(
            executive_summary="Header update affects public interface declarations.",
            reviewer_focus_areas=(
                CitedClaim(text="Verify signature compatibility in include/widget.hpp.", evidence_ids=("API-001",)),
            ),
            potential_regression_hypotheses=(
                CitedClaim(text="Downstream callers may fail to compile.", evidence_ids=("API-001", "API-002")),
            ),
            suggested_tests=(
                CitedClaim(text="Add compile-time API contract test.", evidence_ids=("API-001",)),
            ),
            referenced_evidence_ids=("API-001", "API-002"),
            provider="openai",
            model="gpt-4o-mini",
        ),
    )

    print_report(["include/widget.hpp"], risk, explanation=explanation)

    output = capsys.readouterr().out
    assert "AI Evidence Summary (Advisory):" in output
    assert "Advisory AI interpretation only" in output
    assert "Provider: openai (gpt-4o-mini)" in output
    assert "Executive Summary:" in output
    assert "- Header update affects public interface declarations." in output
    assert "Reviewer Focus Areas:" in output
    assert "- Verify signature compatibility in include/widget.hpp. [API-001]" in output
    assert "Potential Regression Scenarios (Hypotheses):" in output
    assert "- [Hypothesis] Downstream callers may fail to compile. [API-001, API-002]" in output
    assert "Suggested Additional Tests:" in output
    assert "- Add compile-time API contract test. [API-001]" in output
    assert "Referenced Evidence IDs: API-001, API-002" in output


def test_print_report_outputs_advisory_explanation_unavailable_notice(capsys):
    risk = RiskResult(score=25, level="LOW", reasons=["Header/API files changed"])
    explanation = ExplanationResult(
        status="unavailable",
        provider="openai",
        model="gpt-4o-mini",
        error_type="timeout",
        error="LLM provider request exceeded total deadline of 5s",
    )

    print_report(["include/widget.hpp"], risk, explanation=explanation)

    output = capsys.readouterr().out
    assert "AI Evidence Summary (Advisory):" in output
    assert "- Status: unavailable (timeout)" in output
    assert "- Provider: openai (gpt-4o-mini)" in output
    assert "- Notice: LLM provider request exceeded total deadline of 5s" in output


_DISALLOWED_TERMINAL_CONTROL_OR_BIDI_RE = re.compile(
    r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def test_print_report_disables_rich_markup_and_strips_ansi_control_bidi_and_surrogates(
    monkeypatch,
):
    recorded_console: Console | None = None

    def _make_console(*args, **kwargs):
        nonlocal recorded_console
        recorded_console = Console(force_terminal=True, record=True, width=200, **kwargs)
        return recorded_console

    monkeypatch.setattr(report_module, "Console", _make_console)

    changed_files = [
        "src/[bold red]PWNED[/bold red][link=https://evil.com]click[/link].cpp",
        "src/\x1b[31mred\x1b[0m_\x9b31mc1_\x1b]0;title\x07\x1b]8;;https://evil.com\x1b\\link\x1b]8;;\x1b\\\x9d52;c;abc\x9c\x1bP+q\x1b\\.cpp",
        "src/trojan\u202eppc.txt\u2066iso\u2069\u200e\u200f\u061c.cpp",
        "src/line1\n| 99 | fake_row |\r\u2028\x00null.cpp",
        "src/surrogate_\ud800_\udfff_über_日本語.cpp",
        'src/my "quoted" `backtick` | pipe <angle>.cpp',
    ]
    risk = RiskResult(
        score=80,
        uncapped_score=90,
        level="HIGH [bold red]FAKE[/bold red]\x1b[31m",
        reasons=[
            "Reason [red]markup[/red] \x1b[31mANSI\x1b[0m \x9b32mC1\u202e\ud800",
        ],
        evidence=[
            EvidenceItem(
                id="API-001[red]x[/red]",
                rule="header_api_files_changed",
                category="api",
                file="include/[link=https://evil.com]hdr[/link]\x1b]0;t\x07\u202e.hpp",
                old_file="include/old_\ud800.hpp",
                old_lines=(1,),
                new_lines=(2,),
                observation="Obs [bold]markup[/bold] \x1b[31mred\x1b[0m \x9b31mc1 \u202ebidi \x00null\nfake line",
                points=25,
                confidence="deterministic\x1b[0m",
                kind="scoring",
                related_ids=("API-002[red]ref[/red]\x1b[31m",),
            ),
        ],
    )
    metadata = DiffMetadata(
        diff_mode="merge-base[red]x[/red]",
        base_ref="origin/[bold]main[/bold]\x1b[31m\u202e",
        base_sha="a" * 40 + "\ud800",
        head_ref="feat/[link=https://evil.com]pr[/link]\x1b]0;title\x07",
        head_sha="b" * 40 + "\x9b0m",
        merge_base_sha="c" * 40,
    )
    config_source = ConfigSource(
        kind="git-ref[red]k[/red]",
        location="origin/main:.pr-risk.toml[bold]x[/bold]\x1b[31m\u202e\ud800",
        commit_sha="d" * 40,
    )
    execution = ExecutionResult(
        build=_command_result("build", 1, 2.0),
        test=None,
        executor="docker[red]exec[/red]\x1b[31m\u202e",
        test_skipped=True,
        test_skip_reason="Build [bold]failed[/bold]\x1b]8;;https://evil.com\x1b\\link\x1b]8;;\x1b\\\ud800",
    )
    explanation = ExplanationResult(
        status="ok",
        provider="openai[red]p[/red]\x1b[31m",
        model="gpt-4o[bold]m[/bold]\u202e",
        summary=LLMSummary(
            executive_summary="Summary [bold red]FAKE[/bold red]\x1b[31m\x9b31m\u202e\ud800\nNext",
            reviewer_focus_areas=(
                CitedClaim(
                    text="Focus [link=https://evil.com]click[/link]\x1b]0;title\x07\x00",
                    evidence_ids=("API-001[red]x[/red]",),
                ),
            ),
            potential_regression_hypotheses=(
                CitedClaim(text="Hyp \u2066iso\u2069\x1b[33m", evidence_ids=("API-001",)),
            ),
            suggested_tests=(CitedClaim(text="Test über_日本語.cpp", evidence_ids=("API-001",)),),
            referenced_evidence_ids=("API-001[red]x[/red]",),
            provider="openai[red]p[/red]\x1b[31m",
            model="gpt-4o[bold]m[/bold]\u202e",
        ),
    )

    print_report(
        changed_files,
        risk,
        cmake_signals=["CMake [red]signal[/red]\x1b[31m\u202e\ud800"],
        api_signals=["API [link=https://evil.com]signal[/link]\x9b31m\x00"],
        execution_result=execution,
        diff_metadata=metadata,
        config_source=config_source,
        explanation=explanation,
    )

    assert recorded_console is not None
    plain_text = recorded_console.export_text(clear=False, styles=False)
    styled_text = recorded_console.export_text(clear=True, styles=True)

    # Valid UTF-8 with zero unpaired surrogates and zero control/BiDi sequences in plain output
    assert styled_text
    plain_text.encode("utf-8")
    styled_text.encode("utf-8")
    assert _DISALLOWED_TERMINAL_CONTROL_OR_BIDI_RE.search(plain_text) is None

    # Rich markup tags are preserved literally (never parsed as Rich styles or OSC-8 hyperlinks)
    assert "[bold red]PWNED[/bold red]" in plain_text
    assert "[bold red]PWNED[/bold red]" in styled_text
    assert "[link=https://evil.com]click[/link]" in plain_text
    assert "[red]markup[/red]" in plain_text
    assert "[bold]markup[/bold]" in plain_text
    assert "[red]signal[/red]" in plain_text
    assert "[bold]main[/bold]" in plain_text
    assert "[bold]failed[/bold]" in plain_text
    assert "[bold red]FAKE[/bold red]" in plain_text
    assert "über_日本語.cpp" in plain_text

    # No attacker-injected OSC hyperlinks, OSC titles, OSC 52, DCS, or 8-bit C1 sequences in styled output
    assert "\x1b]" not in styled_text
    assert "\x1bP" not in styled_text
    assert "\x9b" not in styled_text
    assert "\x9d" not in styled_text
    assert "\u202e" not in styled_text
    assert "\u2066" not in styled_text
    assert "\x00" not in styled_text
    # No red foreground ANSI style injected from untrusted [bold red] markup, and no auto-highlighting
    assert "\x1b[1;31mPWNED" not in styled_text
    assert "\x1b[4;94mhttps://evil.com" not in styled_text


def test_print_report_hardens_advisory_unavailable_metadata_and_error(monkeypatch):
    recorded_console: Console | None = None

    def _make_console(*args, **kwargs):
        nonlocal recorded_console
        recorded_console = Console(force_terminal=True, record=True, width=200, **kwargs)
        return recorded_console

    monkeypatch.setattr(report_module, "Console", _make_console)

    risk = RiskResult(score=25, level="LOW", reasons=["Header/API files changed"])
    explanation = ExplanationResult(
        status="unavailable",
        provider="openai[red]p[/red]\x1b[31m\ud800",
        model="gpt-4o\x9b31m\u202e",
        error_type="response[bold]err[/bold]\x1b]0;t\x07",
        error="Failure [link=https://evil.com]click[/link]\x1b[31m\u202e\ud800\nsecond line",
    )

    print_report(["include/widget.hpp"], risk, explanation=explanation)

    assert recorded_console is not None
    plain_text = recorded_console.export_text(clear=False, styles=False)
    styled_text = recorded_console.export_text(clear=True, styles=True)
    assert styled_text
    plain_text.encode("utf-8")
    assert _DISALLOWED_TERMINAL_CONTROL_OR_BIDI_RE.search(plain_text) is None
    assert "[red]p[/red]" in plain_text
    assert "[red]p[/red]" in styled_text
    assert "[bold]err[/bold]" in plain_text
    assert "[link=https://evil.com]click[/link]" in plain_text
    assert "\x1b]" not in styled_text
    assert "\x9b" not in styled_text


def test_print_report_handles_narrow_non_utf8_console_encoding_without_crashing(monkeypatch):
    raw_buffer = io.BytesIO()
    cp1252_stream = io.TextIOWrapper(raw_buffer, encoding="cp1252", errors="strict")

    monkeypatch.setattr(
        report_module,
        "Console",
        lambda *args, **kwargs: Console(file=cp1252_stream, force_terminal=False, width=120, **kwargs),
    )

    risk = RiskResult(score=25, level="LOW", reasons=["Header/API files changed (日本語)"])
    print_report(["src/über_日本語.cpp", "src/bad_\ud800.cpp"], risk)
    cp1252_stream.flush()

    decoded = raw_buffer.getvalue().decode("cp1252")
    assert "PR Risk Report" in decoded
    assert "src/über_???.cpp" in decoded
    assert "src/bad_?.cpp" in decoded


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
