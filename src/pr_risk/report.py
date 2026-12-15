from __future__ import annotations

from typing import TYPE_CHECKING

from rich import box
from rich.console import Console
from rich.table import Table

from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.recommendation import recommend_review
from pr_risk.risk import EvidenceItem, RiskResult
from pr_risk.runner import CommandResult, ExecutionResult

if TYPE_CHECKING:
    from pr_risk.llm_summary import CitedClaim, ExplanationResult

_RECOMMENDATION_MESSAGES = {
    "do_not_merge_until_build_passes": "Do not merge until build passes.",
    "do_not_merge_until_tests_pass": "Do not merge until tests pass.",
    "investigate_execution_timeout": "Investigate execution timeout.",
    "require_senior_review": "Require senior review.",
    "careful_review": "Careful review.",
    "normal_review": "Normal review.",
}


def print_report(
    changed_files: list[str],
    risk: RiskResult,
    diff_stats: DiffStats | None = None,
    cmake_signals: list[str] | None = None,
    api_signals: list[str] | None = None,
    execution_result: ExecutionResult | None = None,
    *,
    diff_metadata: DiffMetadata | None = None,
    config_source: ConfigSource | None = None,
    explanation: ExplanationResult | None = None,
) -> None:
    console = Console()

    console.print("PR Risk Report", style="bold")
    if diff_metadata is not None or config_source is not None:
        _print_analysis_metadata(console, diff_metadata, config_source)
    console.print(_changed_files_table(changed_files))
    if diff_stats is not None:
        console.print(_diff_stats_table(diff_stats))
    if risk.uncapped_score is not None and risk.uncapped_score > risk.score:
        console.print(f"Risk score: {risk.score}/100 (uncapped: {risk.uncapped_score})")
    else:
        console.print(f"Risk score: {risk.score}/100")
    console.print(f"Risk level: {risk.level}")
    _print_recommendation(console, risk, execution_result)
    console.print("Reasons:")
    for reason in risk.reasons:
        console.print(f"- {reason}")
    if risk.evidence:
        _print_evidence(console, risk.evidence)
    _print_patch_signals(console, cmake_signals or [], api_signals or [])
    if execution_result is not None:
        _print_execution_checks(console, execution_result)
    if explanation is not None:
        _print_explanation(console, explanation)


def _print_analysis_metadata(
    console: Console,
    diff_metadata: DiffMetadata | None,
    config_source: ConfigSource | None = None,
) -> None:
    console.print("Analysis Metadata:")
    if diff_metadata is not None:
        console.print(f"- Diff mode: {diff_metadata.diff_mode}", soft_wrap=True)
        console.print(f"- Base: {diff_metadata.base_ref} ({diff_metadata.base_sha})", soft_wrap=True)
        if diff_metadata.diff_mode == "merge-base":
            console.print(f"- Head: {diff_metadata.head_ref} ({diff_metadata.head_sha})", soft_wrap=True)
            console.print(f"- Merge base: {diff_metadata.merge_base_sha}", soft_wrap=True)
        elif diff_metadata.head_sha is not None:
            console.print(f"- Head: working tree (HEAD {diff_metadata.head_sha})", soft_wrap=True)
        else:
            console.print("- Head: working tree", soft_wrap=True)
    if config_source is not None:
        console.print(f"- Config source: {_format_config_source(config_source)}", soft_wrap=True)


def _format_config_source(config_source: ConfigSource) -> str:
    details = []
    if config_source.location:
        details.append(config_source.location)
    if config_source.commit_sha:
        details.append(config_source.commit_sha)
    if not details:
        return config_source.kind
    return f"{config_source.kind} ({', '.join(details)})"


def _print_evidence(console: Console, evidence: list[EvidenceItem]) -> None:
    console.print("Evidence:")
    for item in evidence:
        location = _format_evidence_location(item)
        suffix = f" [{location}]" if location else ""
        if item.kind == "observation":
            badge = f"observation, {item.confidence}"
        else:
            badge = f"+{item.points}, {item.confidence}"
        related = f" (refs: {', '.join(item.related_ids)})" if item.related_ids else ""
        console.print(
            f"- [{item.id}] ({badge}) {item.observation}{suffix}{related}",
            markup=False,
            soft_wrap=True,
        )


def _format_evidence_location(item: EvidenceItem) -> str:
    if not item.file and not item.old_file:
        return ""
    if item.old_file and item.file and item.old_file != item.file:
        path_text = f"{item.old_file} -> {item.file}"
    else:
        path_text = item.file or item.old_file or ""

    line_parts = []
    if item.old_lines:
        line_parts.append(f"old:{','.join(str(line) for line in item.old_lines)}")
    if item.new_lines:
        line_parts.append(f"new:{','.join(str(line) for line in item.new_lines)}")
    if line_parts:
        return f"{path_text} ({', '.join(line_parts)})"
    return path_text


def _print_recommendation(
    console: Console,
    risk: RiskResult,
    execution_result: ExecutionResult | None,
) -> None:
    recommendation = recommend_review(risk, execution_result)
    message = _RECOMMENDATION_MESSAGES[recommendation]
    console.print("Recommendation:")
    console.print(f"- {message}")


def _print_patch_signals(console: Console, cmake_signals: list[str], api_signals: list[str]) -> None:
    console.print("Patch Signals:")
    if not cmake_signals and not api_signals:
        console.print("No patch signals detected")
        return

    if cmake_signals:
        console.print("CMake:")
        for signal in cmake_signals:
            console.print(f"- {signal}")

    if api_signals:
        console.print("Header/API:")
        for signal in api_signals:
            console.print(f"- {signal}")


def _print_execution_checks(console: Console, execution_result: ExecutionResult) -> None:
    console.print("Execution Checks:")
    console.print(f"Executor: {execution_result.executor}")
    if execution_result.build is None and execution_result.test is None and not execution_result.test_skipped:
        console.print("No execution commands configured")
        return

    console.print(f"- Build: {_format_command_status(execution_result.build)}")
    console.print(f"- Test: {_format_test_status(execution_result)}")


def _print_explanation(console: Console, explanation: ExplanationResult) -> None:
    console.print("AI Evidence Summary (Advisory):")
    console.print(
        "Note: Advisory AI interpretation only; deterministic risk score, level, recommendation, and CI status are unaffected.",
        markup=False,
        soft_wrap=True,
    )
    if explanation.status != "ok" or explanation.summary is None:
        error_type = _safe_utf8(explanation.error_type or "error")
        console.print(f"- Status: unavailable ({error_type})", markup=False, soft_wrap=True)
        if explanation.provider and explanation.model:
            console.print(
                f"- Provider: {_safe_utf8(explanation.provider)} ({_safe_utf8(explanation.model)})",
                markup=False,
                soft_wrap=True,
            )
        console.print(
            f"- Notice: {_safe_utf8(explanation.error or 'Advisory AI summary unavailable.')}",
            markup=False,
            soft_wrap=True,
        )
        return

    summary = explanation.summary
    console.print(
        f"Provider: {_safe_utf8(summary.provider)} ({_safe_utf8(summary.model)})",
        markup=False,
        soft_wrap=True,
    )
    console.print("Executive Summary:")
    console.print(f"- {_safe_utf8(summary.executive_summary)}", markup=False, soft_wrap=True)

    console.print("Reviewer Focus Areas:")
    _print_cited_claims(console, summary.reviewer_focus_areas)

    console.print("Potential Regression Scenarios (Hypotheses):")
    _print_cited_claims(console, summary.potential_regression_hypotheses, prefix="[Hypothesis] ")

    console.print("Suggested Additional Tests:")
    _print_cited_claims(console, summary.suggested_tests)

    if summary.referenced_evidence_ids:
        refs = ", ".join(_safe_utf8(ref_id) for ref_id in summary.referenced_evidence_ids)
        console.print(
            f"Referenced Evidence IDs: {refs}",
            markup=False,
            soft_wrap=True,
        )
    else:
        console.print("Referenced Evidence IDs: None")


def _print_cited_claims(
    console: Console,
    claims: tuple[CitedClaim, ...],
    *,
    prefix: str = "",
) -> None:
    if not claims:
        console.print("- None")
        return

    for claim in claims:
        refs = (
            f" [{', '.join(_safe_utf8(ref_id) for ref_id in claim.evidence_ids)}]"
            if claim.evidence_ids
            else ""
        )
        console.print(f"- {prefix}{_safe_utf8(claim.text)}{refs}", markup=False, soft_wrap=True)


def _safe_utf8(text: str) -> str:
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _format_test_status(execution_result: ExecutionResult) -> str:
    if execution_result.test_skipped:
        reason = execution_result.test_skip_reason or "Skipped"
        return f"skipped ({reason})"

    return _format_command_status(execution_result.test)


def _format_command_status(result: CommandResult | None) -> str:
    if result is None:
        return "not configured"

    if result.timed_out:
        status = "timed out"
    elif result.exit_code == 0:
        status = "passed"
    else:
        status = "failed"

    details = []
    if result.exit_code is not None:
        details.append(f"exit code {result.exit_code}")
    details.append(f"{result.duration_seconds:.1f}s")

    return f"{status} ({', '.join(details)})"


def _changed_files_table(changed_files: list[str]) -> Table:
    table = Table(title="Changed Files", box=box.ASCII)
    table.add_column("#", justify="right")
    table.add_column("File")

    for index, path in enumerate(changed_files, start=1):
        table.add_row(str(index), path)

    return table


def _diff_stats_table(diff_stats: DiffStats) -> Table:
    table = Table(title="Diff Stats", box=box.ASCII)
    table.add_column("Metric")
    table.add_column("Value", justify="right")

    table.add_row("Files changed", str(diff_stats.files_changed))
    table.add_row("Lines added", str(diff_stats.lines_added))
    table.add_row("Lines deleted", str(diff_stats.lines_deleted))
    table.add_row("Total churn", str(diff_stats.total_churn))
    table.add_row("Binary files changed", str(diff_stats.binary_files_changed))

    return table
