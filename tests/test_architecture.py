import json
import sys

import pytest

from quality_gate.checks import architecture
from quality_gate.errors import Rejected


def python(code):
    """A command that runs Python code, quoted for a TOML array."""
    return json.dumps([sys.executable, "-c", code])


def rule(**fields):
    lines = ["[[architecture]]"] + [f"{key} = {value}" for key, value in fields.items()]
    return "\n".join(lines) + "\n"


def run(repo, config_of, extra):
    repo.write("keep.txt", "x\n")
    repo.commit("base")
    return architecture.run(repo.root, config_of(extra))


def test_no_rule_passes_and_says_so(repo, config_of):
    check = run(repo, config_of, "")
    assert (check.status, check.summary) == ("pass", "No architecture rule is configured.")


def test_an_exit_code_rule_passes_when_its_command_succeeds(repo, config_of):
    passing = rule(name='"ok"', command=python("pass"), file='"src/rules.ts"')
    assert run(repo, config_of, passing).status == "pass"


def test_a_failing_exit_code_rule_files_its_output_under_the_rule_file(repo, config_of):
    failing = rule(name='"layers"', command=python("print('core imports web'); raise SystemExit(1)"), file='"src/rules.ts"')
    check = run(repo, config_of, failing)
    assert [(v.file, v.message) for v in check.violations] == [("src/rules.ts", "layers failed:\ncore imports web")]


def test_lines_output_becomes_one_violation_per_line(repo, config_of):
    code = "print('src/core/a.ts:12: imports src/web/b.ts'); print('src/x.ts: no line'); print('noise'); raise SystemExit(1)"
    check = run(repo, config_of, rule(name='"boundaries"', command=python(code), format='"lines"'))
    assert [(v.file, v.line, v.message) for v in check.violations] == [
        ("src/core/a.ts", 12, "boundaries: imports src/web/b.ts"),
        ("src/x.ts", None, "boundaries: no line"),
    ]


def test_a_failing_command_without_parsable_output_and_no_file_cannot_be_judged(repo, config_of):
    code = "print('something broke'); raise SystemExit(3)"
    with pytest.raises(Rejected, match="failed without naming a file"):
        run(repo, config_of, rule(name='"boundaries"', command=python(code), format='"lines"'))


def test_dependency_cruiser_errors_are_violations_and_warnings_are_not(repo, config_of):
    output = json.dumps({"summary": {"violations": [
        {"from": "src/core/a.ts", "to": "src/web/b.ts", "rule": {"name": "core-not-to-web", "severity": "error"}},
        {"from": "src/core/c.ts", "to": "src/web/d.ts", "rule": {"name": "soft", "severity": "warn"}},
    ]}})
    repo.write("depcruise.json", output)
    check = run(repo, config_of, rule(name='"dependencies"', report='"depcruise.json"', format='"dependency-cruiser"'))
    assert [(v.file, v.message) for v in check.violations] == [
        ("src/core/a.ts", "dependencies: core-not-to-web: src/core/a.ts -> src/web/b.ts"),
    ]


def test_import_linter_chains_become_violations_at_the_importing_module(repo, config_of):
    repo.write("src/app/core/service.py", "")
    output = """Contracts: 1 kept, 1 broken.

Broken contracts
----------------

Core is independent
-------------------

app.core is not allowed to import app.web:

- app.core.service -> app.web.views (l.4)

"""
    code = f"print({output!r}); raise SystemExit(1)"
    check = run(repo, config_of, rule(name='"imports"', command=python(code), format='"import-linter"'))
    assert [(v.file, v.line, v.message) for v in check.violations] == [
        ("src/app/core/service.py", 4, "imports: app.core is not allowed to import app.web: app.core.service -> app.web.views"),
    ]


def test_failed_junit_tests_are_violations(repo, config_of):
    repo.write("architecture.xml", """<testsuites><testsuite name="arch">
<testcase name="Domain does not depend on Infrastructure"><failure message="Api.Domain.Order uses Api.Infrastructure"/></testcase>
<testcase name="Passing rule"/>
</testsuite></testsuites>""")
    check = run(repo, config_of, rule(name='"layers"', report='"architecture.xml"', format='"junit"', file='"tests/Architecture/LayerTests.cs"'))
    assert [(v.file, v.message) for v in check.violations] == [
        ("tests/Architecture/LayerTests.cs", "layers: Domain does not depend on Infrastructure failed: Api.Domain.Order uses Api.Infrastructure"),
    ]


def test_failed_trx_tests_are_violations(repo, config_of):
    repo.write("architecture.trx", """<?xml version="1.0"?>
<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>
<UnitTestResult testName="Layers.Domain_is_independent" outcome="Failed"><Output><ErrorInfo><Message>Domain uses Web</Message></ErrorInfo></Output></UnitTestResult>
<UnitTestResult testName="Layers.Other" outcome="Passed"/>
</Results></TestRun>""")
    check = run(repo, config_of, rule(name='"layers"', report='"architecture.trx"', format='"trx"', file='"tests/LayerTests.cs"'))
    assert [v.message for v in check.violations] == ["layers: Layers.Domain_is_independent failed: Domain uses Web"]


def test_a_missing_test_report_cannot_be_judged(repo, config_of):
    with pytest.raises(Rejected, match="cannot be read"):
        run(repo, config_of, rule(name='"layers"', report='"missing.trx"', format='"trx"', file='"tests/LayerTests.cs"'))
