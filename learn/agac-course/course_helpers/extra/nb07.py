"""Helpers of notebook 07: stand-in models for StubModel, workflow edits, and the layers diagram.

``verbose_model`` stands in for a model that writes long replies to billing and technical
tickets, ignoring the "At most 90 words" line of the prompt, but follows the hint of a
repair prompt. ``sloppy_classifier`` stands in for a model whose first answer to four
tickets is unusable in four different ways, and whose second answer is correct.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.stub_model import schema_default

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

_TICKETS = {t["id"]: t for t in running_example.tickets()}
_BY_SUBJECT = {t["subject"]: t["id"] for t in running_example.tickets()}
_GOLD = running_example.gold()

_LONG = ("Thank you for writing to us, and I am sorry about the trouble with your {what}. "
         "I have read your message with care, and I understand how much this matters to you and to your "
         "team. Our {team} looks at every {category} question like yours in the order it arrives, and "
         "a person who knows this part of the product will check the details of your account. "
         "If we need more information, we will write to you at this address and explain exactly what "
         "we need and why. In the meantime, you do not need to do anything else, and you do not need "
         "to send the same message again. We will keep you up to date at every step until it is fixed. "
         "Thank you again for your patience.")
_SHORT = "Thank you for your message about your {what}. Our {team} has it and will write to you soon."
_TEAMS = {"billing": "Billing desk", "technical": "Engineering support", "account": "Account services",
          "spam": "team"}


def ticket_of(prompt_text: str) -> str | None:
    """The ticket id whose subject the prompt prints (``Subject: ...``), if any."""
    found = re.search(r"^Subject: (.*)$", prompt_text, flags=re.M)
    return _BY_SUBJECT.get(found.group(1).strip()) if found else None


def words(text: str | None) -> int:
    return len((text or "").split())


def _hint_limit(prompt_text: str) -> int | None:
    """The word limit that a repair prompt's hint asks for, if the prompt has such a hint."""
    for hint in re.findall(r"\(hint: ([^)]*)\)", prompt_text):
        found = re.search(r"at most (\d+) words", hint)
        if found:
            return int(found.group(1))
    return None


def verbose_model(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """classify: the correct labels; summarize: the subject; draft_reply: long for billing and technical."""
    if "category" in schema_properties:
        return dict(_GOLD[ticket_of(prompt_text)])
    if "summary" in schema_properties:
        return {"summary": "The customer writes about this: " + prompt_text.split("Message: ")[-1][:60]}
    category = re.search(r"^Category: (\w+)", prompt_text, flags=re.M).group(1)
    what = {"billing": "bill", "technical": "app", "account": "account", "spam": "message"}[category]
    if _hint_limit(prompt_text) is not None or category not in ("billing", "technical"):
        text = _SHORT
    else:
        text = _LONG
    reply = text.format(what=what, team=_TEAMS[category], category=category)
    if "Plan: enterprise" in prompt_text:
        reply += " We will fix this by tomorrow."          # a promise the policy forbids
    return {"reply": reply}


class SloppyClassifier:
    """First answers: T-02 not JSON, T-05 the schema itself, T-06 'Billing', T-07 {}. Later: correct."""

    def __init__(self) -> None:
        self.seen: Counter[str] = Counter()

    def __call__(self, prompt_text: str, schema_properties: dict, model: str):
        if "category" not in schema_properties:
            return schema_default(schema_properties)
        ticket = ticket_of(prompt_text)
        self.seen[ticket] += 1
        if self.seen[ticket] == 1:
            if ticket == "T-02":
                return "Sure! The category is technical, and it is urgent."
            if ticket == "T-05":
                return {"type": "object", "required": ["category", "urgency"],
                        "properties": {"category": {"type": "string"}, "urgency": {"type": "string"}}}
            if ticket == "T-06":
                return {"category": "Billing", "urgency": "normal"}
            if ticket == "T-07":
                return {}
        return dict(_GOLD[ticket])


def use_local_model(project: Path, server, model: str = "stand-in") -> None:
    """Point the workflow's real runs at *server*; a sandbox run still uses the mock."""
    config = project / "agent_actions.yml"
    text = re.sub(r"endpoints:\n  local:\n    url: .*\n    auth: none\n", "", config.read_text(encoding="utf-8"))
    config.write_text(text + server.endpoint_yaml(), encoding="utf-8")
    path = project / WORKFLOW_FILE
    flow_text = path.read_text(encoding="utf-8")
    flow_text = re.sub(r"model_vendor: agac-provider.*", "model_vendor: local   # the endpoint in agent_actions.yml",
                       flow_text)
    path.write_text(re.sub(r"model_name: \S+", f"model_name: {model}", flow_text, count=1), encoding="utf-8")


def set_expect(project: Path, action: str, block: str) -> None:
    """Give *action* the ``expect:`` block *block* (YAML at action indent), replacing an older one."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    head, _, body = text.partition("\nactions:\n")
    parts = re.split(r"\n(?=  - name: )", body.strip("\n"))
    parts = [p.strip("\n") for p in parts]
    for i, part in enumerate(parts):
        if re.search(rf"- name: {action}\n", part + "\n"):
            part = re.sub(r"\n    expect:.*\n(?:      .*\n?)*", "\n", part + "\n").rstrip("\n")
            parts[i] = part + ("\n" + block.strip("\n") if block.strip() else "")
    path.write_text(head + "\nactions:\n" + "\n\n".join(parts) + "\n", encoding="utf-8")


def drop_expect(project: Path, action: str) -> None:
    set_expect(project, action, "")


def reply_words(records: list[dict]) -> dict[str, int]:
    """``{ticket id: words in its reply}`` for the stored records of draft_reply."""
    out = {}
    for r in records:
        reply = (r["content"].get("draft_reply") or {}).get("reply")
        out[r["content"]["source"]["id"]] = words(reply)
    return out


def verdict(record: dict, action: str = "draft_reply") -> list[list]:
    """The outcomes of a record's verdict, as table rows."""
    block = (record["content"].get(action) or {}).get("expect") or {}
    return [[o["id"], o["severity"], o["passed"], o.get("skipped", False), o["detail"] or "—"]
            for o in block.get("outcomes", [])]


def layers_diagram():
    nodes = [
        Node("answer", "the model's answer (text)", "data"),
        Node("shape", "1. parse: is it JSON?\n2. schema: fields, types, enum", "check"),
        Node("rules", "3. rules\n(expect:)", "check"),
        Node("store", "store: the record", "store"),
        Node("again", "ask again: structural (default retry)", "good"),
        Node("fix", "ask again: repair (default auto)", "good"),
    ]
    edges = [Edge("answer", "shape"), Edge("shape", "rules", "both pass"), Edge("rules", "store", "pass"),
             Edge("shape", "again", "1 or 2 fails"), Edge("rules", "fix", "an error rule fails")]
    return flow(nodes, edges, title="The three checks of an answer, in order",
                layers={"answer": 0, "shape": 1, "rules": 2, "store": 3, "again": 2, "fix": 3},
                note="The schema check also refuses an echo of the schema and an empty {}. "
                     "Without an expect: block, nobody asks again.")


def calls(project: Path, kind: str, action: str = "draft_reply", sandbox: bool = False) -> int:
    """The model calls of *kind* (main, repair) that ``agac usage`` counted for *action*, over all runs."""
    from course_helpers import store
    usage = store.usage(project, sandbox=sandbox)["actions"].get(action, {})
    return sum(k["calls"] for k in usage.get("by_kind", []) if k["kind"] == kind)


def repair_feedback(prompt_text: str) -> str:
    """The part of a repair prompt that agac adds after the original prompt."""
    start = prompt_text.index("## Failed expectations")
    return prompt_text[start:prompt_text.index("Regenerate the complete output")].strip()
