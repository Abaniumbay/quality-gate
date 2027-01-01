"""The repository's quality configuration (`quality/config.toml` by default), strictly validated.

Unknown keys are errors, so a misspelt setting never silently means "no limit".
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import Rejected
from .globs import matches, selected
from .report import safe_path

DEFAULT_PATH = "quality/config.toml"
REQUIRED_LIMITS = ("cyclomatic-complexity", "function-lines", "parameters", "changed-line-coverage")
COVERAGE_FORMATS = ("auto", "lcov", "cobertura")
UNREPORTED = ("uncovered", "ignore")
ARCHITECTURE_FORMATS = ("exit-code", "lines", "dependency-cruiser", "import-linter", "junit", "trx")
# Formats whose output can name no file, so the rule names the file its violations are filed under.
NEEDS_FILE = ("exit-code", "junit", "trx")


@dataclass
class Limits:
    cyclomatic_complexity: int
    function_lines: int
    parameters: int
    changed_line_coverage: float
    total_coverage: float = 80
    total_coverage_drop: float = 0

    def by_metric(self, metric: str) -> int:
        return {
            "cyclomatic-complexity": self.cyclomatic_complexity,
            "function-lines": self.function_lines,
            "parameters": self.parameters,
        }[metric]


@dataclass
class CoverageSuite:
    name: str
    reports: list[str]
    format: str = "auto"
    prefix: str = ""
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    # What a changed production file that no report mentions counts as.
    unreported: str = "uncovered"

    def is_production(self, path: str) -> bool:
        return selected(path, self.include, self.exclude)


@dataclass
class ArchitectureRule:
    name: str
    command: list[str] = field(default_factory=list)
    report: str = ""
    format: str = "exit-code"
    file: str = ""


@dataclass
class WatchedFile:
    """A configuration file whose growth can hide code from a lint, type or coverage check."""

    path: str
    # Dotted key paths in a JSON, JSONC, TOML, YAML or INI file: a new entry under one is a suppression.
    keys: list[str] = field(default_factory=list)
    # A regular expression: an added line of the file that matches it is a suppression.
    pattern: str = ""


@dataclass
class Allowance:
    """Suppressions a person accepted in some files: every marker, or only the named ones."""

    path: str
    markers: list[str]
    reason: str

    def allows(self, path: str, marker: str) -> bool:
        return matches(path, [self.path]) and (not self.markers or marker in self.markers)


@dataclass
class Config:
    path: str
    base: str
    limits: Limits
    complexity_exclude: list[str]
    # Whether a complexity violation fails the gate; otherwise it is only reported.
    complexity_blocking: bool
    coverage: list[CoverageSuite]
    architecture: list[ArchitectureRule]
    markers: list[str]
    allow: list[Allowance]
    watched: list[WatchedFile]

    def allowed(self, path: str, marker: str) -> bool:
        return any(allowance.allows(path, marker) for allowance in self.allow)

    def complexity_applies(self, path: str) -> bool:
        return not matches(path, self.complexity_exclude)


def _strings(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise Rejected(f"{where} must be a list of non-empty strings")
    return list(value)


def _table(value: Any, where: str, allowed: set[str], required: frozenset[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Rejected(f"{where} must be a table")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise Rejected(f"{where}: unknown key(s) {', '.join(unknown)}")
    missing = sorted(required - set(value))
    if missing:
        raise Rejected(f"{where}: missing key(s) {', '.join(missing)}")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Rejected(f"{where} must be a non-empty string")
    return value


def _boolean(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise Rejected(f"{where} must be true or false")
    return value


def _number(value: Any, where: str, *, whole: bool = False, maximum: float | None = None) -> Any:
    kinds = (int,) if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or value < 0:
        raise Rejected(f"{where} must be a non-negative {'whole ' if whole else ''}number")
    if maximum is not None and value > maximum:
        raise Rejected(f"{where} must be at most {maximum:g}")
    return value


def _regex(value: str, where: str) -> str:
    try:
        re.compile(value)
    except re.error as error:
        raise Rejected(f"{where} {value!r} is not a regular expression: {error}") from error
    return value


def _array(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise Rejected(f"{where} must be an array of tables")
    return value


def _limits(value: Any, where: str) -> Limits:
    table = _table(
        value, where, {*REQUIRED_LIMITS, "total-coverage", "total-coverage-drop"}, frozenset(REQUIRED_LIMITS),
    )
    return Limits(
        cyclomatic_complexity=_number(table["cyclomatic-complexity"], f"{where} cyclomatic-complexity", whole=True),
        function_lines=_number(table["function-lines"], f"{where} function-lines", whole=True),
        parameters=_number(table["parameters"], f"{where} parameters", whole=True),
        changed_line_coverage=_number(table["changed-line-coverage"], f"{where} changed-line-coverage", maximum=100),
        total_coverage=_number(table.get("total-coverage", 80), f"{where} total-coverage", maximum=100),
        total_coverage_drop=_number(table.get("total-coverage-drop", 0), f"{where} total-coverage-drop", maximum=100),
    )


def _suite(raw: Any, where: str) -> CoverageSuite:
    table = _table(
        raw, where, {"name", "report", "format", "prefix", "include", "exclude", "unreported"},
        frozenset({"name", "report"}),
    )
    reports = table["report"] if isinstance(table["report"], list) else [table["report"]]
    report_format = table.get("format", "auto")
    if report_format not in COVERAGE_FORMATS:
        raise Rejected(f"{where}: format must be one of {', '.join(COVERAGE_FORMATS)}")
    unreported = table.get("unreported", "uncovered")
    if unreported not in UNREPORTED:
        raise Rejected(f"{where}: unreported must be one of {', '.join(UNREPORTED)}")
    prefix = table.get("prefix", "")
    if not isinstance(prefix, str):
        raise Rejected(f"{where}: prefix must be a string")
    return CoverageSuite(
        name=_text(table["name"], f"{where} name"),
        reports=_strings(reports, f"{where} report"),
        format=report_format,
        prefix=prefix,
        include=_strings(table.get("include", []), f"{where} include"),
        exclude=_strings(table.get("exclude", []), f"{where} exclude"),
        unreported=unreported,
    )


def _rule(raw: Any, where: str) -> ArchitectureRule:
    table = _table(raw, where, {"name", "command", "report", "format", "file"}, frozenset({"name"}))
    rule_format = table.get("format", "exit-code")
    if rule_format not in ARCHITECTURE_FORMATS:
        raise Rejected(f"{where}: format must be one of {', '.join(ARCHITECTURE_FORMATS)}")
    command = _strings(table.get("command", []), f"{where} command")
    report = table.get("report", "")
    if not isinstance(report, str):
        raise Rejected(f"{where}: report must be a string")
    if bool(command) == bool(report):
        raise Rejected(f"{where}: give exactly one of command (a tool to run) and report (a file a test job wrote)")
    if rule_format == "exit-code" and not command:
        raise Rejected(f"{where}: format exit-code needs a command")
    file = table.get("file", "")
    if not isinstance(file, str) or (file and not safe_path(file)):
        raise Rejected(f"{where}: file must be a repository-relative path")
    if rule_format in NEEDS_FILE and not file:
        raise Rejected(f"{where}: format {rule_format} names no file, so the rule needs file")
    return ArchitectureRule(
        name=_text(table["name"], f"{where} name"), command=command, report=report,
        format=rule_format, file=file,
    )


def _watched(raw: Any, where: str) -> WatchedFile:
    table = _table(raw, where, {"path", "keys", "pattern"}, frozenset({"path"}))
    keys = _strings(table.get("keys", []), f"{where} keys")
    pattern = table.get("pattern", "")
    if not isinstance(pattern, str):
        raise Rejected(f"{where}: pattern must be a string")
    if not keys and not pattern:
        raise Rejected(f"{where}: give keys, pattern or both")
    if pattern:
        _regex(pattern, f"{where} pattern")
    return WatchedFile(path=_text(table["path"], f"{where} path"), keys=keys, pattern=pattern)


def _allowance(raw: Any, where: str) -> Allowance:
    table = _table(raw, where, {"path", "markers", "reason"}, frozenset({"path", "reason"}))
    return Allowance(
        path=_text(table["path"], f"{where} path"),
        markers=_strings(table.get("markers", []), f"{where} markers"),
        reason=_text(table["reason"], f"{where} reason"),
    )


def parse(data: dict[str, Any], path: str) -> Config:
    top = _table(
        data, path, {"version", "base", "limits", "complexity", "coverage", "architecture", "suppressions"},
        frozenset({"version", "limits"}),
    )
    if top["version"] != 1:
        raise Rejected(f"{path}: version must be 1")
    complexity = _table(top.get("complexity", {}), f"{path}: [complexity]", {"exclude", "blocking"})
    suppressions = _table(top.get("suppressions", {}), f"{path}: [suppressions]", {"markers", "allow", "watch"})
    suites = [_suite(raw, f"{path}: [[coverage]] #{index + 1}") for index, raw in enumerate(_array(top.get("coverage", []), f"{path}: coverage"))]
    if len({suite.name for suite in suites}) != len(suites):
        raise Rejected(f"{path}: coverage suite names must be unique")
    rules = [_rule(raw, f"{path}: [[architecture]] #{index + 1}") for index, raw in enumerate(_array(top.get("architecture", []), f"{path}: architecture"))]
    if len({rule.name for rule in rules}) != len(rules):
        raise Rejected(f"{path}: architecture rule names must be unique")
    markers = _strings(suppressions.get("markers", []), f"{path}: [suppressions] markers")
    for marker in markers:
        _regex(marker, f"{path}: [suppressions] marker")
    return Config(
        path=path,
        base=_text(top.get("base", "origin/main"), f"{path}: base"),
        limits=_limits(top["limits"], f"{path}: [limits]"),
        complexity_exclude=_strings(complexity.get("exclude", []), f"{path}: [complexity] exclude"),
        complexity_blocking=_boolean(complexity.get("blocking", False), f"{path}: [complexity] blocking"),
        coverage=suites,
        architecture=rules,
        markers=markers,
        allow=[
            _allowance(raw, f"{path}: [[suppressions.allow]] #{index + 1}")
            for index, raw in enumerate(_array(suppressions.get("allow", []), f"{path}: suppressions.allow"))
        ],
        watched=[
            _watched(raw, f"{path}: [[suppressions.watch]] #{index + 1}")
            for index, raw in enumerate(_array(suppressions.get("watch", []), f"{path}: suppressions.watch"))
        ],
    )


def parse_text(text: str, path: str) -> Config:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Rejected(f"{path} is not valid TOML: {error}") from error
    return parse(data, path)


def load(root: Path, path: str = DEFAULT_PATH) -> Config:
    try:
        text = (root / path).read_text(encoding="utf-8")
    except OSError as error:
        raise Rejected(f"{path} cannot be read: {error}") from error
    return parse_text(text, path)
