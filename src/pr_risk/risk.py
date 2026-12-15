from dataclasses import dataclass, field

from pr_risk.api_change import ApiSignalDetail
from pr_risk.cmake_analysis import CMakeSignalDetail
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import FileChange


TEST_FILE_SUFFIXES = (
    "_test.c",
    "_test.cc",
    "_test.cpp",
    "_test.cxx",
    "_test.h",
    "_test.hpp",
    "_test.hh",
    "_test.hxx",
    "_test.py",
)
DIRECTORY_RISK_SCORE = 10
LARGE_DIFF_SCORE_100 = 10
LARGE_DIFF_SCORE_300 = 20
LARGE_DIFF_SCORE_700 = 30
MANY_FILES_SCORE_10 = 15
MANY_FILES_SCORE_25 = 25
CMAKE_PATCH_SIGNAL_SCORE = 15
SENSITIVE_CMAKE_PATCH_SIGNAL_SCORE = 20
API_PATCH_SIGNAL_SCORE = 15
MAX_RISK_SCORE = 100
SENSITIVE_CMAKE_SIGNALS = {
    "Library target changed",
    "Executable target changed",
    "Link dependencies changed",
    "Package dependency changed",
}
_API_SIGNAL_PREFIX = "API-like header change detected in "


@dataclass(frozen=True)
class RiskWeights:
    cmake: int = 25
    header_api: int = 25
    source_file: int = 5
    missing_tests: int = 25
    build_failure: int = 30
    test_failure: int = 25
    build_timeout: int = 20
    test_timeout: int = 20


@dataclass(frozen=True)
class RiskThresholds:
    medium: int = 40
    high: int = 70


@dataclass(frozen=True)
class RiskLimits:
    max_source_score: int = 25


@dataclass(frozen=True)
class RiskPolicy:
    weights: RiskWeights = RiskWeights()
    thresholds: RiskThresholds = RiskThresholds()
    limits: RiskLimits = RiskLimits()


@dataclass(frozen=True)
class EvidenceItem:
    id: str
    rule: str
    category: str
    file: str | None
    old_file: str | None
    old_lines: tuple[int, ...]
    new_lines: tuple[int, ...]
    observation: str
    points: int
    confidence: str
    kind: str = "scoring"
    related_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class RiskResult:
    score: int
    level: str
    reasons: list[str]
    evidence: list[EvidenceItem] = field(default_factory=list)
    uncapped_score: int | None = None

    def __post_init__(self) -> None:
        if self.uncapped_score is None:
            object.__setattr__(self, "uncapped_score", self.score)


class _EvidenceBuilder:
    def __init__(self) -> None:
        self._counters: dict[str, int] = {}
        self.items: list[EvidenceItem] = []

    def add(
        self,
        *,
        prefix: str,
        rule: str,
        category: str,
        observation: str,
        points: int,
        confidence: str,
        file: str | None = None,
        old_file: str | None = None,
        old_lines: tuple[int, ...] = (),
        new_lines: tuple[int, ...] = (),
        kind: str = "scoring",
        related_ids: tuple[str, ...] = (),
    ) -> EvidenceItem:
        next_index = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = next_index
        item = EvidenceItem(
            id=f"{prefix}-{next_index:03d}",
            rule=rule,
            category=category,
            file=file,
            old_file=old_file,
            old_lines=old_lines,
            new_lines=new_lines,
            observation=observation,
            points=points,
            confidence=confidence,
            kind=kind,
            related_ids=related_ids,
        )
        self.items.append(item)
        return item


def calculate_risk(
    changed_files: list[str],
    diff_stats: DiffStats | None = None,
    cmake_signals: list[str] | None = None,
    api_signals: list[str] | None = None,
    execution_result: object | None = None,
    *,
    policy: RiskPolicy = RiskPolicy(),
    cmake_signal_details: list[CMakeSignalDetail] | None = None,
    api_signal_details: list[ApiSignalDetail] | None = None,
    file_changes: list[FileChange] | None = None,
) -> RiskResult:
    reasons: list[str] = []
    evidence = _EvidenceBuilder()
    score = 0

    if not changed_files:
        execution_score, execution_reasons = _execution_score(
            execution_result, policy.weights, evidence
        )
        raw_score = score + execution_score
        reasons.append("No changed files")
        reasons.extend(execution_reasons)

        score = min(raw_score, MAX_RISK_SCORE)
        return RiskResult(
            score=score,
            level=_risk_level(score, policy.thresholds),
            reasons=reasons,
            evidence=evidence.items,
            uncapped_score=raw_score,
        )

    if all(_is_documentation_file(path) for path in changed_files):
        execution_score, execution_reasons = _execution_score(
            execution_result, policy.weights, evidence
        )
        raw_score = score + execution_score
        reasons.append("Only documentation files changed")
        reasons.extend(execution_reasons)

        score = min(raw_score, MAX_RISK_SCORE)
        return RiskResult(
            score=score,
            level=_risk_level(score, policy.thresholds),
            reasons=reasons,
            evidence=evidence.items,
            uncapped_score=raw_score,
        )

    cmake_files = [path for path in changed_files if _is_cmake_file(path)]
    if cmake_files:
        score += policy.weights.cmake
        reasons.append("Build system files changed")
        evidence.add(
            prefix="CMAKE",
            rule="cmake_files_changed",
            category="cmake",
            file=_single_file_or_none(cmake_files),
            observation=_format_files_observation("Build system files changed", cmake_files),
            points=policy.weights.cmake,
            confidence="deterministic",
        )

    header_files = [path for path in changed_files if _is_header_file(path)]
    if header_files:
        score += policy.weights.header_api
        reasons.append("Header/API files changed")
        evidence.add(
            prefix="API",
            rule="header_api_files_changed",
            category="api",
            file=_single_file_or_none(header_files),
            observation=_format_files_observation("Header/API files changed", header_files),
            points=policy.weights.header_api,
            confidence="deterministic",
        )

    source_entries = _source_file_entries(changed_files, file_changes)
    if source_entries:
        source_score = min(
            len(source_entries) * policy.weights.source_file,
            policy.limits.max_source_score,
        )
        score += source_score
        reasons.append("Source implementation files changed")
        source_file, source_old_file = source_entries[0] if len(source_entries) == 1 else (None, None)
        source_labels = [
            f"{old} -> {new}" if old and new and old != new else (new or old or "")
            for new, old in source_entries
        ]
        evidence.add(
            prefix="SRC",
            rule="source_files_changed",
            category="source",
            file=source_file,
            old_file=source_old_file,
            observation=_format_files_observation("Source implementation files changed", source_labels),
            points=source_score,
            confidence="deterministic",
        )

    for directories, rule, label in (
        ({"src", "lib"}, "production_directory_changed", "Production code changed"),
        ({"include"}, "public_api_directory_changed", "Public API directory changed"),
        ({"cmake"}, "build_config_directory_changed", "Build configuration directory changed"),
        ({"third_party", "vendor"}, "vendor_directory_changed", "Vendor/dependency files changed"),
    ):
        matched_dir_files = [path for path in changed_files if _is_under_directory(path, directories)]
        if matched_dir_files:
            score += DIRECTORY_RISK_SCORE
            reasons.append(label)
            evidence.add(
                prefix="DIR",
                rule=rule,
                category="directory",
                file=_single_file_or_none(matched_dir_files),
                observation=_format_files_observation(label, matched_dir_files),
                points=DIRECTORY_RISK_SCORE,
                confidence="deterministic",
            )

    if not _has_qualifying_test_change(changed_files, file_changes):
        score += policy.weights.missing_tests
        reasons.append("No test files changed")
        evidence.add(
            prefix="TEST",
            rule="missing_tests",
            category="tests",
            file=None,
            observation="No test files changed",
            points=policy.weights.missing_tests,
            confidence="heuristic",
        )

    effective_cmake_signals = (
        cmake_signals
        if cmake_signals is not None
        else ([detail.signal for detail in cmake_signal_details] if cmake_signal_details else [])
    )
    if effective_cmake_signals:
        score += CMAKE_PATCH_SIGNAL_SCORE
        reasons.append("CMake patch signals detected")
        has_sensitive_cmake = any(
            signal in SENSITIVE_CMAKE_SIGNALS for signal in effective_cmake_signals
        )
        if has_sensitive_cmake:
            score += SENSITIVE_CMAKE_PATCH_SIGNAL_SCORE
            reasons.append("Build/link/package configuration changed")
        _add_cmake_patch_evidence(
            evidence,
            effective_cmake_signals,
            cmake_signal_details,
            has_sensitive=has_sensitive_cmake,
        )

    effective_api_signals = (
        api_signals
        if api_signals is not None
        else ([detail.signal for detail in api_signal_details] if api_signal_details else [])
    )
    if effective_api_signals:
        score += API_PATCH_SIGNAL_SCORE
        reasons.append("API-like header changes detected")
        _add_api_patch_evidence(evidence, effective_api_signals, api_signal_details)

    if diff_stats is not None:
        churn_score = _total_churn_score(diff_stats.total_churn)
        if churn_score:
            score += churn_score
            churn_reason = f"Large diff: {diff_stats.total_churn} changed lines"
            reasons.append(churn_reason)
            evidence.add(
                prefix="DIFF",
                rule="large_diff",
                category="diff",
                file=None,
                observation=churn_reason,
                points=churn_score,
                confidence="deterministic",
            )

        files_score = _files_changed_score(diff_stats.files_changed)
        if files_score:
            score += files_score
            files_reason = f"Many files changed: {diff_stats.files_changed} files"
            reasons.append(files_reason)
            evidence.add(
                prefix="DIFF",
                rule="many_files_changed",
                category="diff",
                file=None,
                observation=files_reason,
                points=files_score,
                confidence="deterministic",
            )

    execution_score, execution_reasons = _execution_score(
        execution_result, policy.weights, evidence
    )
    raw_score = score + execution_score
    reasons.extend(execution_reasons)

    if not reasons:
        reasons.append("Only low-risk files changed")

    score = min(raw_score, MAX_RISK_SCORE)
    return RiskResult(
        score=score,
        level=_risk_level(score, policy.thresholds),
        reasons=reasons,
        evidence=evidence.items,
        uncapped_score=raw_score,
    )


def _single_file_or_none(paths: list[str]) -> str | None:
    return paths[0] if len(paths) == 1 else None


def _format_files_observation(label: str, paths: list[str]) -> str:
    if len(paths) == 1:
        return f"{label} ({paths[0]})"
    preview = ", ".join(paths[:3])
    suffix = ", ..." if len(paths) > 3 else ""
    return f"{label} ({len(paths)} files: {preview}{suffix})"


def _add_cmake_patch_evidence(
    evidence: _EvidenceBuilder,
    cmake_signals: list[str],
    details: list[CMakeSignalDetail] | None,
    *,
    has_sensitive: bool,
) -> None:
    all_obs_ids: list[str] = []
    sensitive_obs_ids: list[str] = []

    if details:
        for detail in details:
            obs = evidence.add(
                prefix="CMAKE",
                rule="cmake_patch_signal",
                category="cmake",
                file=detail.file_path,
                old_file=detail.old_file_path,
                old_lines=detail.old_lines,
                new_lines=detail.new_lines,
                observation=f"CMake patch signal: {detail.signal} ({detail.command})",
                points=0,
                confidence="heuristic",
                kind="observation",
            )
            all_obs_ids.append(obs.id)
            if detail.signal in SENSITIVE_CMAKE_SIGNALS:
                sensitive_obs_ids.append(obs.id)

    evidence.add(
        prefix="CMAKE",
        rule="cmake_patch_signals",
        category="cmake",
        file=None,
        observation=f"CMake patch signals detected: {', '.join(cmake_signals)}",
        points=CMAKE_PATCH_SIGNAL_SCORE,
        confidence="heuristic",
        kind="scoring",
        related_ids=tuple(all_obs_ids),
    )

    if has_sensitive:
        sensitive_signals = [signal for signal in cmake_signals if signal in SENSITIVE_CMAKE_SIGNALS]
        evidence.add(
            prefix="CMAKE",
            rule="sensitive_cmake_patch_signals",
            category="cmake",
            file=None,
            observation=f"Build/link/package configuration changed: {', '.join(sensitive_signals)}",
            points=SENSITIVE_CMAKE_PATCH_SIGNAL_SCORE,
            confidence="heuristic",
            kind="scoring",
            related_ids=tuple(sensitive_obs_ids),
        )


def _add_api_patch_evidence(
    evidence: _EvidenceBuilder,
    api_signals: list[str],
    details: list[ApiSignalDetail] | None,
) -> None:
    obs_ids: list[str] = []

    if details:
        for detail in details:
            kinds = f" ({', '.join(detail.declaration_kinds)})" if detail.declaration_kinds else ""
            obs = evidence.add(
                prefix="API",
                rule="api_patch_signal",
                category="api",
                file=detail.file_path,
                old_file=detail.old_file_path,
                old_lines=detail.old_lines,
                new_lines=detail.new_lines,
                observation=f"{detail.signal}{kinds}",
                points=0,
                confidence="heuristic",
                kind="observation",
            )
            obs_ids.append(obs.id)
    else:
        for signal in api_signals:
            file_path = signal[len(_API_SIGNAL_PREFIX) :] if signal.startswith(_API_SIGNAL_PREFIX) else None
            obs = evidence.add(
                prefix="API",
                rule="api_patch_signal",
                category="api",
                file=file_path,
                observation=signal,
                points=0,
                confidence="heuristic",
                kind="observation",
            )
            obs_ids.append(obs.id)

    matched_files = [
        detail.file_path
        for detail in (details or [])
    ] or [
        signal[len(_API_SIGNAL_PREFIX) :]
        for signal in api_signals
        if signal.startswith(_API_SIGNAL_PREFIX)
    ]
    observation = (
        _format_files_observation("API-like header changes detected", matched_files)
        if matched_files
        else "API-like header changes detected"
    )
    evidence.add(
        prefix="API",
        rule="api_patch_signals",
        category="api",
        file=None,
        observation=observation,
        points=API_PATCH_SIGNAL_SCORE,
        confidence="heuristic",
        kind="scoring",
        related_ids=tuple(obs_ids),
    )


def _is_cmake_file(path: str) -> bool:
    normalized = path.replace("\\", "/").lower()
    return (
        normalized.endswith("/cmakelists.txt")
        or normalized == "cmakelists.txt"
        or normalized.endswith(".cmake")
    )


def _is_header_file(path: str) -> bool:
    return _extension(path) in {".h", ".hh", ".hpp", ".hxx"}


def _is_source_file(path: str) -> bool:
    return _extension(path) in {".c", ".cc", ".cpp", ".cxx"}


def _is_test_file(path: str) -> bool:
    parts = path.replace("\\", "/").lower().split("/")
    filename = parts[-1]
    return (
        "tests" in parts
        or filename.startswith("test_")
        or filename.endswith(TEST_FILE_SUFFIXES)
    )


def _source_file_entries(
    changed_files: list[str],
    file_changes: list[FileChange] | None,
) -> list[tuple[str | None, str | None]]:
    if file_changes is None:
        return [(path, None) for path in changed_files if _is_source_file(path)]

    entries: list[tuple[str | None, str | None]] = []
    for change in file_changes:
        if change.status == "R":
            old_is_source = change.old_path is not None and _is_source_file(change.old_path)
            if _is_source_file(change.path) or old_is_source:
                new_path = change.path or None
                old_path = (
                    change.old_path
                    if change.old_path and change.old_path != new_path
                    else None
                )
                entries.append((new_path, old_path))
        elif _is_source_file(change.path):
            entries.append((change.path, None))
    return entries


def _has_qualifying_test_change(
    changed_files: list[str],
    file_changes: list[FileChange] | None,
) -> bool:
    if file_changes is None:
        return any(_is_test_file(path) for path in changed_files)

    return any(
        change.status != "D" and _is_test_file(change.path)
        for change in file_changes
    )


def _is_documentation_file(path: str) -> bool:
    if _is_cmake_file(path) or _is_header_file(path) or _is_source_file(path):
        return False
    normalized = path.replace("\\", "/").lower().lstrip("./")
    filename = normalized.rsplit("/", maxsplit=1)[-1]
    return (
        _is_under_directory(normalized, {"docs"})
        or filename == "readme"
        or filename.startswith("readme.")
        or _extension(normalized) in {".md", ".markdown"}
    )


def _is_under_directory(path: str, directories: set[str]) -> bool:
    parts = path.replace("\\", "/").lower().lstrip("./").split("/")
    return len(parts) > 1 and parts[0] in directories


def _extension(path: str) -> str:
    filename = path.replace("\\", "/").rsplit("/", maxsplit=1)[-1].lower()
    dot_index = filename.rfind(".")
    if dot_index == -1:
        return ""
    return filename[dot_index:]


def _total_churn_score(total_churn: int) -> int:
    if total_churn >= 700:
        return LARGE_DIFF_SCORE_700
    if total_churn >= 300:
        return LARGE_DIFF_SCORE_300
    if total_churn >= 100:
        return LARGE_DIFF_SCORE_100
    return 0


def _files_changed_score(files_changed: int) -> int:
    if files_changed >= 25:
        return MANY_FILES_SCORE_25
    if files_changed >= 10:
        return MANY_FILES_SCORE_10
    return 0


def _execution_score(
    execution_result: object | None,
    weights: RiskWeights,
    evidence: _EvidenceBuilder,
) -> tuple[int, list[str]]:
    if execution_result is None:
        return 0, []

    score = 0
    reasons: list[str] = []
    build_result = getattr(execution_result, "build", None)
    test_result = getattr(execution_result, "test", None)

    if build_result is not None:
        if _command_timed_out(build_result):
            score += weights.build_timeout
            reasons.append("Build command timed out")
            evidence.add(
                prefix="EXEC",
                rule="build_timed_out",
                category="execution",
                file=None,
                observation="Build command timed out",
                points=weights.build_timeout,
                confidence="execution",
            )
        elif _command_failed(build_result):
            score += weights.build_failure
            reasons.append("Build failed")
            evidence.add(
                prefix="EXEC",
                rule="build_failed",
                category="execution",
                file=None,
                observation="Build failed",
                points=weights.build_failure,
                confidence="execution",
            )

    if test_result is not None:
        if _command_timed_out(test_result):
            score += weights.test_timeout
            reasons.append("Test command timed out")
            evidence.add(
                prefix="EXEC",
                rule="test_timed_out",
                category="execution",
                file=None,
                observation="Test command timed out",
                points=weights.test_timeout,
                confidence="execution",
            )
        elif _command_failed(test_result):
            score += weights.test_failure
            reasons.append("Tests failed")
            evidence.add(
                prefix="EXEC",
                rule="tests_failed",
                category="execution",
                file=None,
                observation="Tests failed",
                points=weights.test_failure,
                confidence="execution",
            )

    return score, reasons


def _command_timed_out(command_result: object) -> bool:
    return getattr(command_result, "timed_out", False) is True


def _command_failed(command_result: object) -> bool:
    exit_code = getattr(command_result, "exit_code", None)
    return exit_code is not None and exit_code != 0


def _risk_level(score: int, thresholds: RiskThresholds) -> str:
    if score < thresholds.medium:
        return "LOW"
    if score < thresholds.high:
        return "MEDIUM"
    return "HIGH"
