"""Read what a change did from Git: changed files, added lines and files at a revision."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import Rejected

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def git(root: Path, *args: str) -> bytes:
    """Runs Git in the repository without external diff, text conversion or path quoting."""
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", "-C", str(root), *args],
        capture_output=True,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise Rejected(f"git {' '.join(args[:2])} failed: {message}")
    return result.stdout


def repository_root(start: Path) -> Path:
    return Path(git(start, "rev-parse", "--show-toplevel").decode().strip())


def merge_base(root: Path, base: str) -> str:
    """The commit the change started from: the merge base of the base ref and HEAD."""
    try:
        return git(root, "merge-base", base, "HEAD").decode().strip()
    except Rejected as error:
        raise Rejected(f"base ref {base!r} cannot be resolved to a commit shared with HEAD") from error


def show(root: Path, revision: str, path: str | None) -> str | None:
    """A file's text at a revision, or None when it does not exist there."""
    if path is None:
        return None
    result = subprocess.run(
        ["git", "-C", str(root), "show", f"{revision}:{path}"], capture_output=True,
    )
    return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None


def show_bytes(root: Path, revision: str, path: str) -> bytes:
    return git(root, "show", f"{revision}:{path}")


@dataclass
class Hunk:
    removed: list[str] = field(default_factory=list)
    added: list[tuple[int, str]] = field(default_factory=list)
    # Head lines the hunk touches; a pure deletion touches the line after it.
    start: int = 0
    end: int = 0


@dataclass
class FileChange:
    """One changed file: its path at head, its path at the base (None when added) and its hunks."""

    path: str
    old_path: str | None
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def added_lines(self) -> list[tuple[int, str]]:
        return [line for hunk in self.hunks for line in hunk.added]

    @property
    def ranges(self) -> list[tuple[int, int]]:
        return [(hunk.start, hunk.end) for hunk in self.hunks]


def _decode_path(raw: str) -> str:
    """Undoes Git's C quoting, which it applies to unusual names even without core.quotePath."""
    if not (raw.startswith('"') and raw.endswith('"') and len(raw) >= 2):
        return raw
    simple = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
    body, out, index = raw[1:-1], bytearray(), 0
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            following = body[index + 1]
            if following in simple:
                out.append(simple[following])
                index += 2
                continue
            octal = body[index + 1:index + 4]
            if len(octal) == 3 and all(digit in "01234567" for digit in octal):
                out.append(int(octal, 8))
                index += 4
                continue
        out.extend(char.encode("utf-8"))
        index += 1
    return out.decode("utf-8", "replace")


def changes(root: Path, base: str) -> list[FileChange]:
    """Files added, copied, modified or renamed between the base commit and HEAD, with their hunks.

    Deleted files are left out: nothing of them remains to judge.
    """
    diff = git(
        root, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--unified=0",
        "--find-renames", "--diff-filter=ACMRT", "--src-prefix=a/", "--dst-prefix=b/",
        base, "HEAD", "--",
    ).decode("utf-8", "replace")
    files: list[FileChange] = []
    current: FileChange | None = None
    old: str | None = None
    hunk: Hunk | None = None
    next_line = 0
    for raw in diff.split("\n"):
        if raw.startswith("diff --git "):
            current, old, hunk = None, None, None
            continue
        if hunk is None and raw.startswith("rename from "):
            old = _decode_path(raw[len("rename from "):])
            continue
        if hunk is None and raw.startswith("--- "):
            name = _decode_path(raw[4:].split("\t", 1)[0])
            if name != "/dev/null" and old is None:
                old = name[2:]
            continue
        if hunk is None and raw.startswith("+++ "):
            name = _decode_path(raw[4:].split("\t", 1)[0])
            if name != "/dev/null":
                current = FileChange(path=name[2:], old_path=old)
                files.append(current)
            continue
        match = HUNK.match(raw)
        if match and current is not None:
            start, count = int(match.group(3)), int(match.group(4) or "1")
            hunk = Hunk(start=start, end=start + count - 1 if count else start + 1)
            current.hunks.append(hunk)
            next_line = start
            continue
        if hunk is None:
            continue
        if raw.startswith("-"):
            hunk.removed.append(raw[1:])
        elif raw.startswith("+"):
            hunk.added.append((next_line, raw[1:]))
            next_line += 1
    return files
