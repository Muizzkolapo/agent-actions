"""The review_analyzer example: its tools decide, and a sandbox run formats every review.

The model writes the facts of each review. The tools keep a problem only when its quote is
in the review, decide which reviews get a reply, count the problems of each category, set
the status and compare it with the golden record. The sandbox run uses the example's own
scenario (sandbox.yml), which gives each review its golden facts.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3

import pytest
import yaml

from agent_actions.connections.export import write_outputs
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "review_analyzer"
_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", "logs", ".agac", "*.db", "*.csv", "eval.md"
)


def _tool(name: str):
    source = EXAMPLE / "tools" / "review_analyzer" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _policy() -> dict:
    return json.loads((EXAMPLE / "seed_data" / "review_policy.json").read_text())


def _facts(sentiment: str, *problems: tuple[str, str]) -> dict:
    return {
        "source": {"title": "Broke fast", "text": "The handle snapped after a week. Nice color."},
        "extract_review_facts": {
            "sentiment": sentiment,
            "problems": [{"category": c, "quote": q} for c, q in problems],
        },
        "seed": {"review_policy": _policy()},
    }


def test_a_problem_stays_only_when_its_quote_is_in_the_review():
    module = _tool("review_checks")
    checked = module.check_facts(
        _facts(
            "negative",
            ("build_or_durability", "the handle  SNAPPED after a week"),
            ("poor_performance", "it heats unevenly"),
            ("made_up", "Nice color"),
        )
    )
    assert checked["problems"] == ["build_or_durability"]
    assert checked["kept"] == [
        {"category": "build_or_durability", "quote": "the handle  SNAPPED after a week"}
    ]
    assert checked["dropped"] == [
        "the quote of poor_performance is not in the review: it heats unevenly",
        "unknown category: made_up",
    ]
    assert checked["needs_reply"] is True


def test_a_short_or_partial_quote_is_dropped_and_curly_quotes_match():
    module = _tool("review_checks")
    checked = module.check_facts(
        _facts(
            "negative",
            ("build_or_durability", "snapped"),
            ("build_or_durability", "andle snapped after"),
        )
    )
    assert checked["kept"] == []
    assert checked["dropped"] == [
        "the quote of build_or_durability is shorter than 3 words: snapped",
        "the quote of build_or_durability is not in the review: andle snapped after",
    ]
    curly = _facts("negative", ("not_as_described", 'it is "dishwasher safe" but'))
    curly["source"]["text"] = "It is \u201cdishwasher safe\u201d but it cracked."
    assert module.check_facts(curly)["problems"] == ["not_as_described"]


def test_only_a_negative_review_with_a_kept_problem_needs_a_reply():
    module = _tool("review_checks")
    positive = module.check_facts(
        _facts("positive", ("build_or_durability", "handle snapped after"))
    )
    assert positive["problems"] == ["build_or_durability"]
    assert positive["needs_reply"] is False
    assert module.check_facts(_facts("negative"))["needs_reply"] is False


def test_the_status_comes_from_the_checks():
    module = _tool("format_review_output")
    answered = {
        "source": {"review_id": "R-1"},
        "extract_review_facts": {"product": "kettle", "expect": {"failed": []}},
        "check_facts": {
            "sentiment": "negative",
            "problems": ["build_or_durability"],
            "kept": [{"category": "build_or_durability", "quote": "handle snapped"}],
            "dropped": [],
            "needs_reply": True,
        },
        "draft_reply": {"reply": "Thank you for the review.", "expect": {"failed": []}},
    }
    (ready,) = module.format_review_output(answered)
    assert ready["status"] == "reply_ready"
    assert ready["quotes"] == ["handle snapped"]

    answered["draft_reply"] = {
        "reply": "We will refund you.",
        "expect": {"failed": ["no_person_promise"]},
    }
    (failed,) = module.format_review_output(answered)
    assert failed["status"] == "needs_person"
    assert failed["reasons"] == ["the reply fails: no_person_promise"]

    # A warn-level judge is not in `failed`, only in `outcomes`: it still needs a person.
    answered["extract_review_facts"]["expect"] = {
        "failed": [],
        "outcomes": [{"id": "problems_are_stated", "passed": False, "skipped": False}],
    }
    answered["draft_reply"] = {"reply": "Thank you for the review.", "expect": {"failed": []}}
    (judged,) = module.format_review_output(answered)
    assert judged["status"] == "needs_person"
    assert judged["reasons"] == ["the facts fail: problems_are_stated"]
    answered["extract_review_facts"]["expect"] = {"failed": []}

    # A review that needs no reply: the guard skipped draft_reply, so it is None here.
    answered["check_facts"] = dict(
        answered["check_facts"], sentiment="positive", needs_reply=False
    )
    answered["draft_reply"] = None
    (none,) = module.format_review_output(answered)
    assert none["status"] == "no_reply"
    assert none["reply"] == ""


def test_the_problems_are_counted_once_per_file():
    module = _tool("count_problems")
    # A FILE tool gets the observed fields of each review as flat keys.
    result = module.count_problems(
        [
            {
                "review_id": "R-1",
                "sentiment": "negative",
                "problems": ["build_or_durability"],
                "kept": [{"category": "build_or_durability", "quote": "handle snapped"}],
            },
            {
                "review_id": "R-2",
                "sentiment": "positive",
                "problems": ["build_or_durability", "poor_performance"],
                "kept": [
                    {"category": "build_or_durability", "quote": "lid is flimsy"},
                    {"category": "poor_performance", "quote": "slow to boil"},
                ],
            },
        ]
    )
    rows = [output["data"] for output in result.outputs]
    assert {output["source_index"] for output in result.outputs} == {None}
    assert rows == [
        {
            "category": "build_or_durability",
            "reviews": 2,
            "negative_reviews": 1,
            "review_ids": ["R-1", "R-2"],
            "example_quote": "handle snapped",
        },
        {
            "category": "poor_performance",
            "reviews": 1,
            "negative_reviews": 0,
            "review_ids": ["R-2"],
            "example_quote": "slow to boil",
        },
    ]


def test_a_review_the_tool_cannot_read_is_not_counted_and_is_logged(caplog):
    module = _tool("count_problems")
    with caplog.at_level("WARNING"):
        result = module.count_problems(
            [
                {
                    "review_id": "R-1",
                    "sentiment": "negative",
                    "problems": ["build_or_durability", None, ""],
                    "kept": [None, {"category": "build_or_durability", "quote": "it broke"}],
                },
                {"review_id": "R-2", "sentiment": None, "problems": None, "kept": None},
                {"review_id": "R-3"},
            ]
        )
    assert [output["data"] for output in result.outputs] == [
        {
            "category": "build_or_durability",
            "reviews": 1,
            "negative_reviews": 1,
            "review_ids": ["R-1"],
            "example_quote": "it broke",
        }
    ]
    assert "2 of 3 review(s)" in caplog.text
    assert "R-2, R-3" in caplog.text


def test_a_file_where_no_review_has_a_list_of_problems_is_refused():
    # A misspelled field after an edit reads None for each review: that is not "no problem".
    module = _tool("count_problems")
    with pytest.raises(ValueError, match="none of the 2 review"):
        module.count_problems(
            [
                {"review_id": "R-1", "sentiment": "negative", "problems": None, "kept": []},
                {"review_id": "R-2", "sentiment": "positive"},
            ]
        )


def test_a_file_with_no_kept_problem_gives_no_row():
    module = _tool("count_problems")
    result = module.count_problems(
        [{"review_id": "R-1", "sentiment": "positive", "problems": [], "kept": []}]
    )
    assert result.outputs == []


def test_the_golden_check_names_each_difference():
    module = _tool("review_checks")
    golden = [
        {"review_id": "R-1", "sentiment": "negative", "problems": ["a", "b"], "needs_reply": True}
    ]
    result = {"review_id": "R-1", "sentiment": "negative", "problems": ["b", "c"], "reply": ""}
    checked = module.golden_check({"format_review_output": result, "seed": {"golden": golden}})
    assert checked["matches_golden"] is False
    assert checked["differences"] == ["problems: missed a; extra c", "reply: none, golden a reply"]
    partial = module.golden_check(
        {"format_review_output": result, "seed": {"golden": [{"review_id": "R-1"}]}}
    )
    assert partial["golden_needs_reply"] is False
    assert partial["differences"] == ["sentiment: negative, golden ", "problems: extra b, c"]


def test_every_review_reaches_the_output_in_a_sandbox_run(tmp_path):
    root = tmp_path / "review_analyzer"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    staging = root / "agent_workflow" / "review_analyzer" / "agent_io" / "staging"
    reviews = json.loads((staging / "reviews.json").read_text(encoding="utf-8"))

    result = run_agac(root, "run", "-w", "review_analyzer", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "review_analyzer", "-A", "format_review_output", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    formatted = [row["content"]["format_review_output"] for row in rows]
    assert len(formatted) == len(reviews) > 1
    assert {r["status"] for r in formatted} == {"reply_ready", "no_reply", "needs_person"}
    for review in formatted:
        assert bool(review["reply"]) == (review["status"] != "no_reply")


def test_the_review_page_shows_the_golden_values_next_to_the_result(tmp_path):
    root = tmp_path / "review_analyzer"
    shutil.copytree(REPO / "examples" / "review_analyzer", root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", "review_analyzer", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(root, "records", "-w", "review_analyzer", "-A", "approve_reply", "--sandbox")
    assert shown.returncode == 0, shown.stdout + shown.stderr

    seed = root / "seed_data" / "golden_reviews.json"
    golden = {g["review_id"]: g for g in json.loads(seed.read_text(encoding="utf-8"))}
    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    assert rows
    for row in rows:
        check = row["content"]["golden_check"]
        g = golden[check["review_id"]]
        want = {
            "sentiment": g["sentiment"],
            "problems": list(g["problems"]),
            "needs_reply": g["needs_reply"],
        }
        assert {k: check["golden_" + k] for k in want} == want


def test_the_chaos_preset_completes(tmp_path):
    # The mock writes quotes that are not in the reviews: check_facts keeps no problem, so
    # count_problems gives no row. on_empty: skip lets the action complete.
    root = tmp_path / "review_analyzer"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    result = run_agac(
        root,
        "run",
        "-w",
        "review_analyzer",
        "-u",
        "tools",
        "--sandbox",
        "--wait",
        "--scenario",
        "chaos",
    )
    output = result.stdout + result.stderr
    assert result.returncode in (0, 3), output[-3000:]
    assert "SANDBOX scenario chaos:" in output
    assert "Failed actions" not in output, output[-3000:]


def _write_problems_table(root) -> list[tuple]:
    """Write the example's `problems` output from its sandbox store, as a real run would."""
    workflow = root / "agent_workflow" / "review_analyzer"
    config = yaml.safe_load((workflow / "agent_config" / "review_analyzer.yml").read_text())
    store = workflow / "agent_io" / "store" / "review_analyzer.sandbox.db"
    backend = SQLiteBackend.create_readonly(store.resolve())
    actions = [action["name"] for action in config["actions"]]
    write_outputs(backend, config["outputs"], root, actions=actions, only_action="count_problems")
    with sqlite3.connect(root / "output" / "review_analyzer.db") as db:
        return db.execute("SELECT category, reviews FROM problems ORDER BY category").fetchall()


def test_the_problems_table_holds_the_counts_of_the_last_run_only(tmp_path):
    # A sandbox run writes no table, so the test writes it from the sandbox store.
    root = tmp_path / "review_analyzer"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", "review_analyzer", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(_write_problems_table(root)) == 7

    # The chaos run keeps no problem: count_problems gives no row, so the table is empty.
    result = run_agac(
        root,
        "run",
        "-w",
        "review_analyzer",
        "-u",
        "tools",
        "--sandbox",
        "--wait",
        "--fresh",
        "--scenario",
        "chaos",
    )
    assert result.returncode in (0, 3), (result.stdout + result.stderr)[-3000:]
    assert _write_problems_table(root) == []
