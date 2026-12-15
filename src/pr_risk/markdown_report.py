from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING

from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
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


def render_markdown_report(
    risk_result: RiskResult,
    changed_files: list[str],
    diff_stats: DiffStats,
    cmake_signals: list[str],
    api_signals: list[str],
    execution_result: ExecutionResult | None,
    recommendation: str,
    *,
    diff_metadata: DiffMetadata | None = None,
    config_source: ConfigSource | None = None,
    explanation: ExplanationResult | None = None,
) -> str:
    score_text = (
        f"{risk_result.score}/100 (uncapped: {risk_result.uncapped_score})"
        if risk_result.uncapped_score is not None and risk_result.uncapped_score > risk_result.score
        else f"{risk_result.score}/100"
    )
    lines = [
        "## PR Risk Report",
        "",
        f"**Risk:** {_sanitize_markdown_inline(risk_result.level, escape_parens=False)} - {score_text}",
        f"**Recommendation:** {_format_recommendation(recommendation)}",
    ]

    if diff_metadata is not None or config_source is not None:
        lines.extend(["", "### Analysis Metadata"])
        lines.extend(_analysis_metadata_lines(diff_metadata, config_source))

    lines.extend(["", "### Reasons"])

    lines.extend(_bullet_list(risk_result.reasons, "_None._"))
    if risk_result.evidence:
        lines.extend(["", "### Evidence"])
        lines.extend(_evidence_lines(risk_result.evidence))
    lines.extend(["", "### Changed Files"])
    lines.extend(_bullet_list(changed_files, "_No changed files._"))
    lines.extend(["", "### Diff Stats"])
    lines.extend(_diff_stats_lines(diff_stats))
    lines.extend(["", "### Patch Signals"])
    lines.extend(_patch_signal_lines(cmake_signals, api_signals))

    if execution_result is not None:
        lines.extend(["", "### Execution Checks"])
        lines.extend(_execution_lines(execution_result))

    if explanation is not None:
        lines.extend(["", "### AI Evidence Summary (Advisory)"])
        lines.extend(_explanation_lines(explanation))

    lines.extend(
        [
            "",
            "### Limitations",
            "- Static heuristic analysis only.",
            "- Configured checks depend on repository-provided commands.",
            "- stdout/stderr are not included in this report.",
        ]
    )

    return "\n".join(lines) + "\n"


def _analysis_metadata_lines(
    diff_metadata: DiffMetadata | None,
    config_source: ConfigSource | None = None,
) -> list[str]:
    lines: list[str] = []
    if diff_metadata is not None:
        diff_mode = _format_code_span(diff_metadata.diff_mode, fallback="unknown")
        base_ref = _format_code_span(diff_metadata.base_ref, fallback="unknown")
        base_sha = _format_code_span(diff_metadata.base_sha, fallback="unknown")
        lines.extend(
            [
                f"- Diff mode: {diff_mode}",
                f"- Base: {base_ref} ({base_sha})",
            ]
        )
        if diff_metadata.diff_mode == "merge-base":
            head_ref = _format_code_span(diff_metadata.head_ref or "", fallback="unknown")
            head_sha = _format_code_span(diff_metadata.head_sha or "", fallback="unknown")
            merge_base_sha = _format_code_span(diff_metadata.merge_base_sha or "", fallback="unknown")
            lines.append(f"- Head: {head_ref} ({head_sha})")
            lines.append(f"- Merge base: {merge_base_sha}")
        elif diff_metadata.head_sha is not None:
            head_sha = _format_code_span(diff_metadata.head_sha, fallback="unknown")
            lines.append(f"- Head: working tree (`HEAD` {head_sha})")
        else:
            lines.append("- Head: working tree")
    if config_source is not None:
        lines.append(f"- Config source: {_format_config_source(config_source)}")
    return lines


def _format_config_source(config_source: ConfigSource) -> str:
    parts = [_format_code_span(config_source.kind, fallback="unknown")]
    details = []
    if config_source.location:
        location_span = _format_code_span(config_source.location)
        if location_span:
            details.append(location_span)
    if config_source.commit_sha:
        sha_span = _format_code_span(config_source.commit_sha)
        if sha_span:
            details.append(sha_span)
    if details:
        parts.append(f"({', '.join(details)})")
    return " ".join(parts)


def _evidence_lines(evidence: list[EvidenceItem]) -> list[str]:
    lines = [
        "| ID | Kind | Rule | Points | Confidence | Location | Observation |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for item in evidence:
        id_cell = _format_code_span(item.id, escape_pipes=True) or "—"
        kind_cell = _sanitize_markdown_inline(item.kind, escape_parens=False) or "—"
        rule_cell = _format_code_span(item.rule, escape_pipes=True) or "—"
        confidence_cell = _sanitize_markdown_inline(item.confidence, escape_parens=False) or "—"
        location = _format_evidence_location(item)
        location_cell = _format_code_span(location, escape_pipes=True) if location else ""
        location_cell = location_cell or "—"
        observation_cell = _sanitize_markdown_inline(item.observation, escape_parens=False) or "—"
        if item.related_ids:
            refs = ", ".join(_format_code_span(ref_id, escape_pipes=True) or "—" for ref_id in item.related_ids)
            observation_cell = f"{observation_cell} (refs: {refs})"
        points_cell = "—" if item.kind == "observation" else f"+{item.points}"
        lines.append(
            f"| {id_cell} | {kind_cell} | {rule_cell} | {points_cell} | {confidence_cell} | {location_cell} | {observation_cell} |"
        )
    return lines


def _format_evidence_location(item: EvidenceItem) -> str:
    file_path = _clean_single_line_text(item.file) if item.file else ""
    old_file_path = _clean_single_line_text(item.old_file) if item.old_file else ""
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


def _escape_table_cell(text: str) -> str:
    return _sanitize_markdown_inline(text, escape_parens=False)


def _format_recommendation(recommendation: str) -> str:
    if recommendation in _RECOMMENDATION_MESSAGES:
        return _RECOMMENDATION_MESSAGES[recommendation]
    return _sanitize_markdown_inline(recommendation, escape_parens=False)


def _bullet_list(items: list[str], empty_text: str) -> list[str]:
    if not items:
        return [empty_text]

    return [f"- {_sanitize_markdown_inline(item, escape_parens=False) or '(empty)'}" for item in items]


def _diff_stats_lines(diff_stats: DiffStats) -> list[str]:
    return [
        f"- Files changed: {diff_stats.files_changed}",
        f"- Lines added: {diff_stats.lines_added}",
        f"- Lines deleted: {diff_stats.lines_deleted}",
        f"- Total churn: {diff_stats.total_churn}",
        f"- Binary files changed: {diff_stats.binary_files_changed}",
    ]


def _patch_signal_lines(cmake_signals: list[str], api_signals: list[str]) -> list[str]:
    if not cmake_signals and not api_signals:
        return ["_None detected._"]

    lines = []
    for signal in cmake_signals:
        lines.append(f"- CMake: {_sanitize_markdown_inline(signal, escape_parens=False) or '(empty)'}")
    for signal in api_signals:
        lines.append(f"- API: {_sanitize_markdown_inline(signal, escape_parens=False) or '(empty)'}")
    return lines


def _execution_lines(execution_result: ExecutionResult) -> list[str]:
    executor = _sanitize_markdown_inline(execution_result.executor, escape_parens=False) or "unknown"
    lines = [f"Executor: {executor}"]
    if execution_result.build is None and execution_result.test is None and not execution_result.test_skipped:
        lines.append("_No execution commands configured._")
        return lines

    lines.append(f"- Build: {_format_command_status(execution_result.build)}")
    lines.append(f"- Test: {_format_test_status(execution_result)}")
    return lines


def _explanation_lines(explanation: ExplanationResult) -> list[str]:
    lines = [
        "> Advisory AI interpretation grounded in deterministic evidence above. "
        "It does not alter the risk score, risk level, recommendation, or CI exit status.",
        "",
    ]
    if explanation.status != "ok" or explanation.summary is None:
        error_type = _format_code_span(explanation.error_type or "error", fallback="error")
        lines.append(f"- **Status:** unavailable ({error_type})")
        if explanation.provider and explanation.model:
            provider = _format_code_span(explanation.provider)
            model = _format_code_span(explanation.model)
            if provider and model:
                lines.append(f"- **Provider:** {provider} ({model})")
        notice = _sanitize_markdown_inline(explanation.error or "Advisory AI summary unavailable.")
        if not notice:
            notice = "Advisory AI summary unavailable."
        lines.append(f"- **Notice:** {notice}")
        return lines

    summary = explanation.summary
    provider = _format_code_span(summary.provider, fallback="unknown")
    model = _format_code_span(summary.model, fallback="unknown")
    executive_summary = _sanitize_markdown_inline(summary.executive_summary) or "(empty)"
    lines.extend(
        [
            f"- **Provider:** {provider} ({model})",
            "",
            "#### Executive Summary",
            f"- {executive_summary}",
            "",
            "#### Reviewer Focus Areas",
            *_cited_claim_lines(summary.reviewer_focus_areas),
            "",
            "#### Potential Regression Scenarios (Hypotheses)",
            *_cited_claim_lines(summary.potential_regression_hypotheses, prefix="**Hypothesis:** "),
            "",
            "#### Suggested Additional Tests",
            *_cited_claim_lines(summary.suggested_tests),
            "",
            "#### Referenced Evidence IDs",
        ]
    )
    if summary.referenced_evidence_ids:
        refs = ", ".join(
            span
            for ref_id in summary.referenced_evidence_ids
            if (span := _format_code_span(ref_id))
        )
        lines.append(f"- {refs}" if refs else "_None._")
    else:
        lines.append("_None._")
    return lines


def _cited_claim_lines(
    claims: tuple[CitedClaim, ...],
    *,
    prefix: str = "",
) -> list[str]:
    if not claims:
        return ["_None._"]

    lines: list[str] = []
    for claim in claims:
        text = _sanitize_markdown_inline(claim.text) or "(empty)"
        if claim.evidence_ids:
            refs = ", ".join(
                span for ref_id in claim.evidence_ids if (span := _format_code_span(ref_id))
            )
            if refs:
                lines.append(f"- {prefix}{text} (Evidence: {refs})")
                continue
        lines.append(f"- {prefix}{text}")
    return lines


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

_MARKDOWN_ESCAPE_RE = re.compile(r"([`*_\[\]()!~|#@])")
_MARKDOWN_ESCAPE_NO_PARENS_RE = re.compile(r"([`*_\[\]!~|#@])")
_LEADING_LIST_MARKER_RE = re.compile(r"^([-+])")
_LEADING_ORDERED_LIST_RE = re.compile(r"^(\d+)([.)])(?=\s|$)")
_AUTOLINK_SCHEME_RE = re.compile(r"://")
_AUTOLINK_WWW_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(www)\.")
_AUTOLINK_PROTOCOL_PREFIX_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(mailto|xmpp):")
_BACKTICK_RUN_RE = re.compile(r"`+")
_TABLE_PIPE_RE = re.compile(r"(\\*)\|")


def _clean_single_line_text(text: str) -> str:
    sanitized = text.encode("utf-8", errors="replace").decode("utf-8")
    sanitized = _BIDI_CONTROLS_RE.sub("", sanitized)
    while True:
        updated = _ANSI_ESCAPE_RE.sub("", sanitized)
        if updated == sanitized:
            break
        sanitized = updated
    sanitized = _LINE_BREAK_WHITESPACE_RE.sub(" ", sanitized)
    sanitized = _OTHER_CONTROL_CHARS_RE.sub("", sanitized)
    return sanitized.strip()


def _sanitize_markdown_inline(text: str, *, escape_parens: bool = True) -> str:
    sanitized = _clean_single_line_text(text)
    sanitized = sanitized.replace("\\", "\\\\")
    sanitized = html.escape(sanitized, quote=False)
    escape_re = _MARKDOWN_ESCAPE_RE if escape_parens else _MARKDOWN_ESCAPE_NO_PARENS_RE
    sanitized = escape_re.sub(r"\\\1", sanitized)
    sanitized = _LEADING_LIST_MARKER_RE.sub(r"\\\1", sanitized)
    sanitized = _LEADING_ORDERED_LIST_RE.sub(r"\1\\\2", sanitized)
    sanitized = _AUTOLINK_SCHEME_RE.sub(r"\\://", sanitized)
    sanitized = _AUTOLINK_WWW_RE.sub(r"\1\\.", sanitized)
    sanitized = _AUTOLINK_PROTOCOL_PREFIX_RE.sub(r"\1\\:", sanitized)
    return sanitized


def _format_code_span(text: str, *, escape_pipes: bool = False, fallback: str = "") -> str:
    sanitized = _clean_single_line_text(text)
    if not sanitized:
        return f"`{fallback}`" if fallback else ""
    if escape_pipes:
        sanitized = _TABLE_PIPE_RE.sub(r"\1\1\\|", sanitized)
    max_backticks = max((len(match.group(0)) for match in _BACKTICK_RUN_RE.finditer(sanitized)), default=0)
    fence = "`" * (max_backticks + 1)
    if sanitized.startswith("`") or sanitized.endswith("`") or (
        sanitized.startswith(" ") and sanitized.endswith(" ")
    ):
        return f"{fence} {sanitized} {fence}"
    return f"{fence}{sanitized}{fence}"


def _sanitize_code_token(text: str) -> str:
    sanitized = _clean_single_line_text(text)
    return sanitized.replace("`", "'")


def _format_test_status(execution_result: ExecutionResult) -> str:
    if execution_result.test_skipped:
        reason = _sanitize_markdown_inline(execution_result.test_skip_reason or "Skipped", escape_parens=False)
        if not reason:
            reason = "Skipped"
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
