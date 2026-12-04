"""``--diff`` pairs the records of two runs and shows what changed in each pair."""

import gzip
import json

import pytest

from agent_actions.traces.diff import (
    CHANGED,
    ONLY_A,
    ONLY_B,
    UNCHANGED,
    compare,
    last_attempts,
    summarize,
)
from agent_actions.traces.saved_run import (
    SCHEMA_VERSION,
    SavedRun,
    SavedRunError,
    load_run,
    save_run,
)


def _t(record, guid, prompt="Summarise the page.", answer=None, attempt=0, **extra):
    response = None if answer is None else json.dumps(answer)
    return {
        "record_id": record,
        "source_guid": guid,
        "attempt": attempt,
        "compiled_prompt": prompt,
        "llm_context": extra.pop("context", None),
        "response_text": extra.pop("response", response),
        "model_vendor": extra.pop("vendor", "openai"),
        "model_name": extra.pop("model", "gpt-6-luna"),
        **extra,
    }


def test_the_last_attempt_of_each_record_is_the_answer_that_stands():
    traces = [
        _t("t1", "g1", answer={"a": "first"}),
        _t("t2", "g2", answer={"a": "x"}),
        _t("t1", "g1", answer={"a": "repaired"}, attempt=1),
    ]

    assert [t["response_text"] for t in last_attempts(traces)] == [
        json.dumps({"a": "repaired"}),
        json.dumps({"a": "x"}),
    ]


def test_records_pair_by_source_guid_across_new_record_ids():
    a = [_t("a1", "g1", answer={"a": "one"}), _t("a2", "g2", answer={"a": "two"})]
    b = [_t("b2", "g2", answer={"a": "two"}), _t("b1", "g1", answer={"a": "uno"})]

    pairs = compare(a, b)

    assert [(p.source, p.status) for p in pairs] == [("g1", CHANGED), ("g2", UNCHANGED)]
    assert [(f.path, f.kind, f.old, f.new) for f in pairs[0].fields] == [
        ("a", "changed", "one", "uno")
    ]
    assert not pairs[0].prompt_changed


def test_an_expansion_pairs_by_position_and_says_so():
    a = [_t("a1", "g1", answer={"n": 1}), _t("a2", "g1", answer={"n": 2})]
    b = [_t("b1", "g1", answer={"n": 1}), _t("b2", "g1", answer={"n": 3}), _t("b3", "g1")]

    pairs = compare(a, b)

    assert [(p.status, p.by_position) for p in pairs] == [
        (UNCHANGED, True),
        (CHANGED, True),
        (ONLY_B, True),
    ]


def test_a_record_in_one_run_only_is_named_by_its_side():
    pairs = compare([_t("a1", "g1"), _t("a2", "g2")], [_t("b2", "g2"), _t("b3", "g3")])

    assert [(p.source, p.status) for p in pairs] == [
        ("g1", ONLY_A),
        ("g2", UNCHANGED),
        ("g3", ONLY_B),
    ]
    summary = summarize(pairs)
    assert (summary.pairs, summary.unchanged, summary.only_a, summary.only_b) == (1, 1, 1, 1)


def test_a_changed_prompt_gets_a_unified_diff():
    a = [_t("a1", "g1", prompt="Answer from the text.\nBe brief.")]
    b = [_t("b1", "g1", prompt="Answer from the text only.\nBe brief.")]

    (pair,) = compare(a, b)

    assert pair.prompt == (
        "--- a/prompt",
        "+++ b/prompt",
        "@@ -1,2 +1,2 @@",
        "-Answer from the text.",
        "+Answer from the text only.",
        " Be brief.",
    )


def test_a_json_answer_names_each_added_removed_and_changed_field():
    old = {"label": "bug", "score": 3, "nested": {"why": "crash"}, "gone": True}
    new = {"label": "bug", "score": 4, "nested": {"why": "hang"}, "extra": "x"}

    (pair,) = compare([_t("a1", "g1", answer=old)], [_t("b1", "g1", answer=new)])

    assert [(f.path, f.kind) for f in pair.fields] == [
        ("score", "changed"),
        ("nested.why", "changed"),
        ("gone", "removed"),
        ("extra", "added"),
    ]
    assert pair.answer == ()


def test_a_long_string_field_gets_a_line_diff():
    old = {"text": "line one\nline two\nline three"}
    new = {"text": "line one\nline 2\nline three"}

    (pair,) = compare([_t("a1", "g1", answer=old)], [_t("b1", "g1", answer=new)])

    (change,) = pair.fields
    assert "-line two" in change.lines and "+line 2" in change.lines


def test_an_answer_that_is_not_a_json_object_gets_a_text_diff():
    (pair,) = compare(
        [_t("a1", "g1", response="plain old answer")],
        [_t("b1", "g1", response="plain new answer")],
    )

    assert pair.fields == ()
    assert "-plain old answer" in pair.answer and "+plain new answer" in pair.answer


def test_no_answer_and_a_truncated_field_are_marked():
    truncated = json.dumps({"__truncated__": True, "original_length": 2_000_000})
    (pair,) = compare([_t("a1", "g1")], [_t("b1", "g1", response=truncated)])

    assert "-(no answer)" in pair.answer and "+(truncated)" in pair.answer


def test_the_context_is_compared_only_when_asked():
    a = [_t("a1", "g1", context='{"page": "alpha"}')]
    b = [_t("b1", "g1", context='{"page": "beta"}')]

    assert compare(a, b)[0].status == UNCHANGED
    (pair,) = compare(a, b, context=True)
    assert pair.status == CHANGED and pair.context_changed


def test_a_changed_model_is_a_change():
    (pair,) = compare([_t("a1", "g1")], [_t("b1", "g1", model="gpt-6.2-sol")])

    assert pair.status == CHANGED and pair.model_changed


@pytest.mark.parametrize("name", ["run.json", "run.json.gz"])
def test_a_saved_run_reads_back_the_same(tmp_path, name):
    traces = [_t("a1", "g1", answer={"a": "one"}, run_id="run_wf_1", extra="dropped")]
    path = tmp_path / name

    assert save_run(path, SavedRun("summarize", "run_wf_1", "baseline", traces)) == 1
    loaded = load_run(path)

    assert (loaded.action, loaded.run, loaded.label) == ("summarize", "run_wf_1", "baseline")
    assert loaded.traces[0]["response_text"] == traces[0]["response_text"]
    assert "extra" not in loaded.traces[0]
    if name.endswith(".gz"):
        assert json.loads(gzip.decompress(path.read_bytes()))["schema_version"] == SCHEMA_VERSION


def test_a_saved_run_of_another_version_is_refused_with_its_version(tmp_path):
    path = tmp_path / "run.json"
    path.write_text(json.dumps({"schema_version": 9, "traces": []}))

    with pytest.raises(SavedRunError, match="schema_version 9; this agac reads schema_version 1"):
        load_run(path)


@pytest.mark.parametrize("content", ["not json", "[]", '{"schema_version": 1, "traces": 3}'])
def test_a_file_that_is_not_a_saved_run_is_refused(tmp_path, content):
    path = tmp_path / "run.json"
    path.write_text(content)

    with pytest.raises(SavedRunError, match="is not a saved run"):
        load_run(path)


def test_a_long_field_keeps_a_removed_line_that_starts_with_dashes():
    old = {"text": "intro line that is long enough\n---\n-- a note\nbody of the answer goes here"}
    new = {"text": "intro line that is long enough\nbody of the answer goes here"}

    (pair,) = compare([_t("a1", "g1", answer=old)], [_t("b1", "g1", answer=new)])

    (change,) = pair.fields
    assert "----" in change.lines and "--- a note" in change.lines


def test_a_model_only_change_is_counted():
    (pair,) = compare([_t("a1", "g1")], [_t("b1", "g1", model="gpt-6.2-sol")])

    summary = summarize([pair])

    assert (summary.model_changed, summary.unchanged) == (1, 0)


def test_gzip_is_chosen_by_any_case_and_read_by_its_bytes(tmp_path):
    traces = [_t("a1", "g1", answer={"a": "one"})]
    upper = tmp_path / "run.JSON.GZ"
    save_run(upper, SavedRun("summarize", "r", None, traces))
    renamed = tmp_path / "run.json"
    renamed.write_bytes(upper.read_bytes())

    assert upper.read_bytes()[:2] == b"\x1f\x8b"
    assert load_run(renamed).traces[0]["record_id"] == "a1"


def test_the_python_filters_match_a_record_and_an_action_as_the_writer_stores_them():
    from agent_actions.traces.query import TraceQuery

    trace = {"action_name": "a/b", "record_id": "docs/a.md", "source_guid": "g1"}

    assert TraceQuery(record="docs\\a.md", run="all").matches(trace)
    assert TraceQuery(action=" a\\b ", run="all").matches(trace)
    assert not TraceQuery(record="docs\\b.md", run="all").matches(trace)


def test_rows_kept_as_history_count_as_one_record():
    traces = [
        _t("t1~run_submit", "g1", answer={"a": "first"}),
        _t("t1~run_collect", "g1", answer={"a": "repaired"}, attempt=1),
    ]

    (pair,) = compare(traces, [_t("t9", "g1", answer={"a": "repaired"})])

    assert (pair.status, pair.by_position) == ("unchanged", False)
