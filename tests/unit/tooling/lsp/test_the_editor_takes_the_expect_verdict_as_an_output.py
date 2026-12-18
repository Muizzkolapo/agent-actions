"""The editor takes `<action>.expect` as part of the action's output, as pre-flight does.

`action_name.field` reads the fields that the action's schema lists, plus the `expect`
verdict that its expectations attach. Pre-flight takes the verdict, and any key under it,
in an `observe` or a `passthrough` entry, and refuses it in a `drop` entry. The editor
reported every one of them as a field the action does not have.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_actions.tooling.lsp.diagnostics import collect_diagnostics
from agent_actions.tooling.lsp.indexer import build_index

_WORKFLOW = """\
name: wf
actions:
  - name: classify
    prompt: $wf.Classify
    schema: label_out
{expect}
  - name: write
    dependencies: [classify]
    prompt: $wf.Write
    schema: label_out
    context_scope:
      {directive}:
        - {reference}
"""

_EXPECT = """\
    expect:
      expectations:
        - id: known_label
          type: accepted_values
          field: label
          params: {values: [a, b]}"""


def _diagnostics(tmp_path: Path, directive: str, reference: str, *, expect: bool) -> list[str]:
    root = tmp_path.resolve() / "proj"
    config_dir = root / "agent_workflow" / "wf" / "agent_config"
    config_dir.mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "schema" / "wf").mkdir(parents=True)
    (root / "agent_actions.yml").write_text("schema_path: schema\n")
    (root / "prompt_store" / "wf.md").write_text(
        "{prompt Classify}\nClassify.\n{end_prompt}\n{prompt Write}\nWrite.\n{end_prompt}\n"
    )
    (root / "schema" / "wf" / "label_out.yml").write_text(
        "name: label_out\nfields:\n  - id: label\n    type: string\n"
    )
    workflow = config_dir / "wf.yml"
    workflow.write_text(
        _WORKFLOW.format(
            expect=_EXPECT if expect else "", directive=directive, reference=reference
        )
    )
    index = build_index(root)
    return [d.message for d in collect_diagnostics(workflow, index)]


_VERDICT_READS = [
    "classify.expect",
    "classify.expect.failed",
    "classify.expect.outcomes",
    "classify.expect.overall_pass",
    "classify.expect.skipped",
]


@pytest.mark.parametrize("directive", ["observe", "passthrough"])
@pytest.mark.parametrize("reference", _VERDICT_READS)
def test_a_read_of_the_verdict_is_not_reported(tmp_path, directive, reference):
    assert _diagnostics(tmp_path, directive, reference, expect=True) == []


@pytest.mark.parametrize("reference", ["classify.expect", "classify.expect.failed"])
def test_a_read_of_the_verdict_without_an_own_expect_block_is_not_reported(tmp_path, reference):
    """Pre-flight takes it too: a `defaults:` level can give the action its rules."""
    assert _diagnostics(tmp_path, "observe", reference, expect=False) == []


def test_a_drop_of_the_verdict_is_still_reported(tmp_path):
    assert _diagnostics(tmp_path, "drop", "classify.expect", expect=True) == [
        "Cannot resolve `classify.expect` — action `classify` has no output field `expect`."
    ]


@pytest.mark.parametrize("directive", ["observe", "passthrough"])
def test_a_field_the_schema_does_not_list_is_still_reported(tmp_path, directive):
    assert _diagnostics(tmp_path, directive, "classify.expected", expect=True) == [
        "Cannot resolve `classify.expected` — action `classify` has no output field `expected`."
    ]


def test_a_field_the_schema_lists_is_not_reported(tmp_path):
    assert _diagnostics(tmp_path, "observe", "classify.label", expect=True) == []
