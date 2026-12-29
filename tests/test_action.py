import re
from pathlib import Path

import yaml

ACTION = Path(__file__).resolve().parents[1] / "action.yml"


def test_the_action_manifest_is_valid_yaml_with_composite_steps():
    manifest = yaml.safe_load(ACTION.read_text())
    assert manifest["runs"]["using"] == "composite"
    assert all("shell" in step or "uses" in step for step in manifest["runs"]["steps"])


def test_every_input_the_steps_read_is_declared():
    manifest = yaml.safe_load(ACTION.read_text())
    used = set(re.findall(r"inputs\.([a-z-]+)", ACTION.read_text()))
    assert used <= set(manifest["inputs"])


def test_third_party_actions_are_pinned_to_a_commit():
    manifest = yaml.safe_load(ACTION.read_text())
    for step in manifest["runs"]["steps"]:
        if "uses" in step:
            assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
