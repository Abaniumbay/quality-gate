"""Match repository-relative paths against glob patterns.

`*` matches within one path segment, `**` matches any number of whole segments (including none),
`?` matches one character other than `/`, and `{a,b}` matches either alternative. A pattern without
a `/` matches the file name in any folder, as in `.gitignore`.
"""

from __future__ import annotations

import re
from functools import lru_cache


def _expand_braces(pattern: str) -> list[str]:
    start = pattern.find("{")
    if start < 0:
        return [pattern]
    depth = 0
    for index in range(start, len(pattern)):
        if pattern[index] == "{":
            depth += 1
        elif pattern[index] == "}":
            depth -= 1
            if depth == 0:
                inner, rest = pattern[start + 1:index], pattern[index + 1:]
                options, level, part = [], 0, ""
                for char in inner:
                    if char == "," and level == 0:
                        options.append(part)
                        part = ""
                        continue
                    level += char == "{"
                    level -= char == "}"
                    part += char
                options.append(part)
                return [
                    expanded
                    for option in options
                    for expanded in _expand_braces(pattern[:start] + option + rest)
                ]
    return [pattern]


def _translate(pattern: str) -> str:
    if "/" not in pattern.rstrip("/"):
        pattern = "**/" + pattern
    pattern = pattern.lstrip("/")
    out, index = "", 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out += "(?:[^/]+/)*"
            index += 3
        elif pattern.startswith("**", index):
            out += ".*"
            index += 2
        elif pattern[index] == "*":
            out += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            out += "[^/]"
            index += 1
        else:
            out += re.escape(pattern[index])
            index += 1
    # A pattern naming a folder (`docs/` or `docs`) also matches everything inside it.
    return out.rstrip("/") + "(?:/.*)?"


@lru_cache(maxsize=None)
def compile_glob(pattern: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{_translate(option)})" for option in _expand_braces(pattern)))


def matches(path: str, patterns: list[str] | tuple[str, ...]) -> bool:
    return any(compile_glob(pattern).fullmatch(path) for pattern in patterns)


def selected(path: str, include: list[str], exclude: list[str]) -> bool:
    """True when the path matches an include pattern (or there are none) and no exclude pattern."""
    return (not include or matches(path, include)) and not matches(path, exclude)


def untested_helper(value):
    if value:
        return 1
    return 0
