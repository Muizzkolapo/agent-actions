"""Helpers of notebook 08: a writer and a judge for StubModel, the check and tool files, edits.

The writer stands in for the model that drafts replies; the judge stands in for a second
model that reads a reply's meaning. Both are plain functions, so every verdict below can
be traced to a rule you can read here.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.paths import DATA

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

_TICKETS = running_example.tickets()
_GOLD = running_example.gold()
_BY_SUBJECT = {t["subject"]: t["id"] for t in _TICKETS}
_BY_BODY = {t["body"]: t["id"] for t in _TICKETS}
_TEAMS = {"billing": "Billing desk", "technical": "Engineering support", "account": "Account services",
          "spam": "support team"}
_HOURS = {"enterprise": 2, "pro": 8, "free": 24}
GENERIC = "Thank you for reaching out! We will look into it soon."

_STOP = {"about", "there", "their", "which", "would", "could", "please", "thank", "message", "reply",
         "customer", "needs", "writes", "with", "this", "that", "your", "from", "have", "will"}


def _line(prompt_text: str, label: str) -> str:
    found = re.search(rf"^{label}: (.*)$", prompt_text, flags=re.M)
    return found.group(1).strip() if found else ""


def writer(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """The drafting model: correct labels; replies that name the ticket, except to free-plan tickets."""
    if "category" in schema_properties:
        return dict(_GOLD[_BY_SUBJECT[_line(prompt_text, "Subject")]])
    if "summary" in schema_properties:
        ticket = next(t for t in _TICKETS if t["id"] == _BY_BODY[_line(prompt_text, "Message")])
        return {"summary": f'The customer needs help with "{ticket["subject"]}".'}
    subject = re.search(r'help with "([^"]+)"', prompt_text).group(1)
    category = re.search(r"^Category: (\w+)", prompt_text, flags=re.M).group(1)
    tier = _line(prompt_text, "Plan")
    fixing = "Write this reply again" in prompt_text
    if tier == "free" and not fixing:
        reply = GENERIC                                   # polite, short, and says nothing
    elif tier == "enterprise":
        reply = (f'Thank you for your message about "{subject}" and please know that our {_TEAMS[category]} '
                 f"has it now and that a person who knows your account will read it with care and "
                 f"write to you within {_HOURS[tier]} hours.")
    else:
        reply = (f'Thank you for your message about "{subject}". Our {_TEAMS[category]} has it and '
                 f"will write to you within {_HOURS[tier]} hours.")
    out = {"reply": reply}
    if "follows_policy" in schema_properties:
        out["follows_policy"] = True                      # the writer grades its own reply
    return out


def _judged(prompt_text: str) -> tuple[str, str]:
    """(grounding summary, value under test) from agac's judge prompt."""
    summary = re.search(r"^- summarize\.summary: (.*)$", prompt_text, flags=re.M)
    value = re.search(r"## Value under test\n(.*?)\n\nRespond with", prompt_text, flags=re.S)
    return (summary.group(1) if summary else ""), (value.group(1).strip() if value else "")


def judge(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """The judging model: a reply passes when it names what the summary says the customer needs."""
    summary, value = _judged(prompt_text)
    need = {w for w in re.findall(r"[a-z]{4,}", summary.lower()) if w not in _STOP}
    shared = need & set(re.findall(r"[a-z]{4,}", value.lower()))
    if shared:
        return {"passed": True, "reason": f"The reply names the problem ({', '.join(sorted(shared))})."}
    return {"passed": False, "reason": "The reply does not say what the customer needs."}


class NoisyJudge:
    """The same judge, wrong on one vote in three for each value (which vote depends on the value)."""

    def __init__(self) -> None:
        self.votes: Counter[str] = Counter()

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        verdict = judge(prompt_text, schema_properties, model)
        _, value = _judged(prompt_text)
        self.votes[value] += 1
        if (self.votes[value] + len(value)) % 3 == 0:
            return {"passed": not verdict["passed"], "reason": "A careless vote."}
        return verdict


class Models:
    """Route each request by its model name: the writer for actions, a judge for `judge-model`."""

    def __init__(self, judge_fn=judge) -> None:
        self.judge = judge_fn

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        if model == "judge-model":
            return self.judge(prompt_text, schema_properties, model)
        return writer(prompt_text, schema_properties, model)


_VENDOR = re.compile(r"  model_vendor: .*\n(?:  base_url: .*\n)?")


def use_local_models(project: Path, server, model: str = "writer") -> None:
    """Send real runs to *server* through the vendor `llamafile` and its `base_url`."""
    path = project / WORKFLOW_FILE
    text = _VENDOR.sub(f"  model_vendor: llamafile     # an OpenAI-style server on this machine\n"
                       f"  base_url: {server.url}\n", path.read_text(encoding="utf-8"), count=1)
    path.write_text(re.sub(r"model_name: \S+", f"model_name: {model}", text, count=1), encoding="utf-8")


def use_endpoint(project: Path, server) -> None:
    """Send real runs to *server* through an `endpoints:` entry named `local` instead."""
    config = project / "agent_actions.yml"
    if "endpoints:" not in config.read_text(encoding="utf-8"):
        config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    path = project / WORKFLOW_FILE
    path.write_text(_VENDOR.sub("  model_vendor: local   # the endpoint in agent_actions.yml\n",
                                path.read_text(encoding="utf-8"), count=1), encoding="utf-8")


def edit_workflow(project: Path, old: str, new: str) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"  - {old.strip()}\n  + {new.strip()}")


def remove_line(project: Path, line: str) -> None:
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").replace(line + "\n", "", 1), encoding="utf-8")


def set_expect(project: Path, action: str, block: str) -> None:
    """Give *action* the ``expect:`` block *block*, replacing an older one."""
    from course_helpers.extra.nb07 import set_expect as _set

    _set(project, action, block)


def add_to_action(project: Path, action: str, yaml_lines: str) -> None:
    """Append keys (YAML at action indent) to *action*."""
    path = project / WORKFLOW_FILE
    head, _, body = path.read_text(encoding="utf-8").partition("\nactions:\n")
    parts = [p.strip("\n") for p in re.split(r"\n(?=  - name: )", body.strip("\n"))]
    parts = [p + "\n" + yaml_lines.strip("\n") if re.search(rf"- name: {action}\n", p + "\n") else p for p in parts]
    path.write_text(head + "\nactions:\n" + "\n\n".join(parts) + "\n", encoding="utf-8")


def add_action(project: Path, yaml_text: str) -> None:
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + yaml_text.strip("\n") + "\n",
                    encoding="utf-8")


def outcome(record: dict, rule: str, action: str = "draft_reply") -> dict:
    block = (record["content"].get(action) or {}).get("expect") or {}
    return next((o for o in block.get("outcomes", []) if o["id"] == rule), {})


def by_ticket(records: list[dict]) -> dict[str, dict]:
    return {r["content"]["source"]["id"]: r for r in records}


def free_tickets() -> list[str]:
    return sorted(t["id"] for t in _TICKETS if t["tier"] == "free")


CHECK_FILE = '''\
import re

from agent_actions import expectation_check


@expectation_check("max_sentence_words", params=("max",), required=("max",))
def max_sentence_words(value, params):
    """Fail when one sentence of the value has more than `max` words."""
    sentences = [s for s in re.split(r"(?<=[.!?])\\s+", str(value).strip()) if s]
    longest = max((len(s.split()) for s in sentences), default=0)
    if longest <= params["max"]:
        return True, ""
    return False, f"the longest sentence has {longest} words, more than {params['max']}"
'''

GOLDEN_TOOL = '''\
from agent_actions import udf_tool


@udf_tool()
def golden_check(data: dict) -> dict:
    """Compare classify's answer with the label a person wrote for the same ticket."""
    gold = data["seed"]["gold"][data["source"]["id"]]
    got = data["classify"]
    return {"category_ok": got["category"] == gold["category"],
            "urgency_ok": got["urgency"] == gold["urgency"]}
'''

FIX_PROMPT = """
{prompt Fix_Reply}
Write this reply again: {{ draft_reply.reply }}

It failed these checks:
{% for outcome in draft_reply.expect.outcomes if not outcome.passed %}
- {{ outcome.id }}: {{ outcome.detail }}
{% endfor %}
Category: {{ classify.category }} (urgency: {{ classify.urgency }})
What the customer needs: {{ summarize.summary }}
Plan: {{ source.tier }}
{end_prompt}
"""


def write_text(project: Path, relative: str, text: str) -> Path:
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def add_fix_prompt(project: Path) -> None:
    path = project / "prompt_store" / "triage.md"
    path.write_text(path.read_text(encoding="utf-8") + FIX_PROMPT, encoding="utf-8")


def copy_gold(project: Path) -> None:
    write_text(project, "seed_data/tickets_gold.json", (DATA / "tickets_gold.json").read_text(encoding="utf-8"))


def fix_diagram():
    nodes = [
        Node("draft", "draft_reply\n(LLM action)", "llm"),
        Node("judge", "llm_judge rule\n(another model)", "check"),
        Node("guard", "guard: overall_pass == false", "gate"),
        Node("fix", "fix_reply\n(LLM action)", "llm"),
        Node("skip", "skip: the record goes on unchanged", "data"),
    ]
    edges = [Edge("draft", "judge", "each reply"), Edge("judge", "guard", "verdict"),
             Edge("guard", "fix", "failed"), Edge("guard", "skip", "passed")]
    return flow(nodes, edges, title="A guarded fix action: only failed records pay for a fix",
                note="The fix prompt reads draft_reply.expect: the failed rules and their details.")
