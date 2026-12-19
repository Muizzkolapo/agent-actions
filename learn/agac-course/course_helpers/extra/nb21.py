"""Helpers of notebook 21: a stand-in model whose answers follow the prompt, its tuner,
the edits that point the ticket project at it, and the diagrams.

The stand-in is not a real model. It reads words, as a very small model would, and the
prompt decides which words it uses. This makes the effect of a prompt visible and
repeatable offline. A real model behaves less neatly.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from course_helpers import store
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.running_example import gold
from course_helpers.shell import agac

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
PROMPT_FILE = "prompt_store/triage.md"

# The words the stand-in reads in a ticket.
_SPAM = ("prize", "cruise", "watches", "money", "trick", "click")
_BILLING = ("charge", "billed", "invoice", "refund", "card", "payment")
_BILLING_LARGE = ("cancel", "price", "discount", "upgrade")   # only the large model knows them
_TECHNICAL = ("crash", "sync", "slow", "error", "api", "export", "images", "search", "single sign-on")
_HIGH = ("crash", "two times", "never arrives", "nobody", "locked out", "declined", "500")
_LOW = ("prize", "watches", "money", "click", "love", "thanks", "how do i", "is there a way", "discount")

# The lines of a prompt that the stand-in understands.
HIGH_LINE = "A ticket that blocks the customer's work is high."
LOW_LINE = "Low urgency: praise, spam, and questions that do not block work."
SPAM_LINE = "A spam ticket always has urgency low."
CARELESS_LINE = "If you are not sure between technical and account, answer account."


def _ticket_text(prompt: str) -> str:
    found = re.findall(r"^(?:Subject|Message): (.*)$", prompt, flags=re.MULTILINE)
    return " ".join(found).lower()


def _category(text: str, prompt: str, model: str) -> str:
    if any(word in text for word in _SPAM):
        return "spam"
    billing = _BILLING + (() if model == "small" else _BILLING_LARGE)
    if any(word in text for word in billing):
        return "billing"
    if any(word in text for word in _TECHNICAL):
        return "account" if CARELESS_LINE.lower() in prompt else "technical"
    return "account"


def _urgency(text: str, prompt: str, category: str) -> str:
    if category == "spam" and SPAM_LINE.lower() in prompt:
        return "low"
    if HIGH_LINE.lower() in prompt and any(word in text for word in _HIGH):
        return "high"
    if "low urgency" in prompt and any(word in text for word in _LOW):
        return "low"
    return "normal"


def classify(prompt: str, model: str = "large") -> dict:
    """The stand-in's answer to a classify prompt."""
    text, lowered = _ticket_text(prompt), prompt.lower()
    category = _category(text, lowered, model)
    return {"category": category, "urgency": _urgency(text, lowered, category)}


def _template_of(tuner_prompt: str) -> str:
    return tuner_prompt.split("=== TEMPLATE ===\n", 1)[1].split("\n\n=== ", 1)[0]


def tune_rewrite(tuner_prompt: str, model: str) -> dict:
    """The stand-in tuner: it reads the failures that agac sends and adds rule lines.

    The careful tuner writes each rule's hint and, when records expected urgency low, a
    line that defines low. The careless tuner also turns one record's mistake into a
    rule for every record.
    """
    template = _template_of(tuner_prompt)
    failures = tuner_prompt.split("=== FAILURES ===", 1)[1]
    lines = re.findall(r"\(hint: (.*?)\)$", failures, flags=re.MULTILINE)
    if "urgency: low" in failures:
        lines.append(LOW_LINE)
    blocks = failures.split("\nRecord ")
    if model.startswith("careless") and any('"category": "technical"' in block and "Expected: category: account" in block
                                            for block in blocks):
        lines.append(CARELESS_LINE)
    new = [line for line in dict.fromkeys(lines) if line not in template]
    if not new:
        return {"prompt": template, "changes": "nothing to add"}
    return {"prompt": template.rstrip("\n") + "\n" + "\n".join(new), "changes": f"added {len(new)} line(s)"}


def grade(judge_prompt: str) -> dict:
    """The stand-in grader: the value passes when the rule names it ("... low, normal or high.")."""
    rule = judge_prompt.split("## Rule\n", 1)[1].split("\n", 1)[0]
    value = judge_prompt.split("## Value under test\n", 1)[1].split("\n", 1)[0].strip()
    allowed = re.findall(r"\b(low|normal|high)\b", rule)
    return {"passed": value in allowed, "reason": f"the value is {value!r}"}


def answer(prompt: str, schema_properties: dict, model: str) -> dict:
    """What the local server answers: a verdict for a judge, a rewrite for the tuner, else a classify answer."""
    if "Judge whether the value below satisfies the rule" in prompt:
        return grade(prompt)
    if "changes" in schema_properties:
        return tune_rewrite(prompt, model)
    return classify(prompt, model)


def use_stand_in(project: Path, server, model: str = "large", quiet: bool = False) -> None:
    """Point the ticket project at the local server, and print each changed line."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    edit(project, "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here",
         "  model_vendor: local   # the endpoint named in agent_actions.yml", quiet=True)
    edit(project, "  model_name: mock", f"  model_name: {model}", quiet=True)
    if not quiet:
        print("agent_actions.yml, added:\n" + server.endpoint_yaml().replace(server.url, "http://127.0.0.1:<port>/v1"))
        print(f"triage.yml, defaults: model_vendor: local, model_name: {model}")


def edit(project: Path, old: str, new: str, file: str = WORKFLOW_FILE, quiet: bool = False) -> None:
    """Replace *old* by *new* in a project file, and print the change."""
    path = project / file
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{file} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if not quiet:
        for line in old.splitlines():
            print("  -", line)
        for line in new.splitlines():
            print("  +", line)


def write_gold(project: Path) -> Path:
    path = project / "gold.json"
    path.write_text(json.dumps(gold(), indent=1) + "\n", encoding="utf-8")
    return path


def chance_no_failure(records: int, failing: int, sample: int) -> float:
    """The chance that a random sample of *sample* records holds no failing record."""
    return math.comb(records - failing, sample) / math.comb(records, sample)


def failure_block(tuner_prompt: str) -> str:
    """The FAILURES part of a tuner prompt, as agac sent it."""
    block = tuner_prompt.split("=== FAILURES ===", 1)[1].split("\n\n=== ", 1)[0]
    # The endpoint request wraps the prompt in markers; they are not part of the tuner prompt.
    return "=== FAILURES ===" + block.split(" :<|end_of_user_instruction|>", 1)[0]


def tuning_diagram():
    nodes = [
        Node("sample", "sample:\n3 failed records", "data"),
        Node("score", "score the best\nprompt on sample", "check"),
        Node("hold", "5 held-back\nrecords", "data"),
        Node("tuner", "tuner writes\na new prompt", "llm"),
        Node("decide", "current vs best\non held-back\nrecords", "gate"),
        Node("prop", "proposal;\n--accept writes it", "good"),
    ]
    edges = [Edge("sample", "score"), Edge("score", "tuner", "failures"),
             Edge("tuner", "score", "next round", dashed=True), Edge("score", "decide"),
             Edge("hold", "decide"), Edge("decide", "prop", "if better")]
    return flow(nodes, edges, title="agac tune: learn on the sample, decide on held-back records",
                layers={"sample": 0, "score": 1, "hold": 2, "tuner": 2, "decide": 3, "prop": 4},
                note="Each scoring run answers in a copy of the store. prompt_store/ changes only with --accept.")


def answers(project: Path, action: str = "classify", sandbox: bool = False) -> dict:
    """{ticket: (category, urgency)} of the stored answers of *action*."""
    category = store.answers(project, action, "category", sandbox=sandbox)
    urgency = store.answers(project, action, "urgency", sandbox=sandbox)
    return {ticket: (category[ticket], urgency[ticket]) for ticket in category}


def correct(pairs: dict) -> tuple[int, int]:
    """(categories right, urgencies right) of {ticket: (category, urgency)} against the labels."""
    labels = gold()
    return (sum(pairs[t][0] == labels[t]["category"] for t in labels),
            sum(pairs[t][1] == labels[t]["urgency"] for t in labels))


def rule_passed(project: Path, sandbox: bool = False) -> dict:
    """{action: records that passed every rule}, from `agac expect report --json`."""
    flag = ["--sandbox"] if sandbox else []
    report = json.loads(agac("expect", "report", "-w", "triage", "--json", *flag, cwd=project,
                             show=False, expect=0).out)
    return {a["action"]: a["records_passed"] for a in report["actions"]}


def proposal(project: Path, sandbox: bool = False) -> dict:
    """The proposal.json the last tuning of classify wrote."""
    io = project / "agent_workflow/triage/agent_io"
    folder = (io / "sandbox" if sandbox else io) / "tune/classify"
    return json.loads((folder / "proposal.json").read_text(encoding="utf-8"))


def judge_error(project: Path) -> str:
    """The reason a judge call failed, from the run's events.json."""
    events = (project / "agent_workflow/triage/agent_io/logs/events.json").read_text(encoding="utf-8")
    found = re.search(r"endpoint '\w+' runs with structured output only[^\"\\]*", events)
    return found.group(0) if found else "(no endpoint error in events.json)"
