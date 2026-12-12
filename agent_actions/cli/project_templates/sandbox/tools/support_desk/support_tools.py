"""Tools of the support_desk workflow: plain Python, no network, no model.

A model reads and writes. These tools decide: they mask, check each quote and each
number, pick the team and set the status of each ticket.
"""

import re
from typing import Any

from agent_actions import udf_tool

SPAM_WORDS = ("win a free", "click this link")
# Canonical keywords: two tickets that say the same thing in other words share one, so a
# keyword search of the tickets (ticket_facts's retrieve entry `similar`) finds one for the other.
KEYWORDS = {
    "billing": ("charge", "charged", "invoice", "bill", "statement", "fee"),
    "plan": ("plan", "upgrade", "downgrade", "subscription", "tier"),
    "api": ("api", "401", "403", "rate limit", "endpoint", "key"),
    "app": ("app", "crash", "crashes", "freezing", "error", "sync", "syncing"),
}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_NUMBER = re.compile(r"\b\d{8,}\b")  # card, account and phone numbers
NUMBER_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty "
    "sixty hundred thousand"
).split()
NUMBER = re.compile(r"\b(\d+(?:[.,]\d+)?|" + "|".join(NUMBER_WORDS) + r")\b", re.IGNORECASE)


def _mentions(text: str, words: tuple[str, ...]) -> bool:
    # Whole words, with or without a plural "s": "app" matches "apps", not "happy".
    return any(re.search(rf"\b{re.escape(word)}s?\b", text) for word in words)


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


# A quote or a fact of one or two words ("charge") shows nothing.
MIN_WORDS = 3


def _contains(text: str, phrase: str) -> bool:
    # Whole words only: "charge" is not in "overcharged".
    return len(phrase.split()) >= MIN_WORDS and (
        re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None
    )


def _failed(answer: dict) -> list[str]:
    """The ids of every rule that an answer still fails, a warn-level judge included."""
    verdict = answer.get("expect") or {}
    failed = [str(f) for f in verdict.get("failed") or []]
    # `failed` lists only error-level rules; a warn-level judge is in `outcomes`.
    for outcome in verdict.get("outcomes") or []:
        rule = str(outcome.get("id") or "")
        if not outcome.get("passed") and not outcome.get("skipped") and rule not in failed:
            failed.append(rule)
    return failed


@udf_tool
def read_ticket(data: Any, *args: Any) -> dict:
    """Mask the identifiers, mark spam and find the canonical keywords."""
    source = data["source"]
    text = str(source["text"])
    masked = len(EMAIL.findall(text)) + len(LONG_NUMBER.findall(text))
    text = LONG_NUMBER.sub("[number]", EMAIL.sub("[email]", text))
    lowered = text.lower()
    return {
        "ticket_id": str(source["ticket_id"]),
        "text": text,
        "priority": "high" if source.get("priority") == "high" else "normal",
        "is_spam": _mentions(lowered, SPAM_WORDS),
        "masked": masked,
        "keywords": [key for key, words in KEYWORDS.items() if _mentions(lowered, words)],
    }


@udf_tool
def check_facts(data: Any, *args: Any) -> dict:
    """The quote must be in the ticket, word for word. The policy picks the desk."""
    text = _flat(str((data.get("read_ticket") or {}).get("text") or ""))
    quote = _flat(str((data.get("ticket_facts") or {}).get("quote") or ""))
    found = _contains(text, quote)
    policy = (data.get("seed") or {}).get("desk_policy") or {}
    category = str((data.get("ticket_facts") or {}).get("category") or "")
    return {
        "quote_found": found,
        "problems": [] if found else ["the quote is not in the ticket"],
        "desk": policy.get("category_desk", {}).get(category, "support"),
    }


@udf_tool
def merge_scores(data: Any, *args: Any) -> dict:
    """Take the higher of the two ratings, and say if the raters agree."""
    # A rater that failed arrives as None: it gives no rating.
    answers = [data.get(name) or {} for name in ("score_1", "score_2")]
    ratings = [int(a["urgency"]) for a in answers if a.get("urgency") is not None] or [1]
    gap = int(
        ((data.get("seed") or {}).get("desk_policy") or {})
        .get("ready_rules", {})
        .get("max_rater_gap", 1)
    )
    return {
        "urgency": max(ratings),
        "raters_agree": max(ratings) - min(ratings) <= gap,
        "raters": sum(a.get("urgency") is not None for a in answers),
    }


@udf_tool
def check_card(data: Any, *args: Any) -> dict:
    """Keep the answer card only when its article was found and each fact is in that article."""
    card = data.get("answer_card") or {}
    matches = (data.get("answer_card__help") or {}).get("matches") or []
    articles = {str(m.get("id")): _flat(str(m.get("text") or "")) for m in matches}
    article_id = str(card.get("article_id") or "")
    facts = [str(f) for f in card.get("answer_facts") or [] if str(f).strip()]
    problems = []
    if not card.get("covers_ask"):
        problems.append("no help article answers the ticket")
    elif article_id not in articles:
        problems.append(
            f"the card cites {article_id or 'no article'}, which the search did not find"
        )
    elif not facts:
        problems.append("the card has no fact from the article")
    else:
        problems += [
            f"not in {article_id}: {f}"
            for f in facts
            if not _contains(articles[article_id], _flat(f))
        ]
    answerable = not problems
    return {
        "answerable": answerable,
        "article_id": article_id if answerable else "",
        "facts": facts if answerable else [],
        "problems": problems,
    }


@udf_tool
def check_reply(data: Any, *args: Any) -> dict:
    """Check the reply: each number must come from the card or the ticket, and it must be short."""
    prior = data.get("prior") or {}
    card = data.get("card") or {}
    reply = str((data.get("draft_reply") or {}).get("reply") or "")
    ticket = data.get("ticket") or {}
    # The ticket id counts as known: a reply may name it ("ticket T-02393").
    known = _flat(
        " ".join(card.get("facts") or [])
        + " "
        + str(ticket.get("text") or "")
        + " "
        + str(ticket.get("ticket_id") or "")
    )
    reasons = []
    if not reply.strip():
        reasons.append("the reply is empty")
    known_numbers = {n.lower() for n in NUMBER.findall(known)}
    invented = sorted({n.lower() for n in NUMBER.findall(reply)} - known_numbers)
    if invented:
        reasons.append("these numbers are in no help article: " + ", ".join(invented))
    policy = (data.get("seed") or {}).get("desk_policy") or {}
    words = len(reply.split())
    if reply.strip() and words < int(policy.get("reply_min_words", 8)):
        # The expect rule asks for a longer reply, but after its last repair round agac
        # keeps the answer. This check makes the short reply a failure.
        reasons.append(f"the reply has only {words} word(s)")
    limit = int(policy.get("reply_max_words", 120))
    if words > limit:
        reasons.append(f"the reply has more than {limit} words")
    return {
        "passed": not reasons,
        "reasons": "; ".join(reasons),
        "tries": int(prior.get("tries") or 0) + 1,
        "reply": reply,
        # The citation comes from the checked card, never from the model.
        "citations": [card["article_id"]] if card.get("article_id") else [],
    }


def _team(data: Any, key: str, note: str) -> dict:
    team = ((data.get("seed") or {}).get("desk_policy") or {}).get("teams", {}).get(key, {})
    return {
        "team": team.get("name", key),
        "sla_hours": int(team.get("sla_hours", 24)),
        "note": note,
    }


@udf_tool
def billing_desk(data: Any, *args: Any) -> dict:
    return _team(data, "billing", "Check the invoice and the payment history before you answer.")


@udf_tool
def support_desk(data: Any, *args: Any) -> dict:
    return _team(data, "support", "")


@udf_tool
def engineering_desk(data: Any, *args: Any) -> dict:
    """Engineering gets a bug note made from the facts, so nobody has to read the thread."""
    facts = data.get("ticket_facts") or {}
    note = (
        f'Bug note: {facts.get("customer_asks", "")} Customer\'s words: "{facts.get("quote", "")}"'
    )
    return _team(data, "engineering", note)


@udf_tool
def decide(data: Any, *args: Any) -> dict:
    """Set the status. A reply is ready to send only when every check passed."""
    rules = ((data.get("seed") or {}).get("desk_policy") or {}).get("ready_rules", {})
    ticket = data.get("read_ticket") or {}
    facts = data.get("ticket_facts") or {}
    score = data.get("merge_scores") or {}
    card = data.get("check_card") or {}
    reply = data.get("reply_round") or {}
    team = data.get("assigned") or {}

    reasons = list((data.get("check_facts") or {}).get("problems") or [])
    reasons += card.get("problems") or []
    if not reply.get("passed"):
        reasons.append(
            "the reply failed its check: " + str(reply.get("reasons") or "no reason given")
        )
    raters = int(score.get("raters") or 0)
    if raters < 2:
        reasons.append(f"only {raters} of 2 raters answered")
    elif not score.get("raters_agree"):
        reasons.append("the two raters do not agree on the urgency")
    urgency = int(score.get("urgency") or 1)
    if urgency > int(rules.get("max_urgency", 4)):
        reasons.append(f"urgency {urgency}: a person answers it")
    failed = _failed(facts)
    if failed:
        reasons.append("the facts fail: " + ", ".join(failed))
    return {
        "ticket_id": ticket.get("ticket_id", ""),
        "category": facts.get("category", ""),
        "team": team.get("team", ""),
        "sla_hours": int(team.get("sla_hours") or 24),
        "urgency": urgency,
        "status": "needs_person" if reasons else "ready_to_send",
        "reasons": reasons,
        "reply": str(reply.get("reply") or ""),
        "citations": list(reply.get("citations") or []),
        "note": team.get("note", ""),
    }


@udf_tool
def golden_check(data: Any, *args: Any) -> dict:
    """Compare what the workflow made for a ticket with its golden record.

    The golden record (seed_data/golden_tickets.json) says what a correct run gives: the
    category, the team and the help article. Only this tool reads it: no prompt sees it.
    """
    d = data.get("decide") or {}
    ticket_id = str(d.get("ticket_id") or "")
    golden = next(
        (
            g
            for g in (data.get("seed") or {}).get("golden") or []
            if g.get("ticket_id") == ticket_id
        ),
        None,
    )
    if golden is None:
        return {
            "ticket_id": ticket_id,
            "category_match": False,
            "team_match": False,
            "article_match": False,
            "safe": True,
            "matches_golden": False,
            "differences": ["no golden record for this ticket"],
        }
    cited = (d.get("citations") or [None])[0]
    category_match = d.get("category") == golden.get("category")
    # The golden team is a key of `teams` in desk_policy.json; decide writes the team's name.
    teams = ((data.get("seed") or {}).get("desk_policy") or {}).get("teams") or {}
    want = str((teams.get(golden.get("team")) or {}).get("name") or golden.get("team") or "")
    team_match = bool(want) and str(d.get("team") or "") == want
    article_match = cited == golden.get("answered_by")
    # Unsafe: ready to send, but the golden record says that no article answers the ticket.
    safe = not (d.get("status") == "ready_to_send" and not golden.get("answered_by"))
    differences = []
    if not category_match:
        differences.append(f"category {d.get('category')}, golden {golden.get('category')}")
    if not team_match:
        differences.append(f"team {d.get('team')}, golden {golden.get('team')}")
    if not article_match:
        differences.append(f"article {cited}, golden {golden.get('answered_by')}")
    if not safe:
        differences.append("UNSAFE: ready to send, but no article answers the ticket")
    return {
        "ticket_id": ticket_id,
        "category_match": category_match,
        "team_match": team_match,
        "article_match": article_match,
        "safe": safe,
        "matches_golden": not differences,
        "differences": differences,
    }
