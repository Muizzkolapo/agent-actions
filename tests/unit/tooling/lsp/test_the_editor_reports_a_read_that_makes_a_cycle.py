"""The editor reports a context_scope read that makes a cycle in the run order, as pre-flight does.

The run order takes each action that an `observe` or `passthrough` entry names as an
upstream of the action that reads it. A read of the action itself, or of an action that
depends on it, makes a cycle, and pre-flight stops the run ("Cyclic dependency detected in
the workflow"). The editor showed nothing.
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
    context_scope:
      {classify_list}:
        - source.text
{classify_extra}
  - name: reply
    dependencies: [classify]
    prompt: $wf.Reply
    schema: reply_out
{reply_versions}    context_scope:
      observe:
        - classify.label
{reply_extra}
  - name: write
    dependencies: [reply]
    prompt: $wf.Reply
    schema: reply_out
    context_scope:
      observe:
        - reply.reply
        - classify.label
"""

_CYCLE = '"Cyclic dependency detected in the workflow"'


def _diagnostics(
    tmp_path: Path,
    *,
    classify_reads: str = "",
    classify_list: str = "observe",
    reply_reads: str = "",
    reply_versions: bool = False,
) -> list[tuple[int, str]]:
    root = tmp_path.resolve() / "proj"
    config_dir = root / "agent_workflow" / "wf" / "agent_config"
    config_dir.mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "schema" / "wf").mkdir(parents=True)
    (root / "agent_actions.yml").write_text("schema_path: schema\n")
    (root / "prompt_store" / "wf.md").write_text(
        "{prompt Classify}\nClassify.\n{end_prompt}\n{prompt Reply}\nReply.\n{end_prompt}\n"
    )
    (root / "schema" / "wf" / "label_out.yml").write_text(
        "name: label_out\nfields:\n  - id: label\n    type: string\n"
    )
    (root / "schema" / "wf" / "reply_out.yml").write_text(
        "name: reply_out\nfields:\n  - id: reply\n    type: string\n"
    )
    workflow = config_dir / "wf.yml"
    workflow.write_text(
        _WORKFLOW.format(
            classify_list=classify_list,
            classify_extra=f"        - {classify_reads}" if classify_reads else "",
            reply_extra=f"        - {reply_reads}" if reply_reads else "",
            reply_versions="    versions: { param: v, range: [1, 2] }\n" if reply_versions else "",
        )
    )
    index = build_index(root)
    return [(d.range.start.line, d.message) for d in collect_diagnostics(workflow, index)]


@pytest.mark.parametrize(
    "reference", ["classify.label", "classify.expect", "classify.expect.failed", "classify.*"]
)
@pytest.mark.parametrize("directive", ["observe", "passthrough"])
def test_a_read_of_the_action_itself_is_reported(tmp_path, reference, directive):
    assert _diagnostics(tmp_path, classify_reads=reference, classify_list=directive) == [
        (
            8,
            f"`classify` reads `{reference}`, its own action. An action reads only the actions "
            f"upstream of it, so the read makes a cycle and pre-flight stops the run: {_CYCLE}.",
        )
    ]


def test_a_read_of_an_action_downstream_is_reported_with_the_path(tmp_path):
    assert _diagnostics(tmp_path, classify_reads="write.reply") == [
        (
            8,
            "`classify` reads `write.reply`, but `write` depends on `classify` "
            "(`write` → `reply` → `classify`), so the read makes a cycle and pre-flight "
            f"stops the run: {_CYCLE}.",
        )
    ]


def test_a_read_of_a_version_variant_of_the_action_itself_is_reported(tmp_path):
    messages = [
        m for _, m in _diagnostics(tmp_path, reply_reads="reply_1.reply", reply_versions=True)
    ]
    assert messages == [
        "`reply` reads `reply_1.reply`, its own action. An action reads only the actions "
        f"upstream of it, so the read makes a cycle and pre-flight stops the run: {_CYCLE}."
    ]


def test_a_drop_of_the_action_itself_is_not_reported(tmp_path):
    """A drop names no upstream: pre-flight takes `drop: [classify.label]` in `classify`."""
    assert _diagnostics(tmp_path, classify_reads="classify.label", classify_list="drop") == []


def test_a_read_of_an_upstream_action_is_not_reported(tmp_path):
    assert _diagnostics(tmp_path, reply_reads="classify.expect") == []


def test_a_read_through_the_dependencies_is_not_reported(tmp_path):
    """`write` reads `classify` through `reply`, which it depends on."""
    assert _diagnostics(tmp_path) == []
