import json

import pytest

from quality_gate.errors import Rejected
from quality_gate.report import MAX_VIOLATIONS, Check, Violation, render, safe_path, write


def test_a_check_without_violations_passes_and_one_with_violations_fails():
    passing = Check("complexity", "Complexity", "ok")
    failing = Check("coverage", "Coverage", "low", [Violation("src/a.ts", "uncovered", 3)])
    report = json.loads(render([passing, failing]))
    assert report == {
        "version": 1,
        "checks": [
            {"id": "complexity", "title": "Complexity", "status": "pass", "summary": "ok", "violations": []},
            {
                "id": "coverage", "title": "Coverage", "status": "fail", "summary": "low",
                "violations": [{"file": "src/a.ts", "line": 3, "message": "uncovered"}],
            },
        ],
    }


def test_a_check_can_fail_without_a_violation():
    assert json.loads(render([Check("coverage", "Coverage", "total dropped", failed=True)]))["checks"][0]["status"] == "fail"


def test_an_advisory_check_lists_its_violations_and_passes_unless_it_failed():
    violations = [Violation("src/a.ts", "long", 3)]
    advisory = json.loads(render([Check("complexity", "Complexity", "s", violations, advisory=True)]))["checks"][0]
    assert advisory == {
        "id": "complexity", "title": "Complexity", "status": "pass", "summary": "s",
        "violations": [{"file": "src/a.ts", "line": 3, "message": "long"}],
    }
    assert Check("complexity", "Complexity", "s", violations, failed=True, advisory=True).status == "fail"


def test_a_violation_without_a_line_leaves_the_field_out():
    report = json.loads(render([Check("architecture", "A", "s", [Violation("src/a.ts", "m")])]))
    assert report["checks"][0]["violations"] == [{"file": "src/a.ts", "message": "m"}]


def test_violations_beyond_the_bound_are_cut_and_the_summary_says_so():
    many = [Violation("src/a.ts", "m", line) for line in range(1, MAX_VIOLATIONS + 6)]
    check = json.loads(render([Check("suppressions", "S", "Too many.", many)]))["checks"][0]
    assert len(check["violations"]) == MAX_VIOLATIONS
    assert check["summary"] == f"Too many. Showing the first {MAX_VIOLATIONS} of {MAX_VIOLATIONS + 5} violations."


def test_long_messages_are_clipped_to_the_bound():
    check = json.loads(render([Check("x", "X", "s", [Violation("a.ts", "m" * 5000)])]))["checks"][0]
    assert len(check["violations"][0]["message"]) == 1000


@pytest.mark.parametrize("path", ["/abs/a.ts", "../a.ts", "a/../b.ts", "./a.ts", "a\\b.ts", "C:/a.ts", "", "a//b.ts"])
def test_unsafe_paths_are_refused(path):
    assert not safe_path(path)
    with pytest.raises(Rejected):
        render([Check("x", "X", "s", [Violation(path, "m")])])


def test_duplicate_or_malformed_ids_are_refused():
    with pytest.raises(Rejected):
        render([Check("x", "X", "s"), Check("x", "X", "s")])
    with pytest.raises(Rejected):
        render([Check("Not Valid", "X", "s")])


def test_write_replaces_the_report_whole(tmp_path):
    target = tmp_path / "out" / "quality-report.json"
    write(target, [Check("x", "X", "s")])
    assert json.loads(target.read_text())["checks"][0]["id"] == "x"
    assert [path.name for path in target.parent.iterdir()] == ["quality-report.json"]
