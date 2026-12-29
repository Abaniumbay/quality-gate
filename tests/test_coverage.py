import json

import pytest

from conftest import config_text
from quality_gate.checks import coverage
from quality_gate.config import parse_text
from quality_gate.errors import Rejected
from quality_gate.git import changes, merge_base

SUITE = '''
[[coverage]]
name = "app"
report = "coverage/lcov.info"
include = ["src/**"]
exclude = ["**/*.test.ts"]
'''


def lcov(records):
    """records: {path: {line: hits}} as LCOV text."""
    out = []
    for path, lines in records.items():
        out.append(f"SF:{path}")
        out.extend(f"DA:{number},{hits}" for number, hits in lines.items())
        out.append("end_of_record")
    return "\n".join(out) + "\n"


def judge(repo, config, baseline=None, without=()):
    base = merge_base(repo.root, "main")
    return coverage.run(repo.root, config, changes(repo.root, base), baseline, set(without))


def start(repo):
    repo.write("src/a.ts", "export function a() {\n  return 1;\n}\n")
    repo.commit("base")
    repo.branch()


def change_a(repo):
    repo.write("src/a.ts", "export function a() {\n  const x = 1;\n  const y = 2;\n  return x + y;\n}\n")
    repo.commit()


def test_changed_lines_that_ran_pass(repo, config_of):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1, 2: 1, 3: 1, 4: 1}}))
    check = judge(repo, config_of(SUITE))
    assert check.status == "pass"
    assert "app: changed-line coverage 3/3 (100.0%), limit 80%." in check.summary


def test_changed_lines_below_the_limit_list_each_uncovered_line(repo, config_of):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1, 2: 1, 3: 0, 4: 0}}))
    check = judge(repo, config_of(SUITE))
    assert check.status == "fail"
    assert [(v.file, v.line) for v in check.violations] == [("src/a.ts", 3), ("src/a.ts", 4)]
    assert "changed-line coverage is 33.3%, the limit is 80%" in check.violations[0].message


def test_lines_the_report_does_not_instrument_do_not_count(repo, config_of):
    start(repo)
    change_a(repo)
    # Only line 2 is instrumented and it ran.
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {2: 1}}))
    assert judge(repo, config_of(SUITE)).status == "pass"


def test_a_changed_file_no_report_mentions_counts_its_function_lines_as_uncovered(repo, config_of):
    start(repo)
    repo.write("src/b.ts", "export type T = number;\nexport function b() {\n  return 2;\n}\n")
    repo.commit()
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1}}))
    check = judge(repo, config_of(SUITE))
    assert [(v.file, v.line) for v in check.violations] == [("src/b.ts", 2), ("src/b.ts", 3), ("src/b.ts", 4)]
    assert "in a file no test loaded" in check.violations[0].message


def test_a_file_of_declarations_only_has_nothing_to_cover(repo, config_of):
    start(repo)
    repo.write("src/types.ts", "export interface T {\n  a: number;\n}\n")
    repo.commit()
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1}}))
    assert judge(repo, config_of(SUITE)).status == "pass"


def test_unreported_files_can_be_ignored(repo, config_of):
    start(repo)
    repo.write("src/b.ts", "export function b() {\n  return 2;\n}\n")
    repo.commit()
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1}}))
    assert judge(repo, config_of(SUITE + 'unreported = "ignore"\n')).status == "pass"


def test_tests_and_files_outside_the_suite_are_not_production(repo, config_of):
    start(repo)
    repo.write("src/a.test.ts", "export function t() {\n  return 1;\n}\n")
    repo.write("scripts/tool.ts", "export function t() {\n  return 1;\n}\n")
    repo.commit()
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1}}))
    assert judge(repo, config_of(SUITE)).status == "pass"


def test_absolute_paths_from_another_machine_are_mapped_by_suffix(repo, config_of):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"/runner/work/app/app/src/a.ts": {2: 0, 3: 0, 4: 0}}))
    assert [v.line for v in judge(repo, config_of(SUITE)).violations] == [2, 3, 4]


def test_cobertura_reports_are_read_with_their_sources(repo, config_of):
    repo.write("backend/src/Api.cs", "class Api {\n  int F() {\n    return 1;\n  }\n}\n")
    repo.commit("base")
    repo.branch()
    repo.write("backend/src/Api.cs", "class Api {\n  int F() {\n    var a = 1;\n    return a;\n  }\n}\n")
    repo.commit()
    repo.write("coverage/backend.xml", f"""<?xml version="1.0"?>
<coverage line-rate="0.5"><sources><source>{repo.root}/backend/</source></sources>
<packages><package><classes>
<class filename="src/Api.cs"><lines><line number="3" hits="1"/><line number="4" hits="0"/></lines></class>
</classes></package></packages></coverage>
""")
    suite = '[[coverage]]\nname = "backend"\nreport = "coverage/backend.xml"\ninclude = ["backend/src/**"]\n'
    check = judge(repo, config_of(suite))
    assert [(v.file, v.line) for v in check.violations] == [("backend/src/Api.cs", 4)]


def test_the_total_may_drop_while_it_stays_above_the_minimum(repo, config_of, tmp_path):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1, 2: 1, 3: 1, 4: 1, 5: 0}}))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "suites": {"app": {"covered": 10, "lines": 10}}}))
    check = judge(repo, config_of(SUITE), baseline)
    assert check.status == "pass"
    assert "app: total coverage 80.0%, base branch 100.0%." in check.summary


def test_a_total_below_the_minimum_may_not_drop_below_the_base_branch(repo, config_of, tmp_path):
    start(repo)
    change_a(repo)
    # Changed lines 2-4 ran; the total is 3 of 10.
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {n: int(n in (2, 3, 4)) for n in range(1, 11)}}))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "suites": {"app": {"covered": 4, "lines": 10}}}))
    check = judge(repo, config_of(SUITE), baseline)
    assert check.status == "fail" and check.violations == []
    assert "app: the total fell below both the 80% minimum and the base branch." in check.summary
    baseline.write_text(json.dumps({"version": 1, "suites": {"app": {"covered": 3, "lines": 10}}}))
    assert judge(repo, config_of(SUITE), baseline).status == "pass"


def test_a_tolerated_drop_lets_a_small_slide_pass(repo, config_of, tmp_path):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {n: int(n in (2, 3, 4)) for n in range(1, 11)}}))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "suites": {"app": {"covered": 31, "lines": 100}}}))
    assert judge(repo, config_of(SUITE), baseline).status == "fail"
    tolerant = parse_text(config_text(SUITE).replace("changed-line-coverage = 80", "changed-line-coverage = 80\ntotal-coverage-drop = 1"), "c.toml")
    assert judge(repo, tolerant, baseline).status == "pass"


def test_a_missing_report_cannot_be_judged(repo, config_of):
    start(repo)
    change_a(repo)
    with pytest.raises(Rejected, match="no report at coverage/lcov.info"):
        judge(repo, config_of(SUITE))


def test_a_suite_the_change_did_not_run_is_noted_and_skipped(repo, config_of):
    start(repo)
    change_a(repo)
    check = judge(repo, config_of(SUITE), without=["app"])
    assert check.status == "pass"
    assert check.summary == "app: not run for this change."


def test_the_baseline_holds_each_suites_production_totals(repo, config_of):
    start(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {1: 1, 2: 0}, "src/a.test.ts": {1: 1}}))
    assert coverage.baseline(repo.root, config_of(SUITE), set()) == {
        "version": 1, "suites": {"app": {"covered": 1, "lines": 2}},
    }


def test_a_malformed_baseline_is_rejected(repo, config_of, tmp_path):
    start(repo)
    change_a(repo)
    repo.write("coverage/lcov.info", lcov({"src/a.ts": {2: 1, 3: 1, 4: 1}}))
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "suites": {"app": {"covered": 5, "lines": 2}}}))
    with pytest.raises(Rejected, match="covered <= lines"):
        judge(repo, config_of(SUITE), baseline)
