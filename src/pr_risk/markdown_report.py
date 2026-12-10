from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.risk import EvidenceItem, RiskResult
from pr_risk.runner import CommandResult, ExecutionResult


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
) -> str:
    score_text = (
        f"{risk_result.score}/100 (uncapped: {risk_result.uncapped_score})"
        if risk_result.uncapped_score is not None and risk_result.uncapped_score > risk_result.score
        else f"{risk_result.score}/100"
    )
    lines = [
        "## PR Risk Report",
        "",
        f"**Risk:** {risk_result.level} - {score_text}",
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
        lines.extend(
            [
                f"- Diff mode: `{diff_metadata.diff_mode}`",
                f"- Base: `{diff_metadata.base_ref}` (`{diff_metadata.base_sha}`)",
            ]
        )
        if diff_metadata.diff_mode == "merge-base":
            lines.append(f"- Head: `{diff_metadata.head_ref}` (`{diff_metadata.head_sha}`)")
            lines.append(f"- Merge base: `{diff_metadata.merge_base_sha}`")
        elif diff_metadata.head_sha is not None:
            lines.append(f"- Head: working tree (`HEAD` `{diff_metadata.head_sha}`)")
        else:
            lines.append("- Head: working tree")
    if config_source is not None:
        lines.append(f"- Config source: {_format_config_source(config_source)}")
    return lines


def _format_config_source(config_source: ConfigSource) -> str:
    parts = [f"`{config_source.kind}`"]
    details = []
    if config_source.location:
        details.append(f"`{config_source.location}`")
    if config_source.commit_sha:
        details.append(f"`{config_source.commit_sha}`")
    if details:
        parts.append(f"({', '.join(details)})")
    return " ".join(parts)


def _evidence_lines(evidence: list[EvidenceItem]) -> list[str]:
    lines = [
        "| ID | Kind | Rule | Points | Confidence | Location | Observation |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for item in evidence:
        location = _format_evidence_location(item)
        location_cell = f"`{_escape_table_cell(location)}`" if location else "—"
        observation_cell = _escape_table_cell(item.observation)
        if item.related_ids:
            refs = ", ".join(f"`{ref_id}`" for ref_id in item.related_ids)
            observation_cell = f"{observation_cell} (refs: {refs})"
        points_cell = "—" if item.kind == "observation" else f"+{item.points}"
        lines.append(
            f"| `{item.id}` | {item.kind} | `{item.rule}` | {points_cell} | {item.confidence} | {location_cell} | {observation_cell} |"
        )
    return lines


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


def _escape_table_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _format_recommendation(recommendation: str) -> str:
    return _RECOMMENDATION_MESSAGES.get(recommendation, recommendation)


def _bullet_list(items: list[str], empty_text: str) -> list[str]:
    if not items:
        return [empty_text]

    return [f"- {item}" for item in items]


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
        lines.append(f"- CMake: {signal}")
    for signal in api_signals:
        lines.append(f"- API: {signal}")
    return lines


def _execution_lines(execution_result: ExecutionResult) -> list[str]:
    lines = [f"Executor: {execution_result.executor}"]
    if execution_result.build is None and execution_result.test is None and not execution_result.test_skipped:
        lines.append("_No execution commands configured._")
        return lines

    lines.append(f"- Build: {_format_command_status(execution_result.build)}")
    lines.append(f"- Test: {_format_test_status(execution_result)}")
    return lines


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
