"""Each setting of a vendor is in the skill that runs workflows, in the skill that builds
them, and in the mixed_vendors example.
"""

from pathlib import Path

import pytest

from agent_actions.llm.config.vendor_settings import VendorSettings

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "agent_actions" / "skills"
EXAMPLE = ROOT / "examples" / "mixed_vendors"
ACTION_SETTINGS = ["seed", "top_k", "frequency_penalty", "presence_penalty", "reasoning"]


@pytest.mark.parametrize("skill", ["agac-operations", "agac-agent-skills"])
@pytest.mark.parametrize("name", ["vendors:", *VendorSettings.model_fields, *ACTION_SETTINGS])
def test_a_skill_names_it(skill, name):
    assert f"`{name}" in (SKILLS / skill / "SKILL.md").read_text()


@pytest.mark.parametrize("name", VendorSettings.model_fields)
def test_the_example_has_it_under_vendors(name):
    # api_key and base_url are there as comments: they need a gateway.
    assert f" {name}:" in (EXAMPLE / "agent_actions.yml").read_text().split("\nvendors:\n")[1]


@pytest.mark.parametrize("name", ACTION_SETTINGS)
def test_the_example_has_it_on_an_action(name):
    workflow = EXAMPLE / "agent_workflow" / "mixed_vendors" / "agent_config" / "mixed_vendors.yml"
    actions = workflow.read_text().split("\nactions:\n")[1]
    assert f"\n    {name}: " in actions
