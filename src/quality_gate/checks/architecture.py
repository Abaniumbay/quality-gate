"""The `architecture` check: the repository's own dependency rules hold.

The rules themselves stay in the repository, in whatever tool fits it. Each `[[architecture]]` entry
either runs a command or reads a report a test job wrote, and turns its output into violations:

- `exit-code`: the command fails when a rule is broken; its last output lines are the message.
- `lines`: every output line `path:line: message` or `path: message` is a violation; a failing
  command without such a line is one violation with its last output lines.
- `dependency-cruiser`: the JSON of `depcruise --output-type json`; violations of severity `error`.
- `import-linter`: the text output of `lint-imports`.
- `junit` or `trx`: a test report (for example architecture tests); every failed test is a violation.

The whole repository is judged, not only the change: a rule that was already broken stays broken
until it is fixed or the repository's own tool allows it.
"""

from __future__ import annotations

import json
import re
import subprocess
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from ..config import ArchitectureRule, Config
from ..errors import Rejected
from ..report import Check, Violation, safe_path

LINE = re.compile(r"^(?P<file>[^:\s][^:]*?):(?:(?P<line>\d+):)?\s+(?P<message>\S.*)$")
IMPORT_LINTER_HEADER = re.compile(r"^(\S+) is not allowed to import (\S+?):?$")
IMPORT_LINTER_HOP = re.compile(r"^\s*(-\s+)?(\S+) -> (\S+)(?: \(l\.(\d+)[^)]*\))?")
TAIL_LINES = 15


def tail(text: str) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return "\n".join(lines[-TAIL_LINES:])


def run_command(root: Path, rule: ArchitectureRule) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(rule.command, cwd=root, capture_output=True, text=True, errors="replace")
    except OSError as error:
        raise Rejected(f"architecture rule {rule.name!r}: {rule.command[0]} cannot run: {error}") from error


def repository_file(root: Path, text: str) -> str | None:
    """The tool's path as a repository-relative path, or None when it is not one."""
    candidate = text.strip().replace("\\", "/")
    if candidate.startswith("./"):
        candidate = candidate[2:]
    path = Path(candidate)
    if path.is_absolute():
        try:
            candidate = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return None
    return candidate if safe_path(candidate) else None


def from_lines(root: Path, rule: ArchitectureRule, output: str) -> list[Violation]:
    violations = []
    for raw in output.splitlines():
        match = LINE.match(raw.strip())
        if not match:
            continue
        file = repository_file(root, match.group("file"))
        if file is None:
            continue
        line = int(match.group("line")) if match.group("line") else None
        violations.append(Violation(file, f"{rule.name}: {match.group('message')}", line))
    return violations


def from_dependency_cruiser(root: Path, rule: ArchitectureRule, output: str) -> list[Violation]:
    try:
        data = json.loads(output)
        found = data["summary"]["violations"]
    except (ValueError, KeyError, TypeError) as error:
        raise Rejected(f"architecture rule {rule.name!r}: dependency-cruiser output is not its JSON format: {error}") from error
    violations = []
    for entry in found:
        detail = entry.get("rule", {}) if isinstance(entry, dict) else {}
        if detail.get("severity") != "error":
            continue
        source = repository_file(root, str(entry.get("from", ""))) or rule.file
        if not source:
            continue
        target = entry.get("to", "")
        violations.append(Violation(source, f"{rule.name}: {detail.get('name', 'rule')}: {entry.get('from')} -> {target}"))
    return violations


def module_file(root: Path, module: str) -> str | None:
    parts = module.split(".")
    for folder in (root, root / "src"):
        base = folder.joinpath(*parts)
        for candidate in (base.with_suffix(".py"), base / "__init__.py"):
            if candidate.is_file():
                return candidate.relative_to(root).as_posix()
    return None


def from_import_linter(root: Path, rule: ArchitectureRule, output: str) -> list[Violation]:
    violations: list[Violation] = []
    header: tuple[str, str] | None = None
    chain: list[tuple[str, str, int | None]] = []

    def flush() -> None:
        if header and chain:
            source, target = header
            path = " -> ".join([chain[0][0], *(hop[1] for hop in chain)])
            file = module_file(root, chain[0][0]) or module_file(root, source) or rule.file
            if file:
                violations.append(Violation(file, f"{rule.name}: {source} is not allowed to import {target}: {path}", chain[0][2]))

    for raw in output.splitlines():
        match = IMPORT_LINTER_HEADER.match(raw.strip())
        if match:
            flush()
            header, chain = (match.group(1), match.group(2)), []
            continue
        if header is None:
            continue
        hop = IMPORT_LINTER_HOP.match(raw)
        if not hop:
            continue
        step = (hop.group(2), hop.group(3), int(hop.group(4)) if hop.group(4) else None)
        if hop.group(1) or not chain:
            flush()
            chain = [step]
        else:
            chain.append(step)
    flush()
    return violations


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def from_test_report(rule: ArchitectureRule, path: Path) -> list[Violation]:
    try:
        tree = ElementTree.parse(path)
    except (OSError, ElementTree.ParseError) as error:
        raise Rejected(f"architecture rule {rule.name!r}: report {path} cannot be read: {error}") from error
    violations = []
    if rule.format == "junit":
        for case in tree.getroot().iter("testcase"):
            failure = next((child for child in case if child.tag in ("failure", "error")), None)
            if failure is None:
                continue
            detail = (failure.get("message") or failure.text or "").strip().splitlines()
            name = case.get("name", "test")
            violations.append(Violation(rule.file, f"{rule.name}: {name} failed" + (f": {detail[0]}" if detail else "")))
    else:
        for result in tree.getroot().iter():
            if _local(result.tag) != "UnitTestResult" or result.get("outcome") != "Failed":
                continue
            message = next((element.text or "" for element in result.iter() if _local(element.tag) == "Message"), "").strip()
            name = result.get("testName", "test")
            first = message.splitlines()[0] if message else ""
            violations.append(Violation(rule.file, f"{rule.name}: {name} failed" + (f": {first}" if first else "")))
    return violations


def judge(root: Path, rule: ArchitectureRule) -> list[Violation]:
    if rule.report:
        path = root / rule.report
        if rule.format in ("junit", "trx"):
            return from_test_report(rule, path)
        try:
            output = path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            raise Rejected(f"architecture rule {rule.name!r}: report {rule.report} cannot be read: {error}") from error
        failed = False
    else:
        process = run_command(root, rule)
        output, failed = process.stdout, process.returncode != 0
        if rule.format == "exit-code":
            if not failed:
                return []
            return [Violation(rule.file, f"{rule.name} failed:\n{tail(process.stdout + process.stderr)}")]
        if rule.format in ("junit", "trx"):
            raise Rejected(f"architecture rule {rule.name!r}: format {rule.format} reads a report, not a command")
    if rule.format == "lines":
        violations = from_lines(root, rule, output)
    elif rule.format == "dependency-cruiser":
        violations = from_dependency_cruiser(root, rule, output)
    else:
        violations = from_import_linter(root, rule, output)
    if failed and not violations:
        detail = tail(output + process.stderr)
        if not rule.file:
            raise Rejected(f"architecture rule {rule.name!r} failed without naming a file; set its file:\n{detail}")
        violations = [Violation(rule.file, f"{rule.name} failed:\n{detail}")]
    return violations


def run(root: Path, config: Config) -> Check:
    violations: list[Violation] = []
    for rule in config.architecture:
        violations.extend(judge(root, rule))
    names = ", ".join(rule.name for rule in config.architecture)
    if not config.architecture:
        summary = "No architecture rule is configured."
    elif violations:
        summary = f"{len(violations)} architecture rule violation(s) ({names})."
    else:
        summary = f"Every architecture rule holds ({names})."
    return Check("architecture", "Architecture", summary, violations)
