import pytest

from conftest import config_text
from quality_gate.config import parse_text
from quality_gate.errors import Rejected


def parse(extra=""):
    return parse_text(config_text(extra), "quality/config.toml")


def test_a_minimal_configuration_has_the_documented_defaults():
    config = parse()
    assert config.base == "main"
    assert config.limits.total_coverage == 80
    assert config.limits.total_coverage_drop == 0
    assert config.complexity_blocking is False
    assert config.coverage == [] and config.architecture == [] and config.allow == []


def test_an_unknown_key_is_an_error():
    with pytest.raises(Rejected, match="unknown key"):
        parse("[complexity]\nexclud = []\n")


def test_complexity_blocking_is_a_boolean():
    assert parse("[complexity]\nblocking = true\n").complexity_blocking is True
    with pytest.raises(Rejected, match="blocking must be true or false"):
        parse('[complexity]\nblocking = "yes"\n')


def test_every_limit_is_required():
    with pytest.raises(Rejected, match="missing key.*parameters"):
        parse_text('version = 1\n[limits]\ncyclomatic-complexity = 1\nfunction-lines = 1\nchanged-line-coverage = 1\n', "c.toml")


def test_a_coverage_limit_is_a_percentage():
    with pytest.raises(Rejected, match="at most 100"):
        parse_text(config_text().replace("changed-line-coverage = 80", "changed-line-coverage = 120"), "c.toml")


def test_a_coverage_suite_needs_a_known_format():
    with pytest.raises(Rejected, match="format must be one of"):
        parse('[[coverage]]\nname = "a"\nreport = "x"\nformat = "clover"\n')


def test_an_architecture_rule_runs_a_command_or_reads_a_report_not_both():
    with pytest.raises(Rejected, match="exactly one of command"):
        parse('[[architecture]]\nname = "a"\ncommand = ["x"]\nreport = "r.xml"\nformat = "lines"\n')
    with pytest.raises(Rejected, match="exactly one of command"):
        parse('[[architecture]]\nname = "a"\nformat = "lines"\n')


def test_a_rule_whose_output_names_no_file_needs_one():
    with pytest.raises(Rejected, match="needs file"):
        parse('[[architecture]]\nname = "a"\ncommand = ["x"]\n')


def test_an_allowance_needs_a_reason():
    with pytest.raises(Rejected, match="missing key.*reason"):
        parse('[[suppressions.allow]]\npath = "src/x.ts"\n')


def test_a_marker_must_be_a_regular_expression():
    with pytest.raises(Rejected, match="not a regular expression"):
        parse('[suppressions]\nmarkers = ["("]\n')
