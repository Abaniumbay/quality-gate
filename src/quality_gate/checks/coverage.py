"""The `coverage` check: the change's own lines are tested, and total coverage does not slide.

Each configured suite (for example a backend and a frontend) is judged on its own, from the coverage
reports its test run wrote:

- **Changed lines.** Of the lines the change adds to the suite's production files, the share that
  ran must reach `changed-line-coverage`. A line the report does not instrument (a comment, a
  declaration) does not count. A changed production file that no report mentions was never loaded
  by a test: with `unreported = "uncovered"` (the default) its added lines inside functions count
  as uncovered; with `"ignore"` it is left out.
- **Total.** The suite's total line coverage passes when it is at least `total-coverage`. Below
  that, it may not drop more than `total-coverage-drop` points under the base branch's total, read
  from a baseline file (`quality-gate baseline` writes one on the base branch). Without a baseline
  the total is only reported.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..config import Config, CoverageSuite
from ..coverage_reports import Lines, PathMapper, merge, read_report
from ..errors import Rejected
from ..git import FileChange, git, show
from ..report import Check, Violation
from .complexity import measurable, measure


@dataclass
class Totals:
    covered: int
    lines: int

    @property
    def fraction(self) -> Fraction | None:
        return Fraction(self.covered, self.lines) if self.lines else None


def percent(value: Fraction | float, places: int = 1) -> str:
    return f"{float(value) * (100 if isinstance(value, Fraction) else 1):.{places}f}%"


def tracked_files(root: Path) -> set[str]:
    return {path for path in git(root, "ls-files", "-z").decode("utf-8", "replace").split("\0") if path}


def report_paths(root: Path, suite: CoverageSuite) -> list[Path]:
    found: list[Path] = []
    for pattern in suite.reports:
        hits = sorted(root.glob(pattern)) if any(char in pattern for char in "*?[") else [root / pattern]
        found.extend(path for path in hits if path.is_file())
    if not found:
        raise Rejected(
            f"coverage suite {suite.name!r}: no report at {', '.join(suite.reports)}; "
            f"run its tests with coverage first, or pass --without-coverage {suite.name} when the change skipped them"
        )
    return found


def read_suite(root: Path, suite: CoverageSuite, tracked: set[str]) -> Lines:
    mapper = PathMapper(root, tracked, suite.prefix)
    lines: Lines = {}
    for report in report_paths(root, suite):
        merge(lines, read_report(report, suite.format, mapper))
    return lines


def totals(suite: CoverageSuite, lines: Lines) -> Totals:
    production = [numbers for path, numbers in lines.items() if suite.is_production(path)]
    return Totals(
        covered=sum(sum(numbers.values()) for numbers in production),
        lines=sum(len(numbers) for numbers in production),
    )


def read_baseline(path: Path | None) -> dict[str, Totals]:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Rejected(f"baseline {path} cannot be read: {error}") from error
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("suites"), dict):
        raise Rejected(f"baseline {path} is not a version 1 quality baseline")
    result: dict[str, Totals] = {}
    for name, entry in data["suites"].items():
        if not isinstance(entry, dict):
            raise Rejected(f"baseline {path}: suite {name!r} must be an object")
        covered, lines = entry.get("covered"), entry.get("lines")
        if not all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in (covered, lines)) or covered > lines:
            raise Rejected(f"baseline {path}: suite {name!r} needs whole numbers covered <= lines")
        result[name] = Totals(covered, lines)
    return result


def baseline(root: Path, config: Config, without: set[str]) -> dict[str, object]:
    """The totals the base branch reached, for later changes to compare with."""
    tracked = tracked_files(root)
    suites: dict[str, object] = {}
    for suite in config.coverage:
        if suite.name in without:
            continue
        measured = totals(suite, read_suite(root, suite, tracked))
        suites[suite.name] = {"covered": measured.covered, "lines": measured.lines}
    return {"version": 1, "suites": suites}


def function_lines(root: Path, path: str) -> set[int]:
    if not measurable(path):
        return set()
    lines: set[int] = set()
    for function in measure(path, show(root, "HEAD", path)):
        lines.update(range(function.start, function.end + 1))
    return lines


def judge_suite(
    root: Path, config: Config, suite: CoverageSuite, lines: Lines, files: list[FileChange],
    before: Totals | None, violations: list[Violation], notes: list[str],
) -> bool:
    """Adds the suite's violations and notes; returns True when its total failed."""
    limit = config.limits.changed_line_coverage
    uncovered: list[tuple[str, int, str]] = []
    eligible = 0
    for change in files:
        if not suite.is_production(change.path):
            continue
        added = [number for number, _ in change.added_lines]
        reported = lines.get(change.path)
        if reported is not None:
            counted = [number for number in added if number in reported]
            eligible += len(counted)
            uncovered.extend((change.path, number, "not run by any test") for number in counted if not reported[number])
        elif suite.unreported == "uncovered":
            inside = function_lines(root, change.path)
            counted = [number for number in added if number in inside]
            eligible += len(counted)
            uncovered.extend((change.path, number, "in a file no test loaded") for number in counted)
    if eligible == 0:
        notes.append(f"{suite.name}: no changed production line to cover.")
    else:
        measured = Fraction(eligible - len(uncovered), eligible)
        notes.append(
            f"{suite.name}: changed-line coverage {eligible - len(uncovered)}/{eligible} "
            f"({percent(measured)}), limit {limit:g}%."
        )
        if measured * 100 < Fraction(str(limit)):
            for path, number, reason in sorted(uncovered):
                violations.append(Violation(
                    path,
                    f"Changed line {reason} ({suite.name}): changed-line coverage is {percent(measured)}, the limit is {limit:g}%.",
                    number,
                ))

    current = totals(suite, lines).fraction
    if current is None:
        notes.append(f"{suite.name}: the reports cover no production line, so there is no total.")
        return False
    minimum = Fraction(str(config.limits.total_coverage)) / 100
    if before is None or before.fraction is None:
        notes.append(f"{suite.name}: total coverage {percent(current)}; no baseline to compare with.")
        return False
    allowed = before.fraction - Fraction(str(config.limits.total_coverage_drop)) / 100
    shown, shown_before = percent(current), percent(before.fraction)
    if shown == shown_before and current != before.fraction:
        shown, shown_before = percent(current, 4), percent(before.fraction, 4)
    notes.append(f"{suite.name}: total coverage {shown}, base branch {shown_before}.")
    if current < minimum and current < allowed:
        notes.append(
            f"{suite.name}: the total fell below both the {config.limits.total_coverage:g}% minimum and the base branch."
        )
        return True
    return False


def run(
    root: Path, config: Config, files: list[FileChange], baseline_file: Path | None, without: set[str],
) -> Check:
    tracked = tracked_files(root)
    before = read_baseline(baseline_file)
    violations: list[Violation] = []
    notes: list[str] = []
    failed = False
    for suite in config.coverage:
        if suite.name in without:
            notes.append(f"{suite.name}: not run for this change.")
            continue
        lines = read_suite(root, suite, tracked)
        failed |= judge_suite(root, config, suite, lines, files, before.get(suite.name), violations, notes)
    if not config.coverage:
        notes.append("No coverage suite is configured.")
    return Check("coverage", "Coverage", " ".join(notes), violations, failed=failed)
