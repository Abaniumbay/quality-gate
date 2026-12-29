"""A throwaway Git repository with a base commit on `main` and a change on a branch."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


class Repository:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True,
        ).stdout

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def remove(self, path: str) -> None:
        self.git("rm", "-q", path)

    def commit(self, message: str = "change") -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def branch(self, name: str = "change") -> None:
        self.git("checkout", "-q", "-b", name)


@pytest.fixture
def repo(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "repo")


@pytest.fixture
def make_repo(tmp_path: Path):
    def make(name: str) -> Repository:
        return Repository(tmp_path / name)
    return make


LIMITS = """version = 1
base = "main"

[limits]
cyclomatic-complexity = 3
function-lines = 10
parameters = 2
changed-line-coverage = 80
"""


def config_text(extra: str = "") -> str:
    """A configuration with small limits, so short fixtures can break them."""
    return LIMITS + extra


@pytest.fixture
def config_of():
    from quality_gate.config import parse_text

    def make(extra: str = ""):
        return parse_text(config_text(extra), "quality/config.toml")
    return make
