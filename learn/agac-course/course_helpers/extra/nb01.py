"""Helpers of notebook 01: a fake paid model, its stand-in server answer, and two diagrams."""

from __future__ import annotations

import re

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.stub_model import StubError

ALLOWED = ("billing", "technical", "account", "spam")

_WORDS = [
    ("spam", ("prize", "cruise", "watches", "money", "trick", "click")),
    ("billing", ("charge", "billed", "invoice", "refund", "card", "cancel", "price", "discount", "upgrade")),
    ("technical", ("crash", "sync", "slow", "error", "api", "export", "images", "search")),
]


def label_for(text: str) -> str:
    """A category from words in a ticket's text.

    Like a real model, it does not always keep to the four allowed answers: it answers
    "refund" or "Billing" for some tickets instead of "billing".
    """
    text = text.lower()
    if "refund" in text:
        return "refund"                    # not one of the four allowed answers
    if "invoice" in text:
        return "Billing"                   # the right idea, the wrong spelling
    for label, words in _WORDS:
        if any(word in text for word in words):
            return label
    return "account"


class RateLimitError(Exception):
    """What a provider raises when you send too many requests in a short time."""


class PaidModel:
    """A stand-in for a paid model API. It counts what you pay for.

    The first time it is used, request number *fail_at* raises RateLimitError, as a real
    provider does under load. After that the limit has reset and every request works.
    """

    def __init__(self, fail_at: int | None = 13) -> None:
        self.fail_at = fail_at
        self.requests = 0       # every request sent
        self.answers = 0        # requests that returned an answer: the ones you pay for

    def __call__(self, ticket: dict) -> str:
        self.requests += 1
        if self.requests == self.fail_at:
            self.fail_at = None
            raise RateLimitError(f"429 Too Many Requests (request {self.requests}, ticket {ticket['id']})")
        self.answers += 1
        return label_for(ticket["subject"] + " " + ticket["body"])


def stub_answer(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """The same fake model, behind the local model server that agac calls.

    It reads the Subject and Message lines of agac's prompt, so its category is the one
    the plain script got for the same ticket. The urgency is always "normal".
    """
    found = re.findall(r"^(?:Subject|Message): (.*)$", prompt_text, flags=re.MULTILINE)
    return {"category": label_for(" ".join(found)), "urgency": "normal"}


def script_diagram():
    nodes = [
        Node("in", "tickets.json\n(24 tickets)", "data"),
        Node("loop", "for each ticket:\nask the model", "step"),
        Node("mem", "answers in a Python list\n(memory only)", "bad"),
        Node("out", "results.json\nwritten at the end", "data"),
    ]
    edges = [Edge("in", "loop"), Edge("loop", "mem", "append"), Edge("mem", "out", "only if no error")]
    return flow(nodes, edges, title="Before: the plain script",
                note="A crash before the last line loses every answer in the list.")


def agac_diagram():
    nodes = [
        Node("in", "staging/tickets.json\n(24 records)", "data"),
        Node("act", "classify\n(one LLM action)", "llm"),
        Node("chk", "schema check:\n4 allowed categories", "check"),
        Node("store", "store: each answer kept\nwhen it arrives", "store"),
        Node("retry", "agac retry:\nonly the failed records", "good"),
    ]
    edges = [Edge("in", "act"), Edge("act", "chk", "each answer"), Edge("chk", "store", "pass or fail"),
             Edge("store", "retry", "failed ones"), Edge("retry", "act", "asked again", dashed=True)]
    return flow(nodes, edges, title="After: the same job as an agac workflow",
                note="Each answer is checked and kept when it arrives; a failure costs only its own record.")


def use_local_model(project, server, model: str = "fake-model") -> None:
    """Point the workflow at *server* instead of the sandbox mock, and print each changed line."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    workflow = project / "agent_workflow" / "triage" / "agent_config" / "triage.yml"
    old = workflow.read_text(encoding="utf-8")
    new_lines = []
    for line in old.splitlines():
        if line.strip().startswith("model_vendor:"):
            line = "  model_vendor: local          # the endpoint named in agent_actions.yml"
        elif line.strip().startswith("model_name:"):
            line = f"  model_name: {model}"
        new_lines.append(line)
    workflow.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    print("agent_actions.yml, added:\n" + server.endpoint_yaml().replace(server.url, "http://127.0.0.1:<port>/v1"))
    print("triage.yml, changed:")
    for before, after in zip(old.splitlines(), new_lines):
        if before != after:
            print(f"  - {before.strip()}\n  + {after.strip()}")


class QuotaStopOnce:
    """The fake model behind the local server, with one provider stop.

    The first request for the ticket whose subject is *subject* (T-13) gets HTTP 402 with the
    code ``insufficient_quota``: what a provider answers when the account's money is used up.
    Every other request, and that ticket's next request, gets ``stub_answer``.
    """

    def __init__(self, subject: str = "Refund for unused seats") -> None:
        self.subject, self.stopped = subject, False

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        if self.subject in prompt_text and not self.stopped:
            self.stopped = True
            raise StubError(402, "You exceeded your current quota.", code="insufficient_quota")
        return stub_answer(prompt_text, schema_properties, model)
