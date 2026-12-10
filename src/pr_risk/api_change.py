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
    old_lines: tuple[int, ...] = ()
    new_lines: tuple[int, ...] = ()
    declaration_kinds: tuple[str, ...] = ()
    old_file_path: str | None = None


def analyze_api_change_details(patch_text: str) -> list[ApiSignalDetail]:
    ordered_keys: list[tuple[str, str | None]] = []
    old_lines_by_key: dict[tuple[str, str | None], list[int]] = {}
    new_lines_by_key: dict[tuple[str, str | None], list[int]] = {}
    kinds_by_key: dict[tuple[str, str | None], list[str]] = {}

    for changed_line in iter_changed_lines(patch_text):
        file_path = changed_line.file_path
        old_file_path = changed_line.old_file_path
        is_header = _is_header_file(file_path) or (
            old_file_path is not None and _is_header_file(old_file_path)
        )
        if not is_header:
            continue
        kind = _classify_api_declaration(changed_line.content)
        if kind is None:
            continue

        key = (file_path, old_file_path)
        if key not in old_lines_by_key:
            ordered_keys.append(key)
            old_lines_by_key[key] = []
            new_lines_by_key[key] = []
            kinds_by_key[key] = []
        if changed_line.line_number is not None:
            if changed_line.change_type == "removed":
                old_lines_by_key[key].append(changed_line.line_number)
            elif changed_line.change_type == "added":
                new_lines_by_key[key].append(changed_line.line_number)
        if kind not in kinds_by_key[key]:
            kinds_by_key[key].append(kind)

    return [
        ApiSignalDetail(
            signal=API_SIGNAL_TEMPLATE.format(file_path=file_path),
            file_path=file_path,
            old_lines=tuple(sorted(set(old_lines_by_key[(file_path, old_file_path)]))),
            new_lines=tuple(sorted(set(new_lines_by_key[(file_path, old_file_path)]))),
            declaration_kinds=tuple(kinds_by_key[(file_path, old_file_path)]),
            old_file_path=old_file_path,
        )
        for file_path, old_file_path in ordered_keys
    ]


def signals_from_details(details: list[ApiSignalDetail]) -> list[str]:
    return [detail.signal for detail in details]


def analyze_api_changes(patch_text: str) -> list[str]:
    return signals_from_details(analyze_api_change_details(patch_text))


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
