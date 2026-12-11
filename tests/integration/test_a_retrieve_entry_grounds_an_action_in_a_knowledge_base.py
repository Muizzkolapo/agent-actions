"""The starter template grounds its answer in help articles: answer_card retrieves for each ticket.

It also finds similar tickets: ticket_facts searches the records of read_ticket
(`ticket_facts__similar`).

The retrieve entry ``help`` of ``answer_card`` searches the ``help_center`` knowledge base with
``read_ticket.text``, so the search reads real ticket text in a sandbox run. Its step is
``answer_card__help``. It takes answer_card's dependencies, so it searches only for the
records that reach answer_card.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "support_desk"
STEP = "answer_card__help"
ENV = {"OPENAI_API_KEY": ""}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    created = run_agac(tmp_path, "init", "demo", "--template", "sandbox", env=ENV)
    assert created.returncode == 0, created.stdout + created.stderr
    return tmp_path / "demo"


def _run(root: Path, *extra: str):
    result = run_agac(root, "run", "-w", WORKFLOW, "--sandbox", "--wait", *extra, env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _add_actions(root: Path, actions: str) -> None:
    """Add actions to the end of the action list, before the `outputs:` block."""
    workflow = root / "agent_workflow/support_desk/agent_config/support_desk.yml"
    text = workflow.read_text()
    at = text.index("\noutputs:")
    workflow.write_text(text[:at] + actions + text[at:])


def _outputs(root: Path, action: str = STEP) -> dict[str, dict]:
    shown = run_agac(root, "records", "-w", WORKFLOW, "-A", action, "--sandbox", env=ENV)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    return {
        record["content"]["source"]["ticket_id"]: record["content"][action]
        for record in json.loads(shown.stdout)
    }


def test_each_ticket_retrieves_the_article_that_answers_it(project):
    """The golden record names the article that answers each ticket, or none."""
    _run(project)

    outputs = _outputs(project)
    golden = json.loads((project / "seed_data/golden_tickets.json").read_text())

    for record in golden:
        if record["spam"]:
            continue
        found = [m["id"] for m in outputs[record["ticket_id"]]["matches"]]
        if record["answered_by"]:
            assert record["answered_by"] in found, (record["ticket_id"], found)
        else:
            assert found == [], (record["ticket_id"], found)
    top = {ticket: (output["matches"] or [{}])[0] for ticket, output in outputs.items()}
    assert top["T-10822"]["title"] == "API > Error 401 and API keys"
    assert top["T-10822"]["id"] == "knowledge/help_center/api.md#1"
    assert top["T-04072"]["origin"] == "knowledge/help_center/cancellation.md"
    assert len({output["index"] for output in outputs.values()}) == 1


def test_each_ticket_finds_the_ticket_that_says_the_same_in_other_words(project):
    """ticket_facts's entry `similar` searches the records of read_ticket, never the ticket itself.

    read_ticket gives each ticket canonical keywords, so the two plan tickets find each other,
    and a ticket with no keyword in common with another finds none.
    """
    _run(project)

    similar = {
        ticket: [m["id"] for m in output["matches"]]
        for ticket, output in _outputs(project, "ticket_facts__similar").items()
    }

    assert similar["T-07249"][0] == "T-06461"
    assert similar["T-06461"][0] == "T-07249"
    assert similar["T-11666"] == ["T-10822"]
    assert similar["T-09447"] == []
    assert all(ticket not in found for ticket, found in similar.items())
    folder = project / "agent_workflow" / WORKFLOW / "agent_io" / "sandbox" / "retrieve"
    assert [p.name for p in folder.iterdir()] == ["ticket_facts__similar"]


def test_a_ticket_filtered_upstream_never_reaches_the_step(project):
    _run(project)

    # The step takes answer_card's dependencies, so the guard of ticket_facts filters the two
    # spam tickets before the step, as it does before answer_card.
    found = sorted(_outputs(project))
    assert len(found) == 12
    assert "T-SPAM1" not in found
    assert "T-SPAM2" not in found


def test_a_later_action_in_a_route_branch_searches_only_for_the_records_of_its_branch(
    project,
):
    _add_actions(
        project,
        """
  - name: billing_note
    dependencies: [billing_team]
    intent: "Write a note for the billing team"
    prompt: "{{ billing_team.team }}: {% for m in retrieve.policy.matches %}{{ m.id }}{% endfor %}"
    schema: {note: string}
    context_scope:
      observe: [billing_team.*]
      retrieve:
        policy: {from: help_center, query: source.text}
""",
    )
    _run(project)

    billing = _outputs(project, "billing_team")
    assert len(billing) == 4
    assert sorted(_outputs(project, "billing_note__policy")) == sorted(billing)


def test_an_edited_article_warns_the_step_and_rerun_answers_it_again(project):
    _run(project)
    (project / "knowledge/help_center/billing.md").write_text(
        "# Billing\n\n## A charge that you do not recognise\n\n"
        "If you see an extra charge on your statement, we refund it in a week.\n"
    )

    warned = _run(project, "--rerun", "tag_reply")

    said = " ".join((warned.stdout + warned.stderr).split())
    warning = (
        f"answer_card: retrieve 'help' ({STEP}): knowledge base "
        f"'help_center' changed since it answered; run again with --rerun {STEP}"
    )
    assert said.count(warning) == 1
    again = _run(project, "--rerun", STEP)
    assert "knowledge base 'help_center' changed" not in again.stdout + again.stderr
    texts = [m["text"] for m in _outputs(project)["T-00888"]["matches"]]
    assert any("in a week" in text for text in texts), texts


PRODUCT_TOOL = """
from typing import Any

from agent_actions import udf_tool


@udf_tool
def pick_product(data: Any, *args: Any) -> dict:
    priority = data["read_ticket"]["priority"]
    if priority == "high":
        return {"priority": priority, "product": "billing"}
    return {"priority": priority}
"""


SKIP_ON_SUPPORT = """
    guard:
      condition: 'read_ticket.priority == "high"'
      on_false: skip"""


@pytest.mark.parametrize(
    ("where_ref", "guard"),
    [
        # The tool leaves the optional schema field out for a normal-priority ticket.
        ("pick_product.product", ""),
        # The guard skips the tool for a normal-priority ticket: its namespace is null.
        ("pick_product.product", SKIP_ON_SUPPORT),
        # Only the staged ticket T-00121 has a product field.
        ("source.product", ""),
    ],
)
def test_a_where_ref_the_record_lacks_matches_nothing_and_never_fails_it(
    project, where_ref, guard
):
    (project / "tools/support_desk/product_tools.py").write_text(PRODUCT_TOOL)
    staged = project / "agent_workflow/support_desk/agent_io/staging/tickets.json"
    tickets = json.loads(staged.read_text())
    next(t for t in tickets if t["ticket_id"] == "T-00121")["product"] = "billing"
    staged.write_text(json.dumps(tickets))
    (project / "schema/support_desk/product.yml").write_text(
        "name: product\nfields:\n  - {id: priority, type: string, required: true}\n"
        "  - {id: product, type: string, required: false}\n"
    )
    (project / "knowledge/faq.json").write_text(
        json.dumps(
            [
                {
                    "id": "f1",
                    "text": "A subscription charged again is refunded.",
                    "product": "billing",
                },
                {"id": "f2", "text": "A subscription on the app is checked.", "product": "app"},
            ]
        )
    )
    config = project / "agent_actions.yml"
    config.write_text(
        config.read_text()
        + "  faq:\n    sources:\n"
        + "      - {path: knowledge/faq.json, text: text, id: id, metadata: [product]}\n"
    )
    _add_actions(
        project,
        """
  - name: pick_product
    dependencies: [read_ticket]
    kind: tool
    impl: pick_product
    intent: "Pick the product of a billing ticket"
    schema: product__GUARD__
    context_scope:
      observe: [read_ticket.priority]

  - name: faq_note
    dependencies: [pick_product]
    intent: "Write a note from the FAQ"
    prompt: "{% for m in retrieve.faq.matches %}{{ m.id }}{% endfor %}"
    schema: {note: string}
    context_scope:
      observe: ["pick_product.product?"]
      retrieve:
        faq: {from: faq, query: source.text, where: {product: __WHERE__}}
""".replace("__GUARD__", guard).replace("__WHERE__", where_ref),
    )
    _run(project)

    outputs = _outputs(project, "faq_note__faq")
    assert len(outputs) == 14
    assert [m["id"] for m in outputs["T-00121"]["matches"]] == ["f1"]
    assert outputs["T-00888"]["matches"] == []
