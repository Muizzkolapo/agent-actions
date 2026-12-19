"""Helpers of notebook 14: copies of the ticket project with one change, stand-in models, diagrams."""

from __future__ import annotations

import re
from pathlib import Path

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.workspace import write_files

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

# The correct category of each ticket, found by its subject line in the prompt.
_GOLD = running_example.gold()
_BY_SUBJECT = {t["subject"]: t["id"] for t in running_example.tickets()}

# The stand-in voters. Each one is right on every ticket except its own three mistakes,
# and all three make the same two mistakes (a shared blind spot).
OWN_MISTAKES = {
    "voter-1": {"T-05": "technical", "T-09": "account", "T-21": "account"},
    "voter-2": {"T-08": "account", "T-13": "account", "T-20": "technical"},
    "voter-3": {"T-03": "billing", "T-15": "technical", "T-24": "account"},
}
SHARED_MISTAKES = {"T-16": "technical", "T-22": "technical"}
# The stand-in checker: another model, with one mistake of its own and not the voters' blind spot.
CHECKER_MISTAKES = {"T-07": "account"}


def ticket_of(prompt_text: str) -> str | None:
    """The ticket id whose subject line is in the prompt."""
    found = re.search(r"^Subject: (.*)$", prompt_text, flags=re.MULTILINE)
    return _BY_SUBJECT.get(found.group(1).strip()) if found else None


def stand_in(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """The answer of the stand-in model named *model*: voter-1, voter-2, voter-3 or checker.

    The checker agrees with a category that the prompt proposes ("Proposed category: X").
    Without one, it answers from the ticket, like the voters.
    """
    ticket = ticket_of(prompt_text)
    gold = _GOLD.get(ticket, {"category": "account", "urgency": "normal"})
    if model == "checker":
        proposed = re.search(r"^Proposed category: (\w+)", prompt_text, flags=re.MULTILINE)
        category = proposed.group(1) if proposed else CHECKER_MISTAKES.get(ticket, gold["category"])
    else:
        category = OWN_MISTAKES.get(model, {}).get(ticket) or SHARED_MISTAKES.get(ticket) or gold["category"]
    return {"category": category, "urgency": gold["urgency"]}


def edit_workflow(project: Path, old: str, new: str, quiet: bool = False) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if not quiet:
        for line in old.splitlines():
            print("  -", line)
        for line in new.splitlines():
            print("  +", line)


def use_local_models(project: Path, server) -> None:
    """Add the stand-in server as the endpoint `local` in agent_actions.yml."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")


# --- Section 1: the branches of a fan-in ---------------------------------------------

_SPLIT_TOOLS = '''\
from agent_actions import udf_tool


@udf_tool()
def split_sentences(data):
    """One record for each sentence of the body: a split."""
    body = data["source"]["body"].replace("?", ".").replace("!", ".")
    return [{"sentence": s.strip()} for s in body.split(".") if s.strip()]


@udf_tool()
def split_words(data):
    """One record for each word of the subject: another split of the same ticket."""
    return [{"word": w} for w in data["source"]["subject"].split()]


@udf_tool()
def tag_sentence(data):
    return {"line": "[" + data["classify"]["category"] + "] " + data["sentences"]["sentence"]}
'''

_SPLIT_ACTIONS = """\
  - name: sentences
    intent: "Split the body into sentences"
    kind: tool
    impl: split_sentences
    schema: {sentence: string}
    context_scope:
      observe: [source.body]

  - name: tag_sentence
    intent: "Put the category in front of each sentence"
    kind: tool
    impl: tag_sentence
    dependencies: [classify, sentences]
    schema: {line: string}
    context_scope:
      observe: [classify.category, sentences.sentence]
"""

_WORDS_ACTION = """\
  - name: subject_words
    intent: "Split the subject into words"
    kind: tool
    impl: split_words
    schema: {word: string}
    context_scope:
      observe: [source.subject]

"""


def pairing_case(root: Path, case: str) -> Path:
    """The data_flow project with one change to a branch, in *root*; prints the change.

    *case*: "filter" (a guard on summarize), "fail" (a scenario that fails summarize calls),
    "split" (a tool branch that splits each ticket).
    """
    project = running_example.stage("data_flow", root)
    if case == "filter":
        edit_workflow(project, "    schema: summary\n", "    schema: summary\n    guard:\n"
                      "      condition: 'source.tier != \"free\"'\n      on_false: filter\n")
    elif case == "fail":
        write_files(project, {"sandbox.yml": "seed: 7\nactions:\n  summarize:\n"
                              "    errors: {rate: 0.25, kinds: [rate_limit]}\n"})
        print("sandbox.yml:\n" + (project / "sandbox.yml").read_text())
    elif case == "split":
        write_files(project, {"tools/split.py": _SPLIT_TOOLS})
        text = (project / WORKFLOW_FILE).read_text(encoding="utf-8") + "\n" + _SPLIT_ACTIONS
        (project / WORKFLOW_FILE).write_text(text, encoding="utf-8")
        print("added to the workflow:\n" + _SPLIT_ACTIONS)
    else:
        raise ValueError(f"unknown case {case!r}")
    return project


def add_second_split(project: Path) -> None:
    """A second branch that splits the same tickets, also read by tag_sentence; prints the change."""
    edit_workflow(project, "  - name: tag_sentence\n", _WORDS_ACTION + "  - name: tag_sentence\n", quiet=True)
    print("added to the workflow:\n" + _WORDS_ACTION.rstrip())
    edit_workflow(project, "dependencies: [classify, sentences]", "dependencies: [classify, sentences, subject_words]")
    edit_workflow(project, "observe: [classify.category, sentences.sentence]",
                  "observe: [classify.category, sentences.sentence, subject_words.word]")


# --- Section 2: versions and the vote ------------------------------------------------

VOTE_SCHEMA = """\
name: vote
fields:
  - {id: category, type: string, required: true}
  - {id: urgency, type: string, required: true}
  - {id: agree, type: integer, required: true}
"""


def read_vote_in_draft(project: Path) -> None:
    """draft_reply reads the vote instead of classify: its dependencies, observe and prompt."""
    edit_workflow(project, "dependencies: [classify, summarize]", "dependencies: [vote, summarize]")
    edit_workflow(project, "observe: [classify.category, classify.urgency, summarize.summary, source.tier]",
                  "observe: [vote.category, vote.urgency, summarize.summary, source.tier]")
    prompts = project / "prompt_store" / "triage.md"
    old = "{{ classify.category }} (urgency: {{ classify.urgency }})"
    prompts.write_text(prompts.read_text(encoding="utf-8").replace(old, "{{ vote.category }} (urgency: {{ vote.urgency }})"),
                       encoding="utf-8")
    print("prompt_store/triage.md, Draft_Reply:\n  - " + old + "\n  + {{ vote.category }} (urgency: {{ vote.urgency }})")


def accuracy(answers: dict, gold: dict) -> tuple[int, list[str]]:
    """How many categories match the correct label, and the tickets that do not."""
    wrong = sorted(t for t in gold if answers.get(t) != gold[t]["category"])
    return len(gold) - len(wrong), wrong


# --- Section 4: blind verification -----------------------------------------------

_CONFIRM_TOOL = '''\
from agent_actions import udf_tool


@udf_tool()
def confirm(data):
    """The comparison is code: the vote and the checker agree, or a person reads the ticket."""
    voted = (data.get("vote") or {}).get("category")
    checked = (data.get("check_vote") or {}).get("category")
    return {"confirmed": voted == checked}
'''

_CHECKER = """\
  - name: check_vote
    intent: "Give the category again with another model, from the ticket alone"
    prompt: $triage.Classify          # the same question as the voters
    schema: classify
    model_vendor: local
    model_name: checker
    context_scope:
      observe: [source.subject, source.body]   # not vote.*, not classify_1..3

  - name: confirm
    intent: "Compare the vote with the checker's category"
    kind: tool
    impl: confirm
    dependencies: [vote, check_vote]
    schema: {confirmed: boolean}
    context_scope:
      observe: [vote.category, check_vote.category]
"""

_LEAKY_PROMPT = """
{prompt Check_Leaky}
Proposed category: {{ vote.category }}

Read this support ticket. Is the proposed category right? Give the category and the urgency.

Subject: {{ source.subject }}
Message: {{ source.body }}
{end_prompt}
"""


def add_checker(project: Path) -> None:
    """Add the blind checker and the comparison tool; print the YAML."""
    write_files(project, {"tools/confirm.py": _CONFIRM_TOOL})
    text = (project / WORKFLOW_FILE).read_text(encoding="utf-8").rstrip("\n") + "\n\n" + _CHECKER
    (project / WORKFLOW_FILE).write_text(text, encoding="utf-8")
    print("added to the workflow:\n" + _CHECKER)


def make_checker_leaky(project: Path) -> None:
    """The checker reads the vote's answer: it depends on vote and its prompt shows the category."""
    prompts = project / "prompt_store" / "triage.md"
    prompts.write_text(prompts.read_text(encoding="utf-8") + _LEAKY_PROMPT, encoding="utf-8")
    edit_workflow(project, "    prompt: $triage.Classify          # the same question as the voters\n",
                  "    dependencies: [vote]\n    prompt: $triage.Check_Leaky       # starts with: Proposed category: {{ vote.category }}\n")
    edit_workflow(project, "      observe: [source.subject, source.body]   # not vote.*, not classify_1..3",
                  "      observe: [source.subject, source.body, vote.category]")


# --- Diagrams --------------------------------------------------------------------------

def fan_in_diagram():
    nodes = [
        Node("in", "staging/tickets.json\n(24 records)", "data"),
        Node("c", "classify", "llm"),
        Node("s", "summarize", "llm"),
        Node("pair", "pair by source record\n(source_guid)", "gate"),
        Node("d", "draft_reply\n(one record per ticket)", "llm"),
    ]
    edges = [Edge("in", "c"), Edge("in", "s"), Edge("c", "pair", "branch 1"), Edge("s", "pair", "branch 2"),
             Edge("pair", "d", "one merged record")]
    return flow(nodes, edges, title="A fan-in: draft_reply depends on two branches",
                note="Records meet by their source record, never by their position in a file.")


def vote_diagram():
    nodes = [
        Node("in", "staging/tickets.json\n(24 records)", "data"),
        Node("c1", "classify_1\n(model voter-1)", "llm"),
        Node("c2", "classify_2\n(model voter-2)", "llm"),
        Node("c3", "classify_3\n(model voter-3)", "llm"),
        Node("v", "vote\n(tool: majority)", "tool"),
        Node("d", "draft_reply", "llm"),
        Node("s", "summarize", "llm"),
    ]
    edges = [Edge("in", "c1"), Edge("in", "c2"), Edge("in", "c3"), Edge("in", "s"),
             Edge("c1", "v"), Edge("c2", "v"), Edge("c3", "v"), Edge("v", "d"), Edge("s", "d")]
    return flow(nodes, edges, title="One versioned action, three instances, a vote in code",
                layers={"in": 0, "c1": 1, "c2": 1, "c3": 1, "s": 1, "v": 2, "d": 3},
                note="versions: range: [1, 3] makes classify_1, _2, _3; version_consumption: merge joins them for vote.")


def blind_diagram():
    nodes = [
        Node("in", "the ticket\n(subject, body)", "data"),
        Node("v", "vote.category\n(the answer under test)", "tool"),
        Node("k", "check_vote\n(model checker; sees only the ticket)", "llm"),
        Node("cmp", "confirm\n(tool: compare)", "check"),
        Node("p", "a person reads the tickets that disagree", "hitl"),
    ]
    edges = [Edge("in", "v"), Edge("in", "k"), Edge("v", "cmp"), Edge("k", "cmp"), Edge("cmp", "p", "disagree")]
    return flow(nodes, edges, title="Blind verification: the checker never sees the answer",
                layers={"in": 0, "v": 1, "k": 1, "cmp": 2, "p": 3},
                note="Only the comparison tool sees both answers. The checker cannot agree with what it never saw.")
