from dataclasses import dataclass
import re

from pr_risk.patch import iter_changed_lines


HEADER_EXTENSIONS = (".h", ".hh", ".hpp", ".hxx")
API_SIGNAL_TEMPLATE = "API-like header change detected in {file_path}"

CLASS_DECLARATION = re.compile(r"^(class|struct)\s+\w+(?:\s*[:;]|$)")
ENUM_DECLARATION = re.compile(r"^enum(?:\s+class)?\s+\w+(?:\s*[:;{]|$)")
FUNCTION_DECLARATION = re.compile(
    r"^(?!.*\boperator\b)(?:[\w:<>~*&,\s]+)\s+\w+\s*\([^{};]*\)\s*;"
)
TRAILING_RETURN_DECLARATION = re.compile(
    r"^auto\s+\w+\s*\([^{};]*\)\s*->\s*[^{};]+;"
)


@dataclass(frozen=True)
class ApiSignalDetail:
    signal: str
    file_path: str
    lines: tuple[int, ...] = ()
    declaration_kinds: tuple[str, ...] = ()


def analyze_api_change_details(patch_text: str) -> list[ApiSignalDetail]:
    ordered_files: list[str] = []
    lines_by_file: dict[str, list[int]] = {}
    kinds_by_file: dict[str, list[str]] = {}

    for changed_line in iter_changed_lines(patch_text):
        file_path = changed_line.file_path
        if not _is_header_file(file_path):
            continue
        kind = _classify_api_declaration(changed_line.content)
        if kind is None:
            continue

        if file_path not in lines_by_file:
            ordered_files.append(file_path)
            lines_by_file[file_path] = []
            kinds_by_file[file_path] = []
        if changed_line.line_number is not None:
            lines_by_file[file_path].append(changed_line.line_number)
        if kind not in kinds_by_file[file_path]:
            kinds_by_file[file_path].append(kind)

    return [
        ApiSignalDetail(
            signal=API_SIGNAL_TEMPLATE.format(file_path=file_path),
            file_path=file_path,
            lines=tuple(sorted(set(lines_by_file[file_path]))),
            declaration_kinds=tuple(kinds_by_file[file_path]),
        )
        for file_path in ordered_files
    ]


def analyze_api_changes(patch_text: str) -> list[str]:
    return [detail.signal for detail in analyze_api_change_details(patch_text)]


def _is_header_file(file_path: str) -> bool:
    return file_path.lower().endswith(HEADER_EXTENSIONS)


def _is_api_like_declaration(line: str) -> bool:
    return _classify_api_declaration(line) is not None


def _classify_api_declaration(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    if _is_ignored_line(stripped):
        return None
    if stripped.endswith("{"):
        return None

    class_match = CLASS_DECLARATION.match(stripped)
    if class_match is not None:
        return class_match.group(1)
    if ENUM_DECLARATION.match(stripped) is not None:
        return "enum"
    if FUNCTION_DECLARATION.match(stripped) is not None:
        return "function"
    if TRAILING_RETURN_DECLARATION.match(stripped) is not None:
        return "function"
    return None


def _is_ignored_line(stripped: str) -> bool:
    return (
        stripped.startswith("//")
        or stripped.startswith("/*")
        or stripped.startswith("*")
        or stripped.startswith("#")
    )
