"""Read line coverage from LCOV and Cobertura XML reports, keyed by repository-relative path.

Every test runner the tool is used with writes one of these: Bun, Vitest, c8, Jest and Flutter
write LCOV; coverlet (.NET) and coverage.py (`coverage xml`, pytest-cov) write Cobertura.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from pathlib import Path, PurePosixPath

from .errors import Rejected

# path -> line number -> executed at least once
Lines = dict[str, dict[int, bool]]


class PathMapper:
    """Turns a path as a report wrote it into a tracked repository path, or None.

    Reports name files absolute (often from another machine or container), relative to the folder
    the tests ran in, or relative to a `<source>` root. The first candidate that is a tracked file
    wins: the path under the repository root, the path under the report's own root and every
    shorter suffix of it.
    """

    def __init__(self, root: Path, tracked: set[str], prefix: str = "") -> None:
        self.root = root.resolve()
        self.tracked = tracked
        self.prefix = prefix.strip("/")

    def map(self, written: str, sources: list[str] | None = None) -> str | None:
        text = written.replace("\\", "/").strip()
        if not text:
            return None
        candidates: list[str] = []
        for base in [*(sources or []), ""]:
            joined = f"{base.rstrip('/')}/{text}" if base and not text.startswith("/") else text
            candidate = Path(joined)
            if candidate.is_absolute():
                try:
                    candidates.append(candidate.resolve().relative_to(self.root).as_posix())
                except ValueError:
                    pass
            else:
                candidates.append(joined)
        if not text.startswith("/") and self.prefix:
            candidates.append(f"{self.prefix}/{text}")
        parts = PurePosixPath(text.lstrip("/")).parts
        # A bare file name is too ambiguous to find by suffix, so a suffix keeps at least a folder.
        shortest = len(parts) - 1 if len(parts) == 1 else len(parts) - 2
        candidates.extend(PurePosixPath(*parts[index:]).as_posix() for index in range(shortest + 1))
        for candidate in candidates:
            normal = PurePosixPath(candidate).as_posix()
            if ".." in PurePosixPath(normal).parts:
                continue
            if normal.startswith("./"):
                normal = normal[2:]
            if normal in self.tracked:
                return normal
        return None


def _merge(lines: Lines, path: str, number: int, executed: bool) -> None:
    file = lines.setdefault(path, {})
    file[number] = file.get(number, False) or executed


def read_lcov(report: Path, mapper: PathMapper) -> Lines:
    """Executed state per instrumented line; duplicate records of one file are merged."""
    try:
        text = report.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise Rejected(f"coverage report {report} cannot be read: {error}") from error
    lines: Lines = {}
    current: str | None = None
    records = 0
    for raw in text.splitlines():
        if raw.startswith("SF:"):
            records += 1
            current = mapper.map(raw[3:])
            if current is not None:
                lines.setdefault(current, {})
        elif raw.startswith("DA:") and current is not None:
            fields = raw[3:].split(",")
            try:
                number, hits = int(fields[0]), int(float(fields[1]))
            except (IndexError, ValueError):
                continue
            if number > 0:
                _merge(lines, current, number, hits > 0)
        elif raw.strip() == "end_of_record":
            current = None
    if records == 0:
        raise Rejected(f"coverage report {report} is not LCOV: it has no SF records")
    return lines


def read_cobertura(report: Path, mapper: PathMapper) -> Lines:
    try:
        tree = ElementTree.parse(report)
    except (OSError, ElementTree.ParseError) as error:
        raise Rejected(f"coverage report {report} cannot be read as Cobertura XML: {error}") from error
    root = tree.getroot()
    if root.tag != "coverage":
        raise Rejected(f"coverage report {report} is not Cobertura XML: its root is <{root.tag}>")
    sources = [(element.text or "").strip() for element in root.iter("source") if (element.text or "").strip()]
    lines: Lines = {}
    for element in root.iter("class"):
        path = mapper.map(element.get("filename", ""), sources)
        if path is None:
            continue
        lines.setdefault(path, {})
        for line in element.iter("line"):
            try:
                number, hits = int(line.get("number", "")), int(float(line.get("hits", "0")))
            except ValueError:
                continue
            if number > 0:
                _merge(lines, path, number, hits > 0)
    return lines


def detect_format(report: Path) -> str:
    try:
        with report.open("rb") as handle:
            head = handle.read(4096).lstrip()
    except OSError as error:
        raise Rejected(f"coverage report {report} cannot be read: {error}") from error
    if head.startswith(b"<"):
        return "cobertura"
    return "lcov"


def read_report(report: Path, report_format: str, mapper: PathMapper) -> Lines:
    chosen = detect_format(report) if report_format == "auto" else report_format
    if chosen == "lcov":
        return read_lcov(report, mapper)
    if chosen == "cobertura":
        return read_cobertura(report, mapper)
    raise Rejected(f"unknown coverage format {report_format!r}: use lcov, cobertura or auto")


def merge(target: Lines, source: Lines) -> None:
    for path, numbers in source.items():
        for number, executed in numbers.items():
            _merge(target, path, number, executed)
