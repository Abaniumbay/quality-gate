"""`quality-gate`: judge a change and write the version 1 quality report.

Exit status: 0 every check passes; 1 a check failed; 2 something could not be judged (a bad
configuration, a missing coverage report, an unknown base). With status 2 the report is still
written when the configuration could be read: the check that could not be judged fails and its
summary says why.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .checks import architecture, complexity, coverage, suppressions
from .config import DEFAULT_PATH, load
from .errors import Rejected
from .git import changes, merge_base, repository_root
from .report import Check, write

CHECK_IDS = ("complexity", "coverage", "architecture", "suppressions")
TITLES = {"complexity": "Complexity", "coverage": "Coverage", "architecture": "Architecture", "suppressions": "Suppressions"}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quality-gate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"quality-gate {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="judge the change against its base and write quality-report.json")
    run.add_argument("--base", help="the base branch or commit (default: base in the configuration, else origin/main)")
    run.add_argument("--config", default=DEFAULT_PATH, help=f"configuration file (default {DEFAULT_PATH})")
    run.add_argument("--output", default="quality-report.json", help="where to write the report (default quality-report.json)")
    run.add_argument("--baseline", type=Path, help="the base branch's quality-baseline.json, for total coverage")
    run.add_argument("--without-coverage", action="append", default=[], metavar="SUITE",
                     help="a coverage suite whose tests the change did not run (repeatable)")
    run.add_argument("--only", action="append", choices=CHECK_IDS, default=[], help="run only this check (repeatable)")

    baseline = commands.add_parser("baseline", help="write the total coverage of each suite, on the base branch")
    baseline.add_argument("--config", default=DEFAULT_PATH)
    baseline.add_argument("--output", default="quality-baseline.json")
    baseline.add_argument("--without-coverage", action="append", default=[], metavar="SUITE")

    check = commands.add_parser("check-config", help="validate the configuration file")
    check.add_argument("--config", default=DEFAULT_PATH)
    return parser


def _judge(check_id: str, run: Callable[[], Check]) -> tuple[Check, bool]:
    try:
        return run(), False
    except Rejected as error:
        return Check(check_id, TITLES[check_id], f"Cannot be judged: {error}", failed=True), True


def run_command(args: argparse.Namespace, root: Path) -> int:
    config = load(root, args.config)
    base = merge_base(root, args.base or config.base)
    files = changes(root, base)
    without = set(args.without_coverage)
    unknown = without - {suite.name for suite in config.coverage}
    if unknown:
        raise Rejected(f"--without-coverage names no configured suite: {', '.join(sorted(unknown))}")
    runners: dict[str, Callable[[], Check]] = {
        "complexity": lambda: complexity.run(root, base, config, files),
        "coverage": lambda: coverage.run(root, config, files, args.baseline, without),
        "architecture": lambda: architecture.run(root, config),
        "suppressions": lambda: suppressions.run(root, base, config, files),
    }
    checks: list[Check] = []
    rejected = False
    for check_id in CHECK_IDS:
        if args.only and check_id not in args.only:
            continue
        check, failed_to_judge = _judge(check_id, runners[check_id])
        checks.append(check)
        rejected |= failed_to_judge
    write(root / args.output, checks)
    for check in checks:
        label = "NOTE" if check.status == "pass" and check.violations else check.status.upper()
        print(f"{label:4}  {check.id}: {check.summary}")
        for violation in check.violations[:20]:
            where = f"{violation.file}:{violation.line}" if violation.line else violation.file
            print(f"      {where}: {violation.message.splitlines()[0]}")
        if len(check.violations) > 20:
            print(f"      … and {len(check.violations) - 20} more in {args.output}")
    if rejected:
        return 2
    return 1 if any(check.status == "fail" for check in checks) else 0


def baseline_command(args: argparse.Namespace, root: Path) -> int:
    config = load(root, args.config)
    data = coverage.baseline(root, config, set(args.without_coverage))
    target = root / args.output
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.output} for {', '.join(data['suites']) or 'no suite'}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        root = repository_root(Path.cwd())
        if args.command == "run":
            return run_command(args, root)
        if args.command == "baseline":
            return baseline_command(args, root)
        load(root, args.config)
        print(f"{args.config} is valid.")
        return 0
    except Rejected as error:
        print(f"quality-gate: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
