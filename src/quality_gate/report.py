"""The version 1 quality report: its checks, its bounds and writing it.

The format is `{ "version": 1, "checks": [...] }`. Each check is
`{ id, title, status, summary, violations }` and each violation is `{ file, line?, message }`,
with no other fields. A reader such as a delivery pipeline rejects a report that breaks these
rules, so the report is validated before it is written and trimmed to the reader's bounds.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .errors import Rejected

MAX_CHECKS = 50
MAX_VIOLATIONS = 200
MAX_ID = 64
MAX_TITLE = 200
MAX_SUMMARY = 1000
MAX_MESSAGE = 1000
MAX_FILE = 512
ID = re.compile(r"^[a-z0-9-]+$")


def safe_path(path: str) -> bool:
    """A repository-relative path: no leading slash, no `.` or `..` segment, no backslash or drive."""
    if not path or len(path) > MAX_FILE or "\\" in path or "\0" in path:
        return False
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass
class Violation:
    file: str
    message: str
    line: int | None = None

    def as_json(self) -> dict[str, object]:
        result: dict[str, object] = {"file": self.file}
        if self.line is not None:
            result["line"] = self.line
        result["message"] = _clip(self.message, MAX_MESSAGE)
        return result


@dataclass
class Check:
    id: str
    title: str
    summary: str
    violations: list[Violation] = field(default_factory=list)
    # A check can fail without a violation that names a file, for example a total that dropped.
    failed: bool = False
    # An advisory check lists its violations and still passes; only `failed` fails it.
    advisory: bool = False

    @property
    def status(self) -> str:
        return "fail" if self.failed or (self.violations and not self.advisory) else "pass"

    def as_json(self) -> dict[str, object]:
        shown = self.violations[:MAX_VIOLATIONS]
        summary = self.summary
        if len(self.violations) > len(shown):
            summary += f" Showing the first {len(shown)} of {len(self.violations)} violations."
        return {
            "id": self.id,
            "title": _clip(self.title, MAX_TITLE),
            "status": self.status,
            "summary": _clip(summary, MAX_SUMMARY),
            "violations": [violation.as_json() for violation in shown],
        }


def validate(checks: list[Check]) -> None:
    if len(checks) > MAX_CHECKS:
        raise Rejected(f"a report holds at most {MAX_CHECKS} checks")
    seen: set[str] = set()
    for check in checks:
        if not ID.match(check.id) or len(check.id) > MAX_ID:
            raise Rejected(f"check id {check.id!r} must match [a-z0-9-]+ and be at most {MAX_ID} characters")
        if check.id in seen:
            raise Rejected(f"duplicate check id {check.id!r}")
        seen.add(check.id)
        for violation in check.violations:
            if not safe_path(violation.file):
                raise Rejected(f"{check.id}: violation file {violation.file!r} is not a safe repository-relative path")
            if violation.line is not None and violation.line < 1:
                raise Rejected(f"{check.id}: violation line {violation.line} must be a positive integer")
            if not violation.message:
                raise Rejected(f"{check.id}: a violation has no message")


def render(checks: list[Check]) -> str:
    validate(checks)
    return json.dumps({"version": 1, "checks": [check.as_json() for check in checks]}, indent=2) + "\n"


def write(path: Path, checks: list[Check]) -> None:
    """Writes the report atomically, so a reader never sees half of one."""
    text = render(checks)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".quality-report.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
