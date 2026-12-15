from __future__ import annotations

import re
from typing import TYPE_CHECKING

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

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
    console = Console(highlight=False)
    encoding = console.encoding

    console.print("PR Risk Report", style="bold")
    if diff_metadata is not None or config_source is not None:
        _print_analysis_metadata(console, diff_metadata, config_source)
    console.print(_changed_files_table(changed_files, encoding=encoding))
    if diff_stats is not None:
        console.print(_diff_stats_table(diff_stats))
    if risk.uncapped_score is not None and risk.uncapped_score > risk.score:
        console.print(f"Risk score: {risk.score}/100 (uncapped: {risk.uncapped_score})")
    else:
        console.print(f"Risk score: {risk.score}/100")
    console.print(
        f"Risk level: {_sanitize_terminal_text(risk.level, encoding=encoding)}",
        markup=False,
        soft_wrap=True,
    )
    _print_recommendation(console, risk, execution_result)
    console.print("Reasons:")
    for reason in risk.reasons:
        console.print(
            f"- {_sanitize_terminal_text(reason, encoding=encoding)}",
            markup=False,
            soft_wrap=True,
        )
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
    encoding = console.encoding
    console.print("Analysis Metadata:")
    if diff_metadata is not None:
        diff_mode = _sanitize_terminal_text(diff_metadata.diff_mode, encoding=encoding)
        base_ref = _sanitize_terminal_text(diff_metadata.base_ref, encoding=encoding)
        base_sha = _sanitize_terminal_text(diff_metadata.base_sha, encoding=encoding)
        console.print(f"- Diff mode: {diff_mode}", markup=False, soft_wrap=True)
        console.print(f"- Base: {base_ref} ({base_sha})", markup=False, soft_wrap=True)
        if diff_metadata.diff_mode == "merge-base":
            head_ref = _sanitize_terminal_text(diff_metadata.head_ref or "", encoding=encoding)
            head_sha = _sanitize_terminal_text(diff_metadata.head_sha or "", encoding=encoding)
            merge_base_sha = _sanitize_terminal_text(diff_metadata.merge_base_sha or "", encoding=encoding)
            console.print(f"- Head: {head_ref} ({head_sha})", markup=False, soft_wrap=True)
            console.print(f"- Merge base: {merge_base_sha}", markup=False, soft_wrap=True)
        elif diff_metadata.head_sha is not None:
            head_sha = _sanitize_terminal_text(diff_metadata.head_sha, encoding=encoding)
            console.print(f"- Head: working tree (HEAD {head_sha})", markup=False, soft_wrap=True)
        else:
            console.print("- Head: working tree", markup=False, soft_wrap=True)
    if config_source is not None:
        console.print(
            f"- Config source: {_format_config_source(config_source, encoding=encoding)}",
            markup=False,
            soft_wrap=True,
        )


def _format_config_source(config_source: ConfigSource, *, encoding: str | None = None) -> str:
    kind = _sanitize_terminal_text(config_source.kind, encoding=encoding)
    details = []
    if config_source.location:
        location = _sanitize_terminal_text(config_source.location, encoding=encoding)
        if location:
            details.append(location)
    if config_source.commit_sha:
        commit_sha = _sanitize_terminal_text(config_source.commit_sha, encoding=encoding)
        if commit_sha:
            details.append(commit_sha)
    if not details:
        return kind
    return f"{kind} ({', '.join(details)})"


def _print_evidence(console: Console, evidence: list[EvidenceItem]) -> None:
    encoding = console.encoding
    console.print("Evidence:")
    for item in evidence:
        item_id = _sanitize_terminal_text(item.id, encoding=encoding)
        confidence = _sanitize_terminal_text(item.confidence, encoding=encoding)
        observation = _sanitize_terminal_text(item.observation, encoding=encoding)
        location = _format_evidence_location(item, encoding=encoding)
        suffix = f" [{location}]" if location else ""
        if item.kind == "observation":
            badge = f"observation, {confidence}"
        else:
            badge = f"+{item.points}, {confidence}"
        related_ids = [_sanitize_terminal_text(ref_id, encoding=encoding) for ref_id in item.related_ids]
        related_ids = [ref_id for ref_id in related_ids if ref_id]
        related = f" (refs: {', '.join(related_ids)})" if related_ids else ""
        console.print(
            f"- [{item_id}] ({badge}) {observation}{suffix}{related}",
            markup=False,
            soft_wrap=True,
        )


def _format_evidence_location(item: EvidenceItem, *, encoding: str | None = None) -> str:
    file_path = _sanitize_terminal_text(item.file, encoding=encoding) if item.file else ""
    old_file_path = _sanitize_terminal_text(item.old_file, encoding=encoding) if item.old_file else ""
    if not file_path and not old_file_path:
        return ""
    if old_file_path and file_path and old_file_path != file_path:
        path_text = f"{old_file_path} -> {file_path}"
    else:
        path_text = file_path or old_file_path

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
    message = _RECOMMENDATION_MESSAGES.get(
        recommendation, _sanitize_terminal_text(recommendation, encoding=console.encoding)
    )
    console.print("Recommendation:")
    console.print(f"- {message}", markup=False, soft_wrap=True)


def _print_patch_signals(console: Console, cmake_signals: list[str], api_signals: list[str]) -> None:
    encoding = console.encoding
    console.print("Patch Signals:")
    if not cmake_signals and not api_signals:
        console.print("No patch signals detected")
        return

    if cmake_signals:
        console.print("CMake:")
        for signal in cmake_signals:
            console.print(
                f"- {_sanitize_terminal_text(signal, encoding=encoding)}",
                markup=False,
                soft_wrap=True,
            )

    if api_signals:
        console.print("Header/API:")
        for signal in api_signals:
            console.print(
                f"- {_sanitize_terminal_text(signal, encoding=encoding)}",
                markup=False,
                soft_wrap=True,
            )


def _print_execution_checks(console: Console, execution_result: ExecutionResult) -> None:
    encoding = console.encoding
    console.print("Execution Checks:")
    console.print(
        f"Executor: {_sanitize_terminal_text(execution_result.executor, encoding=encoding)}",
        markup=False,
        soft_wrap=True,
    )
    if execution_result.build is None and execution_result.test is None and not execution_result.test_skipped:
        console.print("No execution commands configured")
        return

    console.print(f"- Build: {_format_command_status(execution_result.build)}", markup=False, soft_wrap=True)
    console.print(
        f"- Test: {_format_test_status(execution_result, encoding=encoding)}",
        markup=False,
        soft_wrap=True,
    )


def _print_explanation(console: Console, explanation: ExplanationResult) -> None:
    encoding = console.encoding
    console.print("AI Evidence Summary (Advisory):")
    console.print(
        "Note: Advisory AI interpretation only; deterministic risk score, level, recommendation, and CI status are unaffected.",
        markup=False,
        soft_wrap=True,
    )
    if explanation.status != "ok" or explanation.summary is None:
        error_type = _sanitize_terminal_text(explanation.error_type or "error", encoding=encoding) or "error"
        console.print(f"- Status: unavailable ({error_type})", markup=False, soft_wrap=True)
        if explanation.provider and explanation.model:
            provider = _sanitize_terminal_text(explanation.provider, encoding=encoding)
            model = _sanitize_terminal_text(explanation.model, encoding=encoding)
            if provider and model:
                console.print(
                    f"- Provider: {provider} ({model})",
                    markup=False,
                    soft_wrap=True,
                )
        notice = _sanitize_terminal_text(
            explanation.error or "Advisory AI summary unavailable.", encoding=encoding
        )
        if not notice:
            notice = "Advisory AI summary unavailable."
        console.print(
            f"- Notice: {notice}",
            markup=False,
            soft_wrap=True,
        )
        return

    summary = explanation.summary
    provider = _sanitize_terminal_text(summary.provider, encoding=encoding) or "unknown"
    model = _sanitize_terminal_text(summary.model, encoding=encoding) or "unknown"
    console.print(
        f"Provider: {provider} ({model})",
        markup=False,
        soft_wrap=True,
    )
    console.print("Executive Summary:")
    console.print(
        f"- {_sanitize_terminal_text(summary.executive_summary, encoding=encoding)}",
        markup=False,
        soft_wrap=True,
    )

    console.print("Reviewer Focus Areas:")
    _print_cited_claims(console, summary.reviewer_focus_areas)

    console.print("Potential Regression Scenarios (Hypotheses):")
    _print_cited_claims(console, summary.potential_regression_hypotheses, prefix="[Hypothesis] ")

    console.print("Suggested Additional Tests:")
    _print_cited_claims(console, summary.suggested_tests)

    if summary.referenced_evidence_ids:
        sanitized_refs = [
            ref
            for ref_id in summary.referenced_evidence_ids
            if (ref := _sanitize_terminal_text(ref_id, encoding=encoding))
        ]
        if sanitized_refs:
            console.print(
                f"Referenced Evidence IDs: {', '.join(sanitized_refs)}",
                markup=False,
                soft_wrap=True,
            )
        else:
            console.print("Referenced Evidence IDs: None")
    else:
        console.print("Referenced Evidence IDs: None")


def _print_cited_claims(
    console: Console,
    claims: tuple[CitedClaim, ...],
    *,
    prefix: str = "",
) -> None:
    encoding = console.encoding
    if not claims:
        console.print("- None")
        return

    for claim in claims:
        sanitized_ids = [
            ref
            for ref_id in claim.evidence_ids
            if (ref := _sanitize_terminal_text(ref_id, encoding=encoding))
        ]
        refs = f" [{', '.join(sanitized_ids)}]" if sanitized_ids else ""
        console.print(
            f"- {prefix}{_sanitize_terminal_text(claim.text, encoding=encoding)}{refs}",
            markup=False,
            soft_wrap=True,
        )


_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b\[|\x9b)[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]"
    r"|(?:\x1b\[|\x9b)[\x30-\x3f]*[\x20-\x2f]*$"
    r"|\x1b[\x20-\x2f]*[\x30-\x7e]"
)
_BIDI_CONTROLS_RE = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+")
_LINE_BREAK_WHITESPACE_RE = re.compile(r"[\t\n\v\f\r\x85\u2028\u2029]+")
_OTHER_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\x80-\x84\x86-\x9f]+")


def _safe_utf8(text: str) -> str:
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _sanitize_terminal_text(text: str, *, encoding: str | None = None) -> str:
    sanitized = _safe_utf8(text)
    sanitized = _BIDI_CONTROLS_RE.sub("", sanitized)
    while True:
        updated = _ANSI_ESCAPE_RE.sub("", sanitized)
        if updated == sanitized:
            break
        sanitized = updated
    sanitized = _LINE_BREAK_WHITESPACE_RE.sub(" ", sanitized)
    sanitized = _OTHER_CONTROL_CHARS_RE.sub("", sanitized)
    sanitized = sanitized.strip()
    if encoding:
        try:
            sanitized.encode(encoding)
        except UnicodeEncodeError:
            sanitized = sanitized.encode(encoding, errors="replace").decode(encoding, errors="replace")
        except LookupError:
            pass
    return sanitized


def _format_test_status(execution_result: ExecutionResult, *, encoding: str | None = None) -> str:
    if execution_result.test_skipped:
        reason = (
            _sanitize_terminal_text(execution_result.test_skip_reason or "Skipped", encoding=encoding)
            or "Skipped"
        )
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


def _changed_files_table(changed_files: list[str], *, encoding: str | None = None) -> Table:
    table = Table(title="Changed Files", box=box.ASCII)
    table.add_column("#", justify="right")
    table.add_column("File")

    for index, path in enumerate(changed_files, start=1):
        table.add_row(str(index), Text(_sanitize_terminal_text(path, encoding=encoding)))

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
