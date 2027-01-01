"""The `complexity` check: changed functions that break the limits, or get worse when they already do.

It reports and does not fail, unless the configuration sets `blocking = true` under `[complexity]`.

Every changed source file lizard can read is measured at HEAD and at the base. A function counts
when the change touches its lines. A metric is a violation when its value is above the limit and
the function is new, or the same function at the base had a lower value. A function that was
already over the limit and did not get worse passes, so old code can be changed without first
rewriting it.

A function's counterpart at the base is the function in the same file (the base path for a renamed
file) with the same signature, else the next unmatched one with the same name, in source order.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import lizard
from lizard_languages import get_reader_for

from ..config import Config
from ..git import FileChange, Hunk, show
from ..report import Check, Violation

METRICS = (
    ("cyclomatic-complexity", "cyclomatic complexity"),
    ("function-lines", "lines of code"),
    ("parameters", "parameters"),
)


@dataclass
class Function:
    name: str
    signature: str
    start: int
    end: int
    values: dict[str, int]


def measurable(path: str) -> bool:
    return get_reader_for(path) is not None


def measure(path: str, text: str | None) -> list[Function]:
    if text is None:
        return []
    info = lizard.analyze_file.analyze_source_code(path, text)
    return [
        Function(
            name=function.name,
            signature=function.long_name,
            start=function.start_line,
            end=function.end_line,
            values={
                "cyclomatic-complexity": function.cyclomatic_complexity,
                # Non-comment lines of code, so documentation never counts against a function.
                "function-lines": function.nloc,
                "parameters": function.parameter_count,
            },
        )
        for function in info.function_list
    ]


def base_line(line: int, hunks: list[Hunk]) -> int:
    """Where a head line stood at the base: every hunk before it moved it by the lines it added and removed."""
    shift = sum(
        len(hunk.added) - len(hunk.removed)
        for hunk in hunks
        if (hunk.end < line if hunk.added else hunk.start <= line)
    )
    return line - shift


def counterparts(head: list[Function], base: list[Function], hunks: list[Hunk] | None = None) -> list[Function | None]:
    """Pairs each head function with the base function it was: same name (and signature first), nearest first."""
    stood = [base_line(function.start, hunks or []) for function in head]
    result: list[Function | None] = [None] * len(head)
    taken: set[int] = set()
    for by_signature in (True, False):
        # The closest pairs in the whole file go first, then the closest in size: taken in head order, a new
        # function would take the counterpart of the one beside it and shift every pair after it by one.
        options = sorted(
            (abs(candidate.start - stood[index]), abs((candidate.end - candidate.start) - (function.end - function.start)), index, position)
            for index, function in enumerate(head)
            if result[index] is None
            for position, candidate in enumerate(base)
            if position not in taken
            and candidate.name == function.name
            and (not by_signature or candidate.signature == function.signature)
        )
        for _distance, _size, index, position in options:
            if result[index] is None and position not in taken:
                result[index] = base[position]
                taken.add(position)
    return result


def touched(function: Function, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= function.end and end >= function.start for start, end in ranges)


def run(root: Path, base: str, config: Config, files: list[FileChange]) -> Check:
    violations: list[Violation] = []
    measured = 0
    for change in sorted(files, key=lambda change: change.path):
        if not config.complexity_applies(change.path) or not measurable(change.path):
            continue
        head = measure(change.path, show(root, "HEAD", change.path))
        before = measure(change.old_path, show(root, base, change.old_path)) if change.old_path else []
        measured += len(head)
        for function, counterpart in zip(head, counterparts(head, before, change.hunks)):
            if not touched(function, change.ranges):
                continue
            for metric, label in METRICS:
                value, limit = function.values[metric], config.limits.by_metric(metric)
                old = None if counterpart is None else counterpart.values[metric]
                if value <= limit or (old is not None and value <= old):
                    continue
                if old is None:
                    message = f"{function.name} is new with {value} {label} (limit {limit})."
                else:
                    message = f"{function.name} rose from {old} to {value} {label} (limit {limit})."
                violations.append(Violation(change.path, message, function.start))
    summary = (
        f"{len(violations)} complexity limit violation(s) in changed functions."
        if violations
        else f"No changed function breaks the limits ({measured} functions in changed source files)."
    )
    if violations and not config.complexity_blocking:
        summary += " Reported only: this does not fail the gate."
    return Check("complexity", "Complexity", summary, violations, advisory=not config.complexity_blocking)
