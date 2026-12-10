from dataclasses import dataclass

from pr_risk.patch import iter_changed_lines


_CMAKE_SIGNALS = (
    ("add_library", "Library target changed"),
    ("add_executable", "Executable target changed"),
    ("target_link_libraries", "Link dependencies changed"),
    ("target_include_directories", "Include directories changed"),
    ("target_compile_options", "Compile options changed"),
    ("target_compile_definitions", "Compile definitions changed"),
    ("find_package", "Package dependency changed"),
)


@dataclass(frozen=True)
class CMakeSignalDetail:
    signal: str
    command: str
    file_path: str
    lines: tuple[int, ...] = ()


def analyze_cmake_change_details(patch_text: str) -> list[CMakeSignalDetail]:
    ordered_keys: list[tuple[str, str]] = []
    commands_by_key: dict[tuple[str, str], str] = {}
    lines_by_key: dict[tuple[str, str], list[int]] = {}

    for changed_line in iter_changed_lines(patch_text):
        if not _is_cmake_file(changed_line.file_path):
            continue

        content = changed_line.content.lstrip()
        if content.startswith("#"):
            continue

        for command, signal in _CMAKE_SIGNALS:
            if command in content:
                key = (signal, changed_line.file_path)
                if key not in commands_by_key:
                    ordered_keys.append(key)
                    commands_by_key[key] = command
                    lines_by_key[key] = []
                if changed_line.line_number is not None:
                    lines_by_key[key].append(changed_line.line_number)

    return [
        CMakeSignalDetail(
            signal=signal,
            command=commands_by_key[(signal, file_path)],
            file_path=file_path,
            lines=tuple(sorted(set(lines_by_key[(signal, file_path)]))),
        )
        for signal, file_path in ordered_keys
    ]


def analyze_cmake_changes(patch_text: str) -> list[str]:
    signals: list[str] = []
    seen: set[str] = set()

    for detail in analyze_cmake_change_details(patch_text):
        if detail.signal not in seen:
            signals.append(detail.signal)
            seen.add(detail.signal)

    return signals


def _is_cmake_file(file_path: str) -> bool:
    normalized = file_path.replace("\\", "/").lower()
    return (
        normalized == "cmakelists.txt"
        or normalized.endswith("/cmakelists.txt")
        or normalized.endswith(".cmake")
    )
