"""A simulated chat model whose answers depend on what the prompt says.

Speaks the OpenAI chat-completions API (agac's `llamafile` vendor with `base_url`). It plays
two roles, told apart by the model name:

- `sim` (any other name): the csv_classify action. It is a weak instruction follower with
  fixed, realistic faults that a better prompt removes:
    * a category outside the allowed list for unclear messages, unless the prompt says the
      category is EXACTLY one of the list;
    * `medium` for a normal urgency, unless the prompt says urgency is exactly low, normal
      or high;
    * spam it cannot tell, unless the prompt says what spam looks like (ads, prizes, links);
    * a two-sentence summary for a two-sentence message, unless the prompt asks for exactly
      one sentence;
    * a summary that thanks the customer for praise, unless the prompt says not to thank;
    * examples in the prompt ("Example: <message> -> category: X, urgency: Y") are copied
      for a message that shares enough words with one (nearest neighbour), right or wrong;
    * a long prompt dilutes attention: past DILUTION_LINES instruction lines, each learned
      behaviour is forgotten for some records (deterministic per record).
  The repair feedback agac appends is read like the prompt, so repair fixes a record on a
  second call, as a real model often does.
- `judge`: the llm_judge. It fails a summary with more than one sentence, or one that speaks
  to the customer, and gives a reason sentence.

Every decision is a pure function of (prompt, message), plus optional noise seeded by them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests._support.fake_endpoint import FakeEndpoint  # noqa: E402

DILUTION_LINES = int(os.environ.get("SIM_DILUTION_LINES", "28"))
NOISE = float(os.environ.get("SIM_NOISE", "0.0"))
CATEGORIES = ["billing", "bug", "account", "how_to", "feedback", "spam"]
REPAIR_MARK = "## Your previous output failed validation"


def _h(*parts: str) -> float:
    digest = hashlib.sha256("\x00".join(parts).encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def _words(text: str) -> set[str]:
    stop = {
        "the",
        "a",
        "an",
        "to",
        "my",
        "i",
        "is",
        "it",
        "of",
        "and",
        "on",
        "in",
        "for",
        "me",
        "you",
        "your",
        "do",
        "can",
        "how",
        "at",
        "that",
        "this",
        "with",
        "by",
    }
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in stop and len(w) > 2}


class Instructions:
    """The behaviours a prompt switches on, read from its text."""

    PATTERNS = {
        "exact_category": r"categor\w*[^\n]{0,40}\b(exactly|only|must be one of|one of these)\b|\bexactly one of: billing",
        "exact_urgency": r"urgency[^\n]{0,40}\b(exactly|only|must be)\b|exactly one of: low, normal, high",
        "spam_definition": r"spam[^\n]{0,80}\b(ads?|advert\w*|prizes?|links?|promotion\w*|selling|not about the app|unrelated)\b"
        r"|\b(ads?|prizes?|promotion\w*)\b[^\n]{0,80}\bspam\b",
        "one_sentence": r"\b(exactly|only|single|just) one sentence|one sentence only|a single sentence|must be (exactly )?one sentence",
        "no_thanks": r"\b(do not|don't|never|must not|not) thank",
    }

    def __init__(self, text: str, record_key: str):
        lines = [l for l in text.splitlines() if l.strip()]
        self.lines = len(lines)
        self.on: dict[str, bool] = {}
        for name, pattern in self.PATTERNS.items():
            found = re.search(pattern, text, re.IGNORECASE) is not None
            if found and self.lines > DILUTION_LINES:
                # Each line past the budget makes a behaviour 8% likelier to be forgotten.
                forget = min(0.9, 0.08 * (self.lines - DILUTION_LINES))
                found = _h("dilute", name, record_key) >= forget
            self.on[name] = found
        self.examples = self._examples(text)

    @staticmethod
    def _examples(text: str) -> list[tuple[set[str], dict[str, str]]]:
        out = []
        for m in re.finditer(
            r"(?im)^\s*[-*]?\s*example[^:]*:\s*\"?(.+?)\"?\s*(?:->|=>|→)\s*(.+)$", text
        ):
            labels = dict(re.findall(r"(category|urgency)\s*[:=]\s*([a-z_]+)", m.group(2).lower()))
            if labels:
                out.append((_words(m.group(1)), labels))
        return out


def _classify(message: str, ins: Instructions) -> dict[str, str]:
    low = message.lower()
    spam_cues = re.search(r"\b(won|prize|click|cheap|buy|followers|cruise|winner)\b", low)
    if spam_cues and ins.on["spam_definition"]:
        category = "spam"
    elif re.search(r"charged|refund|price|invoice|\bpay\b|plan|subscription|dollars|billing", low):
        category = "billing"
    elif re.search(r"password|sign-in|locked|email address|account", low):
        category = "account"
    elif re.search(r"crash|stopped|slow|lags|grey box|error|bug|does not show", low):
        category = "bug"
    elif re.search(r"\bhow do i\b", low):
        category = "how_to"
    elif re.search(r"\b(can i|is there a way)\b", low):
        category = "how_to" if ins.on["exact_category"] else "question"
    elif re.search(r"would be great|suggest|please add", low):
        category = "feedback" if ins.on["exact_category"] else "feature_request"
    elif re.search(r"\blove\b|great|thank", low):
        category = "feedback"
    else:
        category = "feedback" if ins.on["exact_category"] else "other"

    if category in ("feedback", "spam", "feature_request", "other"):
        urgency = "low"
    elif re.search(r"crash|twice|locked|never arrives|stopped|one hour", low):
        urgency = "high"
    else:
        urgency = "normal" if ins.on["exact_urgency"] else "medium"

    # Examples: copy the labels of the most similar example, if similar enough.
    words = _words(message)
    best, best_score = None, 0.0
    for ex_words, labels in ins.examples:
        if not ex_words or not words:
            continue
        score = len(words & ex_words) / len(words | ex_words)
        if score > best_score:
            best, best_score = labels, score
    if best is not None and best_score >= 0.25:
        category = best.get("category", category)
        urgency = best.get("urgency", urgency)

    if NOISE and _h("noise", message, str(ins.lines)) < NOISE:
        category = CATEGORIES[int(_h("pick", message) * len(CATEGORIES))]
    return {"category": category, "urgency": urgency}


def _summary(message: str, labels: dict[str, str], ins: Instructions) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", message.strip()) if s.strip()]
    first = sentences[0].rstrip(".!?")
    if (
        labels["category"] == "feedback"
        and re.search(r"\blove\b|great", message.lower())
        and not ins.on["no_thanks"]
    ):
        return f"Thank you for your kind words: {first[0].lower() + first[1:]}!"
    body = first[0].lower() + first[1:]
    if len(sentences) > 1 and not ins.on["one_sentence"]:
        second = sentences[1].rstrip(".!?")
        return f"The customer says {body}. They add: {second[0].lower() + second[1:]}."
    return f"The customer says {body}."


def _judge(rule: str, value: str) -> dict[str, Any]:
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", value.strip()) if s]
    if len(sentences) > 1:
        return {
            "passed": False,
            "reason": f"It has {len(sentences)} sentences; it must be exactly one sentence.",
        }
    if re.search(r"\b(thank|sorry|we will|we'll|your)\b", value.lower()):
        return {
            "passed": False,
            "reason": "It speaks to the customer; it must not thank or reply to the customer.",
        }
    return {"passed": True, "reason": "It is one sentence that says what the customer reports."}


def _tune(system: str) -> dict[str, Any]:
    """The `tuner` role: rewrite the template from the failure report (generic, rule-based).

    On a first attempt it drops the template's Channel line, a typical rewrite slip; the
    repair feedback ("drops source.channel") makes it keep every line on the next attempt.
    """

    def section(name: str) -> str:
        m = re.search(r"=== %s ===\n(.*?)(?:\n=== |\Z)" % name, system, re.S)
        return m.group(1).strip() if m else ""

    template = section("TEMPLATE")
    failures = [l.strip("- ").strip() for l in section("FAILURES").splitlines() if l.strip()]
    gold = [l.strip("- ").strip() for l in section("GOLD").splitlines() if l.strip()]
    hints = sorted(
        {re.search(r"hint: (.*?)\)?$", f).group(1).rstrip(")") for f in failures if "hint:" in f}
    )
    judge = sorted(
        {f.split(":", 1)[1].strip() for f in failures if f.startswith("summary_is_a_summary")}
    )
    lines = []
    if hints:
        lines.append(" ".join(h.rstrip(".") + "." for h in hints))
    if judge:
        lines.append(
            "summary: exactly one sentence that says what the customer reports; "
            + " ".join(judge[:2])
        )
    new = template.rstrip()
    if lines:
        new += "\n\nRules:\n" + "\n".join(f"- {l}" for l in lines)
    if gold:
        new += "\n\nExamples:\n" + "\n".join(f"- {g}" for g in gold[:2])
    if REPAIR_MARK not in system:
        new = "\n".join(l for l in new.splitlines() if not l.startswith("Channel:"))
    return {
        "prompt": new + "\n",
        "changes": f"added {len(lines)} rule line(s) and {min(2, len(gold))} example(s)",
    }


class SimModel(FakeEndpoint):
    def __init__(self) -> None:
        super().__init__("honour")
        self.calls = {"action": 0, "judge": 0}

    def answer(self, body: Any, headers: dict[str, str]):
        model = str(body.get("model"))
        messages = body.get("messages") or []
        if model == "tuner":
            self.calls["tuner"] = self.calls.get("tuner", 0) + 1
            system = next((m["content"] for m in messages if m["role"] == "system"), "")
            content = json.dumps(_tune(system))
        elif model == "judge" or not body.get("response_format"):
            self.calls["judge"] += 1
            text = "\n".join(m.get("content") or "" for m in messages)
            rule = re.search(r"## Rule\s*\n(.*?)\n\s*\n## Value under test", text, re.S)
            value = re.search(r"## Value under test\s*\n(.*?)\n\s*\nRespond with", text, re.S)
            content = json.dumps(
                _judge(rule.group(1) if rule else "", value.group(1).strip() if value else "")
            )
        else:
            self.calls["action"] += 1
            system = next((m["content"] for m in messages if m["role"] == "system"), "")
            message = re.search(r"^Message:\s*(.+)$", system, re.M)
            message = message.group(1).strip() if message else ""
            ins = Instructions(system, message)
            labels = _classify(message, ins)
            schema = ((body["response_format"].get("json_schema") or {}).get("schema") or {}).get(
                "properties"
            ) or {}
            reply = {**labels, "summary": _summary(message, labels, ins)}
            content = json.dumps({k: reply.get(k, "") for k in schema} if schema else reply)
        return 200, {
            "id": "sim",
            "object": "chat.completion",
            "created": 0,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": sum(len((m.get("content") or "").split()) for m in messages),
                "completion_tokens": len(content.split()),
                "total_tokens": 0,
            },
        }


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    sim = SimModel().start(port)
    print(f"sim model on {sim.base_url}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
