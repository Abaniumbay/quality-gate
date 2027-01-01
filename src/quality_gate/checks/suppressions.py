"""The `suppressions` check: a change may not silence a check instead of meeting it.

Three kinds of addition are violations:

- **Markers.** A line the change adds that carries a lint, type, coverage or complexity suppression
  (`eslint-disable`, `@ts-ignore`, `# noqa`, `#pragma warning disable`, `// ignore:`, …, and the
  repository's own `markers`). A marker of the same kind that the change removes from the same file
  pairs off with an added one, so moving or reformatting a line is not a new suppression.
- **Tool configuration.** A watched configuration file gains an entry under a key that excludes
  code from a tool (coverage `omit`, `exclude`, lint `ignores`, rule settings, …), or an added line
  of a watched file matches its pattern. The packaged list covers the common tools; the repository
  can add its own with `[[suppressions.watch]]`.
- **The quality configuration itself.** A raised limit, a new exclusion or allowance, a removed
  coverage suite or architecture rule, and similar loosening of the configuration file.

What a person has accepted is listed under `[[suppressions.allow]]` with a reason. An allowance only
counts once it is on the base branch: a change that adds or widens one is reported, so a change can
never accept its own suppression.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..config import Config, WatchedFile, parse_text
from ..errors import Rejected
from ..git import FileChange, show
from ..globs import matches
from ..report import Check, Violation
from ..settings_files import added_entries, at, kind_of, load

COMMENT = r"(?://|/\*|#|\*|<!--|--)\s*"
SLASHES = r"(?://|/\*|\*)\s*"
HASH = r"#\s*"
# Prose that describes a suppression is not one.
DOCUMENTS = ("*.md", "*.mdx", "*.rst", "*.txt", "*.adoc")


@dataclass(frozen=True)
class Marker:
    id: str
    pattern: re.Pattern[str]


def _marker(marker_id: str, body: str, prefix: str = COMMENT) -> Marker:
    return Marker(marker_id, re.compile(prefix + body))


MARKERS = (
    _marker("eslint-disable", r"eslint-disable(?:-next-line|-line)?(?![\w-])"),
    _marker("oxlint-disable", r"oxlint-disable(?:-next-line|-line)?(?![\w-])"),
    _marker("biome-ignore", r"biome-ignore\b"),
    _marker("deno-lint-ignore", r"deno-lint-ignore\b"),
    _marker("ts-ignore", r"@ts-ignore\b"),
    _marker("ts-expect-error", r"@ts-expect-error\b"),
    _marker("ts-nocheck", r"@ts-nocheck\b"),
    _marker("istanbul-ignore", r"istanbul\s+ignore\b"),
    _marker("c8-ignore", r"c8\s+ignore\b"),
    _marker("v8-ignore", r"v8\s+ignore\b"),
    _marker("node-coverage-ignore", r"node:coverage\s+(?:ignore|disable)\b"),
    _marker("noqa", r"(?:(?:ruff|flake8):\s*)?noqa\b", HASH),
    _marker("type-ignore", r"type:\s*ignore\b", HASH),
    _marker("pyright-ignore", r"pyright:\s*ignore\b", HASH),
    _marker("pylint-disable", r"pylint:\s*disable\b", HASH),
    _marker("no-cover", r"pragma:\s*no\s+(?:cover|branch)\b", HASH),
    _marker("pragma-warning-disable", r"#\s*pragma\s+warning\s+disable\b", prefix=""),
    _marker("suppress-message", r"\bSuppressMessage(?:Attribute)?\s*\(", prefix=""),
    _marker("exclude-from-code-coverage", r"\bExcludeFromCodeCoverage(?:Attribute)?\b(?!\s*=)", prefix=""),
    _marker("dart-ignore", r"ignore(?:_for_file)?\s*:", SLASHES),
    _marker("dart-coverage-ignore", r"coverage:ignore-(?:line|start|end|file)\b", SLASHES),
    _marker("nosonar", r"NOSONAR\b"),
    _marker("lizard-forgive", r"lizard\s+forgives?\b"),
)


@dataclass(frozen=True)
class Watch:
    path: str
    keys: tuple[str, ...] = ()
    pattern: str = ""


IGNORE_LIST = r"^\s*[^#\s]"
WORKFLOW_FLAGS = r"--ignore-pattern|--test-coverage-(?:exclude|include)|--coverage[.-]exclude|--omit\b|\b(?:c8|nyc)\b.*--exclude"
RUFF_KEYS = (
    "exclude", "extend-exclude", "ignore", "extend-ignore", "per-file-ignores", "extend-per-file-ignores",
    "lint.ignore", "lint.extend-ignore", "lint.per-file-ignores", "lint.extend-per-file-ignores", "lint.exclude",
)
FLAKE8_KEYS = tuple(f"flake8.{key}" for key in ("exclude", "extend-exclude", "ignore", "extend-ignore", "per-file-ignores"))
COVERAGE_KEYS = ("run.omit", "report.omit", "report.exclude_lines", "report.exclude_also", "run.source", "run.include")

WATCHED = (
    Watch("bunfig.toml", ("test.coveragePathIgnorePatterns", "test.coverageSkipTestFiles")),
    Watch("tsconfig*.json", ("exclude", "compilerOptions.skipLibCheck", "compilerOptions.strict", "compilerOptions.noImplicitAny", "compilerOptions.checkJs")),
    Watch("{.oxlintrc.json,.oxlintrc.jsonc,.eslintrc,.eslintrc.json}", ("ignorePatterns", "rules", "overrides", "categories")),
    Watch("biome.{json,jsonc}", ("files.ignore", "files.includes", "linter.rules", "overrides")),
    Watch("package.json", ("c8", "nyc", "eslintConfig", "eslintIgnore", "jest.coveragePathIgnorePatterns", "jest.testPathIgnorePatterns"), WORKFLOW_FLAGS),
    Watch("{.c8rc,.c8rc.json,.nycrc,.nycrc.json}", ("exclude", "include", "all")),
    Watch("{.eslintignore,.oxlintignore}", pattern=IGNORE_LIST),
    Watch("{eslint.config,vite.config,vitest.config,vitest.workspace,jest.config}.{js,cjs,mjs,ts,cts,mts}",
          pattern=r"\b(?:ignores|globalIgnores|ignorePatterns|exclude|coveragePathIgnorePatterns)\b"),
    Watch("pyproject.toml", (
        *(f"tool.coverage.{key}" for key in COVERAGE_KEYS), *(f"tool.ruff.{key}" for key in RUFF_KEYS),
        "tool.mypy.exclude", "tool.mypy.ignore_errors", "tool.pyright.exclude", "tool.pyright.ignore",
        "tool.pylint.messages_control.disable", "tool.importlinter.contracts",
    )),
    Watch("{ruff.toml,.ruff.toml}", RUFF_KEYS),
    Watch(".coveragerc", COVERAGE_KEYS),
    Watch("{setup.cfg,tox.ini}", (*(f"coverage:{key}" for key in COVERAGE_KEYS), *FLAKE8_KEYS, "mypy.exclude")),
    Watch(".flake8", FLAKE8_KEYS),
    Watch("{.importlinter,importlinter.ini}", pattern=r"^\s*(?:ignore_imports|allow_indirect_imports|unmatched_ignore_imports_alerting)\b|^\s*\w[\w.]*\s*->\s*\w"),
    Watch("analysis_options.yaml", ("analyzer.exclude", "analyzer.errors", "linter.rules", "dart_code_metrics", "dart_code_linter")),
    Watch("*.runsettings", pattern=r"<(?:ExcludeByFile|ExcludeByAttribute|Exclude|ExcludeAssembliesWithoutSources)\b"),
    Watch("*.{csproj,props,targets}", pattern=r"<(?:NoWarn|WarningsNotAsErrors|ExcludeByFile|ExcludeByAttribute|CoverletExclude\w*)\b|<TreatWarningsAsErrors>\s*false|<Nullable>\s*disable"),
    Watch(".editorconfig", pattern=r"\.severity\s*=\s*(?:none|silent|suggestion)\b|^\s*dotnet_analyzer_diagnostic"),
    Watch(".github/workflows/*.{yml,yaml}", pattern=WORKFLOW_FLAGS),
)


def custom_markers(config: Config) -> list[Marker]:
    return [Marker("custom", re.compile(pattern)) for pattern in config.markers]


def markers_in(line: str, markers: list[Marker]) -> list[str]:
    return [marker.id for marker in markers if marker.pattern.search(line)]


def marker_violations(config: Config, files: list[FileChange], markers: list[Marker]) -> list[Violation]:
    violations = []
    for change in files:
        if matches(change.path, DOCUMENTS):
            continue
        removed = Counter(
            marker for hunk in change.hunks for line in hunk.removed for marker in markers_in(line, markers)
        )
        for number, line in change.added_lines:
            for marker in markers_in(line, markers):
                if removed[marker] > 0:
                    removed[marker] -= 1
                    continue
                if config.allowed(change.path, marker):
                    continue
                violations.append(Violation(change.path, f"Adds a {marker} suppression: {line.strip()[:300]}", number))
    return violations


def _line_of(change: FileChange, text: str) -> int | None:
    needle = text.strip().strip('"')[:80]
    for number, line in change.added_lines:
        if needle and needle in line:
            return number
    return None


def watched_violations(root: Path, base: str, config: Config, files: list[FileChange]) -> list[Violation]:
    watches = list(WATCHED) + [Watch(entry.path, tuple(entry.keys), entry.pattern) for entry in config.watched]
    violations = []
    for change in files:
        if change.path == config.path or config.allowed(change.path, "config"):
            continue
        for watch in watches:
            if not matches(change.path, [watch.path]):
                continue
            if watch.pattern:
                pattern = re.compile(watch.pattern)
                for number, line in change.added_lines:
                    if pattern.search(line):
                        violations.append(Violation(change.path, f"Adds an exclusion or a weaker setting: {line.strip()[:300]}", number))
            if watch.keys and kind_of(change.path):
                violations.extend(key_violations(root, base, change, watch.keys))
    return violations


def key_violations(root: Path, base: str, change: FileChange, keys: tuple[str, ...]) -> list[Violation]:
    after_text = show(root, "HEAD", change.path) or ""
    before_text = show(root, base, change.old_path) if change.old_path else None
    try:
        after = load(change.path, after_text)
        before = load(change.path, before_text) if before_text is not None else {}
    except Rejected as error:
        return [Violation(change.path, f"Cannot judge the change to this configuration: {error}")]
    violations = []
    for key in keys:
        for entry in added_entries(at(before, key), at(after, key)):
            violations.append(Violation(change.path, f"{key} gains {entry[:300]}", _line_of(change, entry)))
    return violations


def _loosened(name: str, before: float, after: float, higher_is_looser: bool) -> str | None:
    if (after > before) if higher_is_looser else (after < before):
        return f"Loosens {name} from {before:g} to {after:g}."
    return None


def config_violations(root: Path, base: str, config: Config, files: list[FileChange]) -> list[Violation]:
    change = next((change for change in files if change.path == config.path), None)
    if change is None:
        return []
    before_text = show(root, base, change.old_path) if change.old_path else None
    if before_text is None:
        return []
    try:
        old = parse_text(before_text, config.path)
    except Rejected:
        return []
    new = config
    found: list[str] = []
    for name, higher in (
        ("cyclomatic-complexity", True), ("function-lines", True), ("parameters", True),
        ("changed-line-coverage", False), ("total-coverage", False), ("total-coverage-drop", True),
    ):
        attribute = name.replace("-", "_")
        message = _loosened(name, getattr(old.limits, attribute), getattr(new.limits, attribute), higher)
        if message:
            found.append(message)
    found += [f"Excludes {glob} from complexity." for glob in new.complexity_exclude if glob not in old.complexity_exclude]
    if old.complexity_blocking and not new.complexity_blocking:
        found.append("Stops complexity from failing the gate.")
    suites = {suite.name: suite for suite in new.coverage}
    for suite in old.coverage:
        current = suites.get(suite.name)
        if current is None:
            found.append(f"Removes the coverage suite {suite.name}.")
            continue
        found += [f"Excludes {glob} from coverage suite {suite.name}." for glob in current.exclude if glob not in suite.exclude]
        if suite.include and current.include != suite.include:
            dropped = [glob for glob in suite.include if glob not in current.include]
            found += [f"Stops covering {glob} in suite {suite.name}." for glob in dropped]
            if not dropped:
                found.append(f"Changes what coverage suite {suite.name} includes.")
        if suite.unreported == "uncovered" and current.unreported == "ignore":
            found.append(f"Stops counting unloaded files in coverage suite {suite.name}.")
    rules = {rule.name: rule for rule in new.architecture}
    for rule in old.architecture:
        current = rules.get(rule.name)
        if current is None:
            found.append(f"Removes the architecture rule {rule.name}.")
        elif current != rule:
            found.append(f"Changes how the architecture rule {rule.name} runs.")
    found += [f"Drops the suppression marker {marker}." for marker in old.markers if marker not in new.markers]
    old_allow = [(allowance.path, tuple(allowance.markers)) for allowance in old.allow]
    found += [
        f"Allows {', '.join(allowance.markers) or 'every suppression'} in {allowance.path}."
        for allowance in new.allow if (allowance.path, tuple(allowance.markers)) not in old_allow
    ]
    old_watched = [(entry.path, tuple(entry.keys), entry.pattern) for entry in old.watched]
    new_watched = [(entry.path, tuple(entry.keys), entry.pattern) for entry in new.watched]
    found += [f"Stops watching {entry[0]}." for entry in old_watched if entry not in new_watched]
    if new.base != old.base:
        found.append(f"Changes the base branch from {old.base} to {new.base}.")
    line = change.added_lines[0][0] if change.added_lines else None
    return [Violation(config.path, f"{message} Only a person changes this, on the base branch.", line) for message in found]


def run(root: Path, base: str, config: Config, files: list[FileChange]) -> Check:
    markers = list(MARKERS) + custom_markers(config)
    violations = marker_violations(config, files, markers)
    violations += watched_violations(root, base, config, files)
    violations += config_violations(root, base, config, files)
    summary = (
        f"The change adds {len(violations)} suppression(s) or exclusion(s)."
        if violations else "The change adds no suppression and no exclusion."
    )
    return Check("suppressions", "Suppressions", summary, violations)
