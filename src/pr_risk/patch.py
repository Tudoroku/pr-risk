from collections.abc import Iterable
from dataclasses import dataclass
import re


_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_C_ESCAPES = {
    "a": b"\a",
    "b": b"\b",
    "f": b"\f",
    "n": b"\n",
    "r": b"\r",
    "t": b"\t",
    "v": b"\v",
    "\\": b"\\",
    '"': b'"',
}


@dataclass(frozen=True)
class PatchLine:
    file_path: str
    change_type: str
    content: str
    line_number: int | None = None
    old_file_path: str | None = None


def iter_changed_lines(patch_text: str) -> Iterable[PatchLine]:
    current_file = ""
    old_file = ""
    is_copy = False
    in_hunk = False
    old_line: int | None = None
    new_line: int | None = None

    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            old_file, current_file = _parse_diff_git_paths(line)
            is_copy = False
            in_hunk = False
            old_line = None
            new_line = None
            continue

        if line.startswith("@@ "):
            hunk = _HUNK_HEADER_RE.match(line)
            if hunk is not None:
                old_line = int(hunk.group(1))
                new_line = int(hunk.group(2))
                in_hunk = True
            continue

        if not in_hunk:
            if line.startswith("rename from "):
                old_file = _unquote_git_path(line[len("rename from ") :])
            elif line.startswith("rename to "):
                current_file = _unquote_git_path(line[len("rename to ") :])
            elif line.startswith("copy from "):
                is_copy = True
            elif line.startswith("copy to "):
                is_copy = True
                current_file = _unquote_git_path(line[len("copy to ") :])
            elif line.startswith("--- "):
                parsed_old = _parse_header_path(line[4:], "a/")
                if parsed_old is not None:
                    old_file = parsed_old
            elif line.startswith("+++ "):
                raw_new = line[4:].strip()
                if raw_new == "/dev/null":
                    if old_file:
                        current_file = old_file
                else:
                    parsed_new = _parse_header_path(line[4:], "b/")
                    if parsed_new is not None:
                        current_file = parsed_new
            continue

        if line.startswith("\\ "):
            continue

        renamed_from = None if is_copy else (old_file if old_file and old_file != current_file else None)
        if line.startswith("+"):
            yield PatchLine(
                current_file,
                "added",
                line[1:],
                line_number=new_line,
                old_file_path=renamed_from,
            )
            if new_line is not None:
                new_line += 1
        elif line.startswith("-"):
            yield PatchLine(
                current_file,
                "removed",
                line[1:],
                line_number=old_line,
                old_file_path=renamed_from,
            )
            if old_line is not None:
                old_line += 1
        elif line.startswith(" "):
            if old_line is not None:
                old_line += 1
            if new_line is not None:
                new_line += 1


def _parse_diff_git_paths(line: str) -> tuple[str, str]:
    rest = line[len("diff --git ") :]
    if not rest:
        return "", ""

    if rest.startswith('"'):
        first, remainder = _read_quoted_token(rest)
        remainder = remainder.lstrip(" ")
        second = _read_quoted_token(remainder)[0] if remainder.startswith('"') else remainder
        return _strip_prefix(first, "a/"), _strip_prefix(second, "b/")

    if rest.endswith('"'):
        # Unquoted old path followed by quoted new path: a/old "b/new"
        quote_start = rest.find(' "')
        if quote_start != -1:
            first = rest[:quote_start]
            second, _ = _read_quoted_token(rest[quote_start + 1 :])
            return _strip_prefix(first, "a/"), _strip_prefix(second, "b/")

    if not rest.startswith("a/"):
        return "", ""

    body = rest[2:]
    # Check exact midpoint first so identical paths containing " b/" resolve unambiguously.
    sep = " b/"
    if (len(body) - len(sep)) % 2 == 0:
        mid = (len(body) - len(sep)) // 2
        if mid >= 0 and body[mid : mid + len(sep)] == sep and body[:mid] == body[mid + len(sep) :]:
            path = body[:mid]
            return path, path

    parts = body.split(sep, maxsplit=1)
    if len(parts) != 2:
        return "", ""
    return parts[0], parts[1]


def _parse_header_path(raw: str, prefix: str) -> str | None:
    text = raw.strip()
    if text == "/dev/null":
        return None
    if "\t" in text and not text.startswith('"'):
        text = text.split("\t", maxsplit=1)[0]
    unquoted = _unquote_git_path(text)
    return _strip_prefix(unquoted, prefix)


def _strip_prefix(path: str, prefix: str) -> str:
    return path[len(prefix) :] if path.startswith(prefix) else path


def _read_quoted_token(text: str) -> tuple[str, str]:
    # Expects text starting with '"'.
    out = bytearray()
    index = 1
    length = len(text)
    while index < length:
        ch = text[index]
        if ch == '"':
            return out.decode("utf-8", errors="replace"), text[index + 1 :]
        if ch == "\\" and index + 1 < length:
            nxt = text[index + 1]
            if nxt in _C_ESCAPES:
                out.extend(_C_ESCAPES[nxt])
                index += 2
                continue
            if "0" <= nxt <= "7":
                octal = text[index + 1 : index + 4]
                if len(octal) == 3 and all("0" <= c <= "7" for c in octal):
                    out.append(int(octal, 8))
                    index += 4
                    continue
        out.extend(ch.encode("utf-8"))
        index += 1
    return out.decode("utf-8", errors="replace"), ""


def _unquote_git_path(text: str) -> str:
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        token, _ = _read_quoted_token(text)
        return token
    return text
