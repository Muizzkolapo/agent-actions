"""Helpers of notebook 25: the brief's data, the model solution, the build and the review.

The notebook asks you for each part of the project in a variable (``None`` = not done yet).
``build`` writes your part where you gave one and the model solution's part elsewhere, and
prints which one it used, so the notebook always runs from top to bottom.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

from course_helpers import store
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.extra.nb23 import design_facts, edit, sandbox_check  # noqa: F401  (used by the notebook)
from course_helpers.show import table

WORKFLOW_NAME = "expense_check"
WORKFLOW = f"agent_workflow/{WORKFLOW_NAME}/agent_config/{WORKFLOW_NAME}.yml"

# ---------------------------------------------------------------------------------------------
# The brief: the input and the policy are given; you design everything else.
# ---------------------------------------------------------------------------------------------

CLAIMS = [
    {"claim_id": "C-01", "employee": "E-104", "category": "meals", "amount": 42.50, "currency": "EUR",
     "description": "Team lunch with the client Acme after the kick-off meeting",
     "receipt_text": "Trattoria Roma\n2x Pasta 28.00\n2x Water 6.50\n2x Coffee 8.00\nTOTAL 42.50 EUR"},
    {"claim_id": "C-02", "employee": "E-104", "category": "travel", "amount": 89.00, "currency": "EUR",
     "description": "Train to Lyon for the supplier visit",
     "receipt_text": "SNCF TGV Paris-Lyon, 2nd class\nCard 4970 1012 3456 7890\nTOTAL 89.00 EUR"},
    {"claim_id": "C-03", "employee": "E-104", "category": "lodging", "amount": 165.00, "currency": "EUR",
     "description": "One hotel night in Lyon for the supplier visit",
     "receipt_text": "Hotel Bellecour\n1 night, single room 150.00\nCity tax 15.00\nTOTAL 165.00 EUR"},
    {"claim_id": "C-04", "employee": "E-211", "category": "office", "amount": 19.90, "currency": "EUR",
     "description": "USB-C cable for the meeting room screen", "receipt_text": ""},
    {"claim_id": "C-05", "employee": "E-104", "category": "meals", "amount": 38.00, "currency": "EUR",
     "description": "Dinner on the Lyon trip",
     "receipt_text": "Bistro du Port\n1x Steak 24.00\n1x Glass of wine 9.00\n1x Water 5.00\nTOTAL 38.00 EUR"},
    {"claim_id": "C-06", "employee": "E-317", "category": "travel", "amount": 54.00, "currency": "EUR",
     "description": "Taxi from the airport to the office", "receipt_text": ""},
    {"claim_id": "C-07", "employee": "E-317", "category": "lodging", "amount": 240.00, "currency": "EUR",
     "description": "One hotel night in Paris for the trade fair",
     "receipt_text": "Hotel Opera Grand\n1 night, double room 240.00\nTOTAL 240.00 EUR"},
    {"claim_id": "C-08", "employee": "E-211", "category": "meals", "amount": 31.20, "currency": "EUR",
     "description": "Lunch with the new hire on her first day",
     "receipt_text": "Green Bowl\n1x Salad bowl 9.70\n1x Juice 3.50\nTOTAL 13.20 EUR"},
    {"claim_id": "C-09", "employee": "E-422", "category": "office", "amount": 64.00, "currency": "USD",
     "description": "Keyboard for the home office",
     "receipt_text": "Tech Corner, New York\n1x Keyboard 64.00\nTOTAL 64.00 USD"},
    {"claim_id": "C-10", "employee": "E-422", "category": "travel", "amount": 120.00, "currency": "GBP",
     "description": "Return train from London to Cambridge for the partner workshop",
     "receipt_text": "LNER return ticket London-Cambridge\nTOTAL 120.00 GBP"},
    {"claim_id": "C-11", "employee": "E-211", "category": "meals", "amount": 22.00, "currency": "EUR",
     "description": "Coffee and pastries for the design workshop", "receipt_text": ""},
    {"claim_id": "C-12", "employee": "E-317", "category": "office", "amount": 23.00, "currency": "EUR",
     "description": "Taxi to the client office in La Defense",
     "receipt_text": "City Cabs Paris\nRide 23.00\nTOTAL 23.00 EUR"},
    {"claim_id": "C-13", "employee": "E-104", "category": "travel", "amount": 310.00, "currency": "EUR",
     "description": "Flight Berlin to Lyon for the supplier audit",
     "receipt_text": "Lufthansa LH1076 BER-LYS, economy\nTOTAL 310.00 EUR"},
    {"claim_id": "C-14", "employee": "E-422", "category": "meals", "amount": 58.00, "currency": "EUR",
     "description": "Dinner with two people from the partner company",
     "receipt_text": "Chez Marie\n2x Menu 52.00\n2x Sparkling water 6.00\nTOTAL 58.00 EUR"},
]

POLICY = {
    "categories": ["meals", "travel", "lodging", "office", "other"],
    "limits_eur": {"meals": 60, "travel": 400, "lodging": 180, "office": 150, "other": 50},
    "receipt_required_over_eur": 25,
    "rates_to_eur": {"EUR": 1.0, "USD": 0.92, "GBP": 1.17},
    "not_refunded": ["wine", "beer", "alcohol", "minibar", "cigarettes"],
}

# The correct status of each claim under the policy, set by hand from the brief.
GOLD = {"C-01": "approve", "C-02": "approve", "C-03": "approve", "C-04": "approve",
        "C-05": "needs_person", "C-06": "needs_person", "C-07": "needs_person", "C-08": "needs_person",
        "C-09": "approve", "C-10": "approve", "C-11": "approve", "C-12": "needs_person",
        "C-13": "approve", "C-14": "approve"}

# What a good model reads in each claim (the category); the scenario pins it, as the starter does.
GOOD_CATEGORY = {"C-01": "meals", "C-02": "travel", "C-03": "lodging", "C-04": "office", "C-05": "meals",
                 "C-06": "travel", "C-07": "lodging", "C-08": "meals", "C-09": "office", "C-10": "travel",
                 "C-11": "meals", "C-12": "travel", "C-13": "travel", "C-14": "meals"}

PROJECT_FILE = """\
project_name: expense_desk
schema_path: schema
seed_data_path: seed_data
tool_path: ["tools"]
"""

# ---------------------------------------------------------------------------------------------
# The model solution, part by part.
# ---------------------------------------------------------------------------------------------

MODEL_WORKFLOW = """\
name: expense_check
description: "Check expense claims against the policy; a person decides the rest"
version: "1.0.0"

defaults:
  json_mode: true
  model_vendor: agac-provider   # the offline mock; a real vendor and model go here
  model_name: mock
  data_source:
    type: local
    folder: ./staging
    file_type: [json]
  context_scope:
    seed:
      policy: $file:expense_policy.json
  retry: {max_attempts: 3}      # D11: a rate limit or a timeout is sent again

actions:
  # Code: convert the amount, mask card numbers, read the receipt total.
  - name: read_claim
    kind: tool
    impl: read_claim
    intent: "Convert the amount, mask card numbers and read the receipt total"
    schema: claim
    context_scope:
      observe: [source.*, seed.policy]

  # Judgment: what was bought, and for what purpose. One unit of outcome.
  - name: claim_facts
    dependencies: [read_claim]
    intent: "Read the category and the business purpose of the expense"
    prompt: $expense_check.Claim_Facts
    schema: claim_facts
    context_scope:
      observe: [read_claim.claim_id, read_claim.description, read_claim.receipt]
    expect:
      repair: auto
      expectations:
        - id: purpose_is_one_sentence
          type: word_count_between
          field: purpose
          params: {min: 3, max: 25}

  # Code: every rule of the policy, and the model's category against the employee's.
  - name: check_claim
    dependencies: [claim_facts]
    kind: tool
    impl: check_claim
    intent: "Check the claim against the policy and pick its lane"
    schema: claim_check
    context_scope:
      observe: [read_claim.*, claim_facts.category, seed.policy]

  # Each claim takes exactly one path, and the paths meet again (D7).
  - route: by_lane
    on: check_claim.lane
    cases:
      clean: [write_approval]
    default: [write_query]

  - name: write_approval
    dependencies: [check_claim]
    intent: "Tell the employee that the claim is approved"
    prompt: $expense_check.Write_Approval
    schema: message
    context_scope:
      observe: [claim_facts.purpose, read_claim.amount_eur]
      passthrough: [check_claim.lane]   # the anchor of the dependency; not sent to the model
    expect:
      repair: auto
      expectations:
        - {id: short_message, type: word_count_between, field: text, params: {min: 8, max: 60}}

  - name: write_query
    dependencies: [check_claim]
    intent: "Ask the employee for what the claim is missing"
    prompt: $expense_check.Write_Query
    schema: message
    context_scope:
      observe: [claim_facts.purpose, check_claim.problems]
    expect:
      repair: auto
      expectations:
        - {id: short_message, type: word_count_between, field: text, params: {min: 8, max: 60}}

  - join: messages
    of: [write_approval, write_query]

  # Code sets the status from the checks; no model decides it (D8).
  - name: decide
    dependencies: [messages, check_claim]
    kind: tool
    impl: decide
    intent: "Set the status of the claim from its checks"
    schema: decision
    context_scope:
      observe: [read_claim.claim_id, read_claim.amount_eur, check_claim.problems, messages.text]
"""

MODEL_PROMPTS = """\
{prompt Claim_Facts}
Read this expense claim {{ read_claim.claim_id }}.

What the employee wrote: {{ read_claim.description }}
The receipt (card numbers masked): {{ read_claim.receipt }}

Give:
- category: one of meals, travel, lodging, office, other, from what was bought.
- purpose: one sentence that says the business purpose, with only facts from the claim.
{end_prompt}

{prompt Write_Approval}
Write a short, friendly message to an employee: their expense claim is approved.
Purpose: {{ claim_facts.purpose }}. Amount refunded: {{ read_claim.amount_eur }} EUR.
{end_prompt}

{prompt Write_Query}
Write a short, polite message to an employee. A person will check their expense claim
({{ claim_facts.purpose }}) because of these problems: {{ check_claim.problems }}.
Ask only for what fixes these problems.
{end_prompt}
"""

MODEL_SCHEMAS = {
    "claim": """\
name: claim
fields:
  - {id: claim_id, type: string, required: true}
  - {id: category_claimed, type: string, required: true}
  - {id: amount, type: number, required: true}
  - {id: currency, type: string, required: true}
  - {id: amount_eur, type: number, required: true}
  - {id: has_receipt, type: boolean, required: true}
  - {id: receipt_total, type: number, required: true}
  - {id: receipt, type: string, required: true}
  - {id: description, type: string, required: true}
""",
    "claim_facts": """\
name: claim_facts
fields:
  - {id: category, type: string, enum: [meals, travel, lodging, office, other], required: true}
  - {id: purpose, type: string, required: true}
""",
    "claim_check": """\
name: claim_check
fields:
  - {id: problems, type: array, items: {type: string}, required: true}
  - {id: lane, type: string, enum: [clean, query], required: true}
""",
    "message": """\
name: message
fields:
  - {id: text, type: string, required: true}
""",
    "decision": """\
name: decision
fields:
  - {id: claim_id, type: string, required: true}
  - {id: status, type: string, enum: [approve, needs_person], required: true}
  - {id: amount_eur, type: number, required: true}
  - {id: reasons, type: array, items: {type: string}, required: true}
  - {id: message, type: string, required: true}
""",
}

MODEL_TOOLS = '''\
"""Tools of expense_check: plain Python, no network, no model. The code decides."""

import re
from typing import Any

from agent_actions import udf_tool

CARD = re.compile(r"\\b(?:\\d[ -]?){12,19}\\b")
TOTAL = re.compile(r"TOTAL\\s+(\\d+(?:[.,]\\d{2})?)")


def _policy(data: Any) -> dict:
    return (data.get("seed") or {}).get("policy") or {}


@udf_tool
def read_claim(data: Any, *args: Any) -> dict:
    """Convert the amount to EUR, mask card numbers, read the receipt total."""
    source, policy = data["source"], _policy(data)
    receipt = CARD.sub("[card]", str(source.get("receipt_text") or ""))
    found = TOTAL.search(receipt)
    rate = float(policy.get("rates_to_eur", {}).get(source["currency"], 0.0))
    return {
        "claim_id": str(source["claim_id"]),
        "category_claimed": str(source["category"]),
        "amount": float(source["amount"]),
        "currency": str(source["currency"]),
        "amount_eur": round(float(source["amount"]) * rate, 2),
        "has_receipt": bool(receipt.strip()),
        "receipt_total": float(found.group(1).replace(",", ".")) if found else 0.0,
        "receipt": receipt,
        "description": str(source.get("description") or ""),
    }


@udf_tool
def check_claim(data: Any, *args: Any) -> dict:
    """Every rule of the policy, and the model's category against the employee's."""
    claim, policy = data.get("read_claim") or {}, _policy(data)
    category = str((data.get("claim_facts") or {}).get("category") or "")
    problems = []
    if category != claim.get("category_claimed"):
        problems.append(f"the receipt looks like {category}, the claim says {claim.get('category_claimed')}")
    if not claim.get("has_receipt"):
        if claim.get("amount_eur", 0) > policy.get("receipt_required_over_eur", 25):
            problems.append(f"no receipt for {claim.get('amount_eur')} EUR")
    elif abs(claim.get("receipt_total", 0) - claim.get("amount", 0)) > 0.01:
        problems.append(f"the receipt says {claim.get('receipt_total')}, the claim says {claim.get('amount')}")
    limit = policy.get("limits_eur", {}).get(category)
    if limit is not None and claim.get("amount_eur", 0) > limit:
        problems.append(f"{claim.get('amount_eur')} EUR is over the {category} limit of {limit} EUR")
    receipt = str(claim.get("receipt") or "").lower()
    problems += [f"the receipt lists {word}, which is not refunded"
                 for word in policy.get("not_refunded", []) if re.search(rf"\\b{word}\\b", receipt)]
    return {"problems": problems, "lane": "query" if problems else "clean"}


@udf_tool
def decide(data: Any, *args: Any) -> dict:
    """approve only when no check found a problem; otherwise a person decides."""
    claim = data.get("read_claim") or {}
    problems = list((data.get("check_claim") or {}).get("problems") or [])
    return {
        "claim_id": claim.get("claim_id", ""),
        "status": "needs_person" if problems else "approve",
        "amount_eur": float(claim.get("amount_eur") or 0),
        "reasons": problems,
        "message": str((data.get("messages") or {}).get("text") or ""),
    }
'''


def _pins() -> str:
    lines = [f"  - match: {{read_claim.claim_id: {cid}}}\n    actions: {{claim_facts: {{pin: {{category: {cat}}}}}}}"
             for cid, cat in GOOD_CATEGORY.items()]
    return "\n".join(lines)


MODEL_SCENARIO = """\
# The scenario of the model solution. A real run does not read this file.
seed: 3
actions:
  claim_facts:                  # every first call gets a rate limit: retry heals it
    errors: {rate: 1.0, kinds: [rate_limit], heal_on_attempt: 2}
  write_query:                  # every first message breaks its length rule: repair heals it
    break_rules: {rules: [word_count_between], rate: 1.0, heal_on_attempt: 2}
records:                        # the category that a good model reads in each claim
""" + _pins() + "\n"

MODEL_EXPECTED = """\
# What a sandbox run of expense_check must produce, with sandbox.yml as its scenario.
exit_code: 0
scenario: {errors: 14, rules_broken: 5}
actions:
  read_claim: {status: completed, records: 14}
  claim_facts: {status: completed, success: 14}
  check_claim: {status: completed, success: 14}
  by_lane: {status: completed, success: 14}
  write_approval: {status: completed, success: 9, sent_elsewhere: 5}
  write_query: {status: completed, success: 5, sent_elsewhere: 9}
  messages: {status: completed, records: 14}
  decide: {status: completed, success: 14}
"""

CHAOS_EXPECTED = """\
# The same workflow under the chaos preset: it must complete with no failed record.
exit_code: 0
actions:
  decide: {status: completed, success: 14}
"""

PARTS = ["workflow", "prompts", "schemas", "tools", "scenario", "expected"]


def _given(project: Path) -> None:
    """The files of the brief: the project file, the claims and the policy."""
    (project / "agent_actions.yml").write_text(PROJECT_FILE, encoding="utf-8")
    staging = project / f"agent_workflow/{WORKFLOW_NAME}/agent_io/staging"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "claims.json").write_text(json.dumps(CLAIMS, indent=2) + "\n", encoding="utf-8")
    (project / "seed_data").mkdir(exist_ok=True)
    (project / "seed_data/expense_policy.json").write_text(json.dumps(POLICY, indent=2) + "\n", encoding="utf-8")
    (project / "templates").mkdir(exist_ok=True)


def _text(value) -> str:
    return Path(value).read_text(encoding="utf-8") if isinstance(value, Path) else str(value)


def build(project: Path, workflow=None, prompts=None, schemas=None, tools=None, scenario=None,
          expected=None) -> dict[str, str]:
    """Write the project: your part where it is not None, the model solution's part elsewhere.

    Each part is a text (or a Path to a file); *schemas* is a dict {schema name: text}.
    Returns {part: "yours" or "model solution"} and prints it.
    """
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)
    _given(project)
    mine = dict(workflow=workflow, prompts=prompts, schemas=schemas, tools=tools, scenario=scenario,
                expected=expected)
    used = {part: "yours" if mine[part] is not None else "model solution" for part in PARTS}
    files = {
        WORKFLOW: _text(workflow) if workflow is not None else MODEL_WORKFLOW,
        f"prompt_store/{WORKFLOW_NAME}.md": _text(prompts) if prompts is not None else MODEL_PROMPTS,
        f"tools/{WORKFLOW_NAME}/expense_tools.py": _text(tools) if tools is not None else MODEL_TOOLS,
        "sandbox.yml": _text(scenario) if scenario is not None else MODEL_SCENARIO,
        "sandbox_expected.yml": _text(expected) if expected is not None else MODEL_EXPECTED,
        "chaos_expected.yml": CHAOS_EXPECTED,
    }
    for name, text in (schemas if schemas is not None else MODEL_SCHEMAS).items():
        files[f"schema/{WORKFLOW_NAME}/{name}.yml"] = _text(text)
    for relative, text in files.items():
        path = project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    table([[part, who] for part, who in used.items()], headers=["part", "which one ran"],
          title="The parts of the project", read="A part you set in the cell above says 'yours'.")
    return used


def statuses(project: Path) -> dict[str, str]:
    """{claim id: status} of `decide`, from the last sandbox run ({} when the design has no such action)."""
    try:
        records = store.records(project, "decide", workflow=WORKFLOW_NAME)
        return {r["content"]["decide"]["claim_id"]: r["content"]["decide"]["status"] for r in records}
    except (AssertionError, KeyError, TypeError) as error:
        print(f"No action `decide` with claim_id and status to read ({type(error).__name__}).",
              "Write your own value check for your design.")
        return {}


def against_gold(project: Path) -> tuple[int, list[str]]:
    """(claims whose status matches the brief's correct status, the ids that do not)."""
    got = statuses(project)
    wrong = sorted(c for c in GOLD if got.get(c) != GOLD[c])
    return len(GOLD) - len(wrong), wrong


def counts(project: Path) -> Counter:
    return Counter(statuses(project).values())


def claims_table() -> list[list]:
    return [[c["claim_id"], c["category"], f"{c['amount']:.2f} {c['currency']}", c["description"],
             "yes" if c["receipt_text"] else "no"] for c in CLAIMS]


def solution_diagram():
    nodes = [
        Node("facts", "claim_facts\ncategory, purpose", "llm"),
        Node("check", "check_claim\npolicy rules", "tool"),
        Node("route", "by_lane\nrouter", "gate"),
        Node("ok", "write_approval", "llm"),
        Node("ask", "write_query", "llm"),
        Node("join", "messages\njoin", "gate"),
        Node("decide", "decide\nthe status", "tool"),
    ]
    edges = [Edge("facts", "check"), Edge("check", "route"),
             Edge("route", "ok", "clean"), Edge("route", "ask", "query"), Edge("ok", "join"),
             Edge("ask", "join"), Edge("join", "decide")]
    return flow(nodes, edges, title="The model solution of expense_check",
                note="First, the tool read_claim converts the amount and reads the receipt total (not drawn).")


def held_count(result) -> str:
    """'n of m hold' from the verdict of a sandbox check."""
    rows = [line.strip() for line in result.out.splitlines() if line.strip().startswith(("✓", "✗"))]
    return f"{sum(r.startswith('✓') for r in rows)} of {len(rows)} expectations hold"


def show_tool(project: Path, name: str) -> None:
    """Show one function of the tools file, from its decorator to the next one."""
    from course_helpers.show import show_file

    path = project / f"tools/{WORKFLOW_NAME}/expense_tools.py"
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"def {name}(")) - 1
    end = next((i for i in range(start + 2, len(lines)) if lines[i].startswith("@udf_tool")), len(lines))
    show_file(path, root=project, lines=(start + 1, end - 1))
