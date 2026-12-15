from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from pr_risk.risk import RiskLimits, RiskThresholds, RiskWeights


PRESET_FILES = ("CMakePresets.json", "CMakeUserPresets.json")
_SAFE_PRESET_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")
_MAX_LISTED_PRESETS = 5


class InitError(Exception):
    """Raised when starter configuration generation cannot complete."""


@dataclass(frozen=True)
class CMakePresetDetection:
    configure_presets: tuple[str, ...] = ()
    build_presets: tuple[str, ...] = ()
    test_presets: tuple[str, ...] = ()
    source_files: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    has_cmakelists: bool = False


@dataclass(frozen=True)
class InitResult:
    config_path: Path
    overwritten: bool
    detection: CMakePresetDetection


def detect_cmake_presets(repo_path: Path) -> CMakePresetDetection:
    """Inspect CMake preset files without executing any commands."""
    configure_presets: list[str] = []
    build_presets: list[str] = []
    test_presets: list[str] = []
    source_files: list[str] = []
    warnings: list[str] = []

    has_cmakelists = (repo_path / "CMakeLists.txt").is_file()

    for filename in PRESET_FILES:
        preset_path = repo_path / filename
        if preset_path.is_symlink() and not preset_path.exists():
            warnings.append(f"Skipped {filename}: broken symlink")
            continue
        if not preset_path.exists():
            continue
        if preset_path.is_dir():
            warnings.append(f"Skipped {filename}: expected a file, found a directory")
            continue
        if not preset_path.is_file():
            warnings.append(f"Skipped {filename}: expected a regular file")
            continue

        try:
            raw_text = preset_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"Skipped {filename}: could not read file ({exc})")
            continue

        try:
            data = json.loads(raw_text)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            warnings.append(f"Skipped {filename}: invalid JSON ({exc})")
            continue

        if not isinstance(data, dict):
            warnings.append(f"Skipped {filename}: top-level JSON value must be an object")
            continue

        source_files.append(filename)
        _extract_preset_names(data, "configurePresets", filename, configure_presets, warnings)
        _extract_preset_names(data, "buildPresets", filename, build_presets, warnings)
        _extract_preset_names(data, "testPresets", filename, test_presets, warnings)

    return CMakePresetDetection(
        configure_presets=tuple(configure_presets),
        build_presets=tuple(build_presets),
        test_presets=tuple(test_presets),
        source_files=tuple(source_files),
        warnings=tuple(warnings),
        has_cmakelists=has_cmakelists,
    )


def render_starter_config(detection: CMakePresetDetection) -> str:
    """Render a valid, commented starter .pr-risk.toml tailored to detected presets."""
    weights = RiskWeights()
    thresholds = RiskThresholds()
    limits = RiskLimits()

    if detection.build_presets:
        build_cmd = f"cmake --build --preset {_format_preset_arg(detection.build_presets[0])}"
    else:
        build_cmd = "cmake --build build"

    if detection.test_presets:
        test_cmd = f"ctest --preset {_format_preset_arg(detection.test_presets[0])} --output-on-failure"
    else:
        test_cmd = "ctest --test-dir build --output-on-failure"

    command_comments: list[str] = [
        "# Optional build and test commands (executed only when `--run-checks` is passed).",
        "# Review and uncomment before enabling `--run-checks` on trusted repositories.",
    ]

    if detection.source_files:
        sources = ", ".join(detection.source_files)
        if detection.build_presets:
            command_comments.append(
                f"# Detected CMake build presets ({sources}): {_summarize_names(detection.build_presets)}"
            )
        if detection.test_presets:
            command_comments.append(
                f"# Detected CMake test presets ({sources}): {_summarize_names(detection.test_presets)}"
            )
        if detection.configure_presets and not (detection.build_presets or detection.test_presets):
            command_comments.append(
                f"# Detected CMake configure presets ({sources}): {_summarize_names(detection.configure_presets)}"
            )
            configure_arg = _format_preset_arg(detection.configure_presets[0])
            command_comments.append(
                f"# Tip: configure your build tree with `cmake --preset {configure_arg}` first."
            )
    elif detection.has_cmakelists:
        command_comments.append(
            "# Detected CMakeLists.txt (no CMakePresets.json found); adjust the build directory as needed."
        )

    lines = [
        "# pr-risk configuration",
        "# Generated by `pr-risk init`. Validate anytime with `pr-risk config validate`.",
        "",
        "[commands]",
        *command_comments,
        f"# build = {json.dumps(build_cmd, ensure_ascii=False)}",
        f"# test = {json.dumps(test_cmd, ensure_ascii=False)}",
        "",
        "[execution]",
        "timeout_seconds = 300",
        'executor = "local"  # "local" or "docker"',
        "",
        "# [docker]",
        "# Required when execution.executor = \"docker\" (or when passing `--executor docker`):",
        '# image = "your-cpp-cmake-image:latest"',
        '# workdir = "/workspace"',
        "",
        "[ci]",
        'fail_on = "never"  # "never", "medium", or "high"',
        "",
        "[policy.weights]",
        f"# cmake = {weights.cmake}",
        f"# header_api = {weights.header_api}",
        f"# source_file = {weights.source_file}",
        f"# missing_tests = {weights.missing_tests}",
        f"# build_failure = {weights.build_failure}",
        f"# test_failure = {weights.test_failure}",
        f"# build_timeout = {weights.build_timeout}",
        f"# test_timeout = {weights.test_timeout}",
        "",
        "[policy.thresholds]",
        f"# medium = {thresholds.medium}",
        f"# high = {thresholds.high}",
        "",
        "[policy.limits]",
        f"# max_source_score = {limits.max_source_score}",
        "",
    ]
    return "\n".join(lines)


def init_config_file(repo_path: Path, *, force: bool = False) -> InitResult:
    """Create a starter .pr-risk.toml in repo_path without executing any commands."""
    if not repo_path.exists():
        raise InitError(f"Repository path does not exist: {repo_path}")
    if not repo_path.is_dir():
        raise InitError(f"Repository path is not a directory: {repo_path}")

    config_path = repo_path / ".pr-risk.toml"
    is_symlink = config_path.is_symlink()
    existed = config_path.exists() or is_symlink
    if existed:
        if config_path.is_dir():
            raise InitError(f"Cannot write {config_path}: path is a directory")
        if not force:
            raise InitError(f"{config_path} already exists (pass --force to overwrite)")

    detection = detect_cmake_presets(repo_path)
    content = render_starter_config(detection)

    try:
        if is_symlink:
            config_path.unlink()
        config_path.write_text(content, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise InitError(f"Could not write {config_path}: {exc.strerror or exc}") from exc

    return InitResult(
        config_path=config_path,
        overwritten=existed,
        detection=detection,
    )


def _extract_preset_names(
    data: dict[str, object],
    section: str,
    filename: str,
    target: list[str],
    warnings: list[str],
) -> None:
    entries = data.get(section)
    if entries is None:
        return
    if not isinstance(entries, list):
        warnings.append(f"Ignored {filename} '{section}': expected a JSON array")
        return

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("hidden") is True:
            continue
        raw_name = entry.get("name")
        if not isinstance(raw_name, str):
            continue
        if _has_unsafe_chars(raw_name):
            warnings.append(f"Skipped unsafe preset name in {filename} '{section}'")
            continue
        name = raw_name.strip()
        if not name:
            continue
        if name not in target:
            target.append(name)


def _has_unsafe_chars(value: str) -> bool:
    return any(
        ord(ch) < 32
        or 0x7F <= ord(ch) <= 0x9F
        or ch in ("\u2028", "\u2029")
        or 0xD800 <= ord(ch) <= 0xDFFF
        for ch in value
    )


def _format_preset_arg(preset_name: str) -> str:
    if _SAFE_PRESET_TOKEN_RE.fullmatch(preset_name):
        return preset_name
    escaped = preset_name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _summarize_names(names: tuple[str, ...]) -> str:
    shown = list(names[:_MAX_LISTED_PRESETS])
    remaining = len(names) - len(shown)
    if remaining > 0:
        return f"{', '.join(shown)} (+{remaining} more)"
    return ", ".join(shown)
