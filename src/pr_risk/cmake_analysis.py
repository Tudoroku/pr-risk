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
    old_lines: tuple[int, ...] = ()
    new_lines: tuple[int, ...] = ()
    old_file_path: str | None = None


def analyze_cmake_change_details(patch_text: str) -> list[CMakeSignalDetail]:
    ordered_keys: list[tuple[str, str, str | None]] = []
    commands_by_key: dict[tuple[str, str, str | None], str] = {}
    old_lines_by_key: dict[tuple[str, str, str | None], list[int]] = {}
    new_lines_by_key: dict[tuple[str, str, str | None], list[int]] = {}

    for changed_line in iter_changed_lines(patch_text):
        is_cmake = _is_cmake_file(changed_line.file_path) or (
            changed_line.old_file_path is not None and _is_cmake_file(changed_line.old_file_path)
        )
        if not is_cmake:
            continue

        content = changed_line.content.lstrip()
        if content.startswith("#"):
            continue

        for command, signal in _CMAKE_SIGNALS:
            if command in content:
                key = (signal, changed_line.file_path, changed_line.old_file_path)
                if key not in commands_by_key:
                    ordered_keys.append(key)
                    commands_by_key[key] = command
                    old_lines_by_key[key] = []
                    new_lines_by_key[key] = []
                if changed_line.line_number is not None:
                    if changed_line.change_type == "removed":
                        old_lines_by_key[key].append(changed_line.line_number)
                    elif changed_line.change_type == "added":
                        new_lines_by_key[key].append(changed_line.line_number)

    return [
        CMakeSignalDetail(
            signal=signal,
            command=commands_by_key[(signal, file_path, old_file_path)],
            file_path=file_path,
            old_lines=tuple(sorted(set(old_lines_by_key[(signal, file_path, old_file_path)]))),
            new_lines=tuple(sorted(set(new_lines_by_key[(signal, file_path, old_file_path)]))),
            old_file_path=old_file_path,
        )
        for signal, file_path, old_file_path in ordered_keys
    ]


def signals_from_details(details: list[CMakeSignalDetail]) -> list[str]:
    signals: list[str] = []
    seen: set[str] = set()

    for detail in details:
        if detail.signal not in seen:
            signals.append(detail.signal)
            seen.add(detail.signal)

    return signals


def analyze_cmake_changes(patch_text: str) -> list[str]:
    return signals_from_details(analyze_cmake_change_details(patch_text))


def _is_cmake_file(file_path: str) -> bool:
    normalized = file_path.replace("\\", "/").lower()
    return (
        normalized == "cmakelists.txt"
        or normalized.endswith("/cmakelists.txt")
        or normalized.endswith(".cmake")
    )
