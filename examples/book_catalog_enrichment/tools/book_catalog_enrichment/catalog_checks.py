"""The tools of book_catalog_enrichment: plain Python, no network, no model.

check_class keeps the class when its quote is in the description. find_similar searches
the catalog. assemble_entry joins the two branches and sets the status. golden_check
compares the class with the class that a library gave the book.
"""

import re
from typing import Any

from agent_actions import udf_tool

MAX_CANDIDATES = 5
MIN_QUOTE_WORDS = 3
# Words that say nothing about a subject.
COMMON = {
    "about",
    "after",
    "and",
    "are",
    "for",
    "from",
    "her",
    "his",
    "history",
    "its",
    "not",
    "one",
    "the",
    "their",
    "there",
    "these",
    "this",
    "that",
    "two",
    "was",
    "who",
    "with",
}


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark and dash, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("”", '"').replace("“", '"')
    text = text.replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", text).strip().strip(".\"'")


def _contains(description: str, phrase: str) -> bool:
    # Whole words only: the topic "art" is not in "started".
    return (
        bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", description) is not None
    )


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in COMMON}


@udf_tool()
def check_class(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the class only when its quote is in the description; keep the topics that are."""
    description = _flat(str((data.get("source") or {}).get("description") or ""))
    answer = data.get("classify_book") or {}
    classes = ((data.get("seed") or {}).get("lcc") or {}).get("classes") or {}
    letter = str(answer.get("lcc_class") or "")
    evidence = _flat(str(answer.get("evidence") or ""))

    topics, dropped = [], []
    for topic in answer.get("topics") or []:
        (topics if _contains(description, _flat(str(topic))) else dropped).append(str(topic))
    return {
        "lcc_class": letter,
        "class_name": str(classes.get(letter) or ""),
        # A quote of one or two words ("the book") shows nothing.
        "evidence_found": len(evidence.split()) >= MIN_QUOTE_WORDS
        and _contains(description, evidence),
        "topics": topics,
        "dropped_topics": dropped,
    }


@udf_tool()
def find_similar(data: dict[str, Any]) -> dict[str, Any]:
    """Search the catalog for books that share topic words; the same class ranks higher.

    The catalog is seed_data/catalog.json. A candidate shares two topic words with the
    book, or one word and the class.
    """
    checked = data.get("check_class") or {}
    words = _words(" ".join(str(t) for t in checked.get("topics") or []))
    letter = checked.get("lcc_class")
    scored = []
    for book in (data.get("seed") or {}).get("catalog") or []:
        shared = words & _words(" ".join([book["title"], *book["subjects"]]))
        same_class = book["lcc_class"] == letter
        # One shared word is often chance ("personal", "design"): it counts only in the
        # same class.
        if len(shared) >= 2 or (shared and same_class):
            scored.append((len(shared) + same_class, book["work_id"], book))
    scored.sort(key=lambda s: (-s[0], s[1]))
    candidates = [
        {
            "number": number,
            "work_id": book["work_id"],
            "title": book["title"],
            "lcc_class": book["lcc_class"],
            "subjects": book["subjects"],
        }
        for number, (_, _, book) in enumerate(scored[:MAX_CANDIDATES], start=1)
    ]
    return {"candidates": candidates, "candidate_count": len(candidates)}


@udf_tool()
def assemble_entry(data: dict[str, Any]) -> list[dict[str, Any]]:
    """ready: every check passed. needs_person: a check failed, and the reasons say which."""
    source = data.get("source") or {}
    answer = data.get("classify_book") or {}
    checked = data.get("check_class") or {}
    note = data.get("write_note") or {}
    candidates = {c["number"]: c for c in (data.get("find_similar") or {}).get("candidates") or []}
    picks = (data.get("pick_similar") or {}).get("picks") or []  # None when the guard skipped

    reasons = []
    if not checked.get("class_name"):
        reasons.append(f"the class is not on the list: {checked.get('lcc_class') or 'none'}")
    if not checked.get("evidence_found"):
        reasons.append(f"the quote is not in the description: {answer.get('evidence') or 'none'}")
    if not checked.get("topics"):
        reasons.append("no topic is in the description")
    similar = []
    picked = set()
    for pick in picks:
        book = candidates.get(pick.get("number"))
        if book is None:
            reasons.append(f"the pick {pick.get('number')} is not a candidate")
        elif pick.get("number") in picked:
            reasons.append(f"the pick {pick.get('number')} is repeated")
        else:
            picked.add(pick.get("number"))
            similar.append(
                {
                    "work_id": book["work_id"],
                    "title": book["title"],
                    "reason": str(pick.get("reason") or ""),
                }
            )
    # on_exhausted: return_last keeps an answer that still breaks a rule.
    for action, what in (
        ("classify_book", "class"),
        ("write_note", "note"),
        ("pick_similar", "picks"),
    ):
        failed = (((data.get(action) or {}).get("expect")) or {}).get("failed") or []
        if failed:
            reasons.append(f"the {what} fails: " + ", ".join(str(f) for f in failed))
    return [
        {
            "book_id": str(source.get("book_id") or ""),
            "title": str(source.get("title") or ""),
            "lcc_class": str(checked.get("lcc_class") or ""),
            "class_name": str(checked.get("class_name") or ""),
            "evidence": str(answer.get("evidence") or ""),
            "topics": list(checked.get("topics") or []),
            "note": str(note.get("note") or ""),
            "similar": similar,
            "status": "needs_person" if reasons else "ready",
            "reasons": reasons,
        }
    ]


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare the class of an entry with the class that a library gave the book.

    The golden record (seed_data/golden_books.json) is the main class of the LCC number of
    the Open Library record: data/README.md. Only this tool reads it: no prompt sees it.
    """
    entry = data.get("assemble_entry") or {}
    book_id = str(entry.get("book_id") or "")
    golden = next(
        (g for g in (data.get("seed") or {}).get("golden") or [] if g.get("book_id") == book_id),
        {"lcc_class": "", "lcc_number": ""},
    )
    return {
        "book_id": book_id,
        "golden_class": str(golden.get("lcc_class") or ""),
        "golden_number": str(golden.get("lcc_number") or ""),
        "matches_golden": bool(golden.get("lcc_class"))
        and entry.get("lcc_class") == golden.get("lcc_class"),
    }
