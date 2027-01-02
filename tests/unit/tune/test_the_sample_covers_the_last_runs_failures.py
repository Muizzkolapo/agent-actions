"""The sample covers the kinds of failure the last run had; the held-back records are random.

A random sample of three often holds only easy records. Each pick adds the failures not
yet covered, read from the stored verdicts, so choosing costs no model call.
"""

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.tune.errors import TuneError
from agent_actions.tune.guard import reads_field
from agent_actions.tune.sample import choose_records

ACTION = "classify"
# record -> rules its stored answer failed
FAILED = {
    "R-0": [],
    "R-1": ["known_label"],
    "R-2": ["known_label"],
    "R-3": ["known_label", "one_sentence"],
    "R-4": [],
    "R-5": ["no_reply"],
    "R-6": [],
    "R-7": [],
    "R-8": [],
    "R-9": [],
}
RULES = ["known_label", "one_sentence", "no_reply"]


@pytest.fixture
def backend(tmp_path):
    store = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    store.initialize()
    rows = [
        {
            "source_guid": f"guid-{key}",
            "content": {
                "source": {"id": key},
                ACTION: {
                    "label": "x",
                    "expect": {
                        "outcomes": [
                            {"id": rule, "passed": rule not in failed, "severity": "error"}
                            for rule in RULES
                        ]
                    },
                },
            },
        }
        for key, failed in FAILED.items()
    ]
    store.write_target(ACTION, "a.json", rows, force_full=True)
    yield store
    store.close()


def test_the_sample_covers_every_kind_of_failure_first(backend):
    selection = choose_records(backend, ACTION, 2, 3)

    picked = [selection.keys[guid] for guid in selection.sample]
    assert picked == ["R-3", "R-5"]
    assert selection.failing == 4
    assert selection.answered == 10


def test_a_sample_larger_than_the_failures_is_filled_with_other_records(backend):
    selection = choose_records(backend, ACTION, 6, 2)

    failing = {f"guid-{key}" for key, failed in FAILED.items() if failed}
    assert failing <= set(selection.sample)
    assert len(selection.sample) == 6


def test_the_held_back_records_are_never_in_the_sample_and_the_seed_repeats_them(backend):
    first = choose_records(backend, ACTION, 3, 4, seed=7)
    again = choose_records(backend, ACTION, 3, 4, seed=7)

    assert not set(first.sample) & set(first.holdout)
    assert len(first.holdout) == 4
    assert first == again


def test_gold_misses_count_as_failures(backend):
    gold = {"R-9": {"label": "y"}}
    selection = choose_records(backend, ACTION, 4, 1, gold=gold)

    assert "guid-R-9" in selection.sample


def test_too_few_records_is_refused_with_what_to_lower(backend):
    with pytest.raises(TuneError, match="10 answered record"):
        choose_records(backend, ACTION, 6, 5)


def test_a_record_with_the_input_of_a_sampled_one_is_not_held_back(tmp_path):
    """The tuner reads the sample: its twin would check a prompt on what the prompt was
    written from."""
    store = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    store.initialize()
    rows = [
        {
            "source_guid": f"guid-{n}",
            "content": {"source": {"id": n, "text": f"text {n % 4}"}, ACTION: {"label": "x"}},
        }
        for n in range(8)
    ]
    store.write_target(ACTION, "a.json", rows, force_full=True)
    try:
        for seed in range(20):
            chosen = choose_records(store, ACTION, 2, 2, seed=seed)
            sampled = {int(guid[5:]) % 4 for guid in chosen.sample}
            assert sampled.isdisjoint(int(guid[5:]) % 4 for guid in chosen.holdout)
        with pytest.raises(TuneError, match="the same input but for 'id'"):
            choose_records(store, ACTION, 5, 3)
    finally:
        store.close()


@pytest.mark.parametrize("parts", [4, 1])
def test_the_parts_of_one_source_are_different_inputs(tmp_path, parts):
    store = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    store.initialize()
    rows = [
        {
            "source_guid": f"guid-{n}",
            "content": {
                "source": {"id": 1, "text": "all"},
                "split": {"id": n, "part": n % parts},
                ACTION: {"label": str(n)},
            },
        }
        for n in range(4)
    ]
    store.write_target(ACTION, "a.json", rows, force_full=True)
    try:
        if parts == 1:
            with pytest.raises(TuneError, match="the same input but for 'id'"):
                choose_records(store, ACTION, 2, 2)
        else:
            assert len(choose_records(store, ACTION, 2, 2).holdout) == 2
    finally:
        store.close()


def test_records_that_differ_in_a_key_the_prompt_reads_are_no_twins(tmp_path):
    store = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    store.initialize()
    rows = [
        {
            "source_guid": f"guid-{n}",
            "content": {
                "source": {"question": f"question {n // 2}", "category": "billing"},
                ACTION: {"label": "x"},
            },
        }
        for n in range(8)
    ]
    store.write_target(ACTION, "a.json", rows, force_full=True)
    try:
        for seed in range(20):
            chosen = choose_records(
                store, ACTION, 2, 2, seed=seed, key_field="question", key_is_input=True
            )
            asked = {int(guid[5:]) // 2 for guid in chosen.sample}
            assert asked.isdisjoint(int(guid[5:]) // 2 for guid in chosen.holdout)
        with pytest.raises(TuneError, match="the same input. Lower"):
            choose_records(store, ACTION, 5, 3, key_field="question", key_is_input=True)
    finally:
        store.close()


@pytest.mark.parametrize(
    ("template", "reads"),
    [
        ("Answer {{ source.question }}", True),
        ("{{ source.category }} {{ source['question'] }}", True),
        ("{{ source.category }} {{ source | tojson }}", True),
        ("{% for key in source.keys_of %}{{ source[key] }}{% endfor %}", True),
        ("{{ broken", True),
        ("Name the category of the question: {{ source.category }}", False),
        ("{% for tag in source.tags %}{{ tag }}{% endfor %}", False),
    ],
)
def test_a_prompt_reads_a_field_by_its_name_or_with_the_whole_record(template, reads):
    assert reads_field(template, "question") is reads
