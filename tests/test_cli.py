import json
import os

import pytest

from conftest import config_text
from quality_gate.cli import main

SUITE = '''
[[coverage]]
name = "app"
report = "lcov.info"
include = ["src/**"]
'''


@pytest.fixture
def inside(repo):
    previous = os.getcwd()
    repo.write("quality/config.toml", config_text(SUITE))
    repo.write("src/a.py", "def a():\n    return 1\n")
    repo.commit("base")
    repo.branch()
    os.chdir(repo.root)
    yield repo
    os.chdir(previous)


def report(repo):
    return json.loads((repo.root / "quality-report.json").read_text())


def test_a_clean_change_passes_every_check_in_order(inside):
    inside.write("src/a.py", "def a():\n    return 2\n")
    inside.commit()
    inside.write("lcov.info", "SF:src/a.py\nDA:2,1\nend_of_record\n")
    assert main(["run"]) == 0
    written = report(inside)
    assert written["version"] == 1
    assert [(check["id"], check["status"]) for check in written["checks"]] == [
        ("complexity", "pass"), ("coverage", "pass"), ("architecture", "pass"), ("suppressions", "pass"),
    ]


def test_a_failing_check_exits_1(inside):
    inside.write("src/a.py", "def a():\n    return 2  # noqa\n")
    inside.commit()
    inside.write("lcov.info", "SF:src/a.py\nDA:2,1\nend_of_record\n")
    assert main(["run", "--output", "out/report.json"]) == 1
    written = json.loads((inside.root / "out" / "report.json").read_text())
    assert [check["id"] for check in written["checks"] if check["status"] == "fail"] == ["suppressions"]


def long_function(inside):
    inside.write("src/a.py", "def a(one, two, three):\n    return 2\n")
    inside.commit()
    inside.write("lcov.info", "SF:src/a.py\nDA:2,1\nend_of_record\n")


def test_a_complexity_violation_alone_exits_0_and_is_printed(inside, capsys):
    long_function(inside)
    assert main(["run"]) == 0
    printed = capsys.readouterr().out
    assert "NOTE  complexity: 1 complexity limit violation(s)" in printed
    assert "src/a.py:1: a rose from 0 to 3 parameters (limit 2)." in printed


def test_a_blocking_complexity_violation_exits_1(inside, capsys):
    inside.git("checkout", "-q", "main")
    inside.write("quality/config.toml", config_text(SUITE + "\n[complexity]\nblocking = true\n"))
    inside.commit()
    inside.git("checkout", "-q", "-B", "change")
    long_function(inside)
    assert main(["run"]) == 1
    assert "FAIL  complexity: 1 complexity limit violation(s)" in capsys.readouterr().out


def test_a_check_that_cannot_be_judged_fails_in_the_report_and_exits_2(inside):
    inside.write("src/a.py", "def a():\n    return 2\n")
    inside.commit()
    assert main(["run"]) == 2
    coverage = report(inside)["checks"][1]
    assert coverage["status"] == "fail"
    assert coverage["summary"].startswith("Cannot be judged: coverage suite 'app': no report at lcov.info")


def test_only_runs_the_named_checks(inside):
    inside.write("src/a.py", "def a():\n    return 2\n")
    inside.commit()
    assert main(["run", "--only", "suppressions", "--only", "complexity"]) == 0
    assert [check["id"] for check in report(inside)["checks"]] == ["complexity", "suppressions"]


def test_an_unknown_suite_to_skip_is_rejected(inside, capsys):
    assert main(["run", "--without-coverage", "web"]) == 2
    assert "--without-coverage names no configured suite: web" in capsys.readouterr().err


def test_a_broken_configuration_writes_no_report(inside, capsys):
    (inside.root / "quality" / "config.toml").write_text(config_text().replace("version = 1", "version = 2"))
    assert main(["run"]) == 2
    assert not (inside.root / "quality-report.json").exists()
    assert "quality/config.toml: version must be 1" in capsys.readouterr().err
    assert main(["check-config"]) == 2


def test_baseline_then_run_compares_totals(inside):
    inside.write("lcov.info", "SF:src/a.py\nDA:1,1\nDA:2,1\nend_of_record\n")
    assert main(["baseline", "--output", "base.json"]) == 0
    assert json.loads((inside.root / "base.json").read_text()) == {"version": 1, "suites": {"app": {"covered": 2, "lines": 2}}}
    inside.write("src/a.py", "def a():\n    return 2\n\n\ndef b():\n    return 3\n")
    inside.commit()
    inside.write("lcov.info", "SF:src/a.py\nDA:1,1\nDA:2,1\nDA:5,1\nDA:6,0\nend_of_record\n")
    assert main(["run", "--baseline", "base.json"]) == 1
    summary = report(inside)["checks"][1]["summary"]
    assert "app: total coverage 75.0%, base branch 100.0%." in summary
