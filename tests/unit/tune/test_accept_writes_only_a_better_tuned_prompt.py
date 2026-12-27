"""`agac tune --accept` writes the tuned prompt into its block, and only when it is safe.

It refuses when the held-back check did not find the prompt better, when the prompt is
not one block's text, when the block changed since the tuning, and when the proposal
comes from a sandbox tuning.
"""

import json
from unittest.mock import patch

import pytest

from agent_actions.tune.errors import TuneError
from agent_actions.tune.proposal import (
    BETTER,
    NOT_BETTER,
    UNCHANGED,
    accept,
    find_prompt_source,
    read_proposal,
    replace_block,
    write_proposal,
)

CURRENT = "Label the message.\nMessage: {{ source.message }}"
TUNED = CURRENT + "\nThe label is exactly one of: good, bad."
STORE = f"""# prompts

{{prompt Label}}
{CURRENT}
{{end_prompt}}

{{prompt Other}}
Something else.
{{end_prompt}}
"""


@pytest.fixture
def project(tmp_path):
    (tmp_path / "agent_actions.yml").write_text("default_agent_config: {}\n")
    (tmp_path / "prompt_store").mkdir()
    (tmp_path / "prompt_store" / "wf.md").write_text(STORE)
    return tmp_path


def _propose(project, verdict=BETTER, source=True, sandbox=False):
    folder = project / "agent_io" / "tune" / "classify"
    write_proposal(
        folder,
        {
            "sandbox": sandbox,
            "verdict": verdict,
            "current_prompt": CURRENT,
            "tuned_prompt": TUNED,
            "prompt_source": vars(find_prompt_source(project, CURRENT)) if source else None,
        },
    )
    return folder


def test_the_source_is_the_one_block_that_holds_the_prompt(project):
    source = find_prompt_source(project, CURRENT + "\n")

    assert (source.file, source.block) == ("prompt_store/wf.md", "Label")
    assert find_prompt_source(project, "Not in any block") is None


def test_two_blocks_with_the_same_text_name_no_source(project):
    store = project / "prompt_store" / "wf.md"
    store.write_text(STORE + f"\n{{prompt Copy}}\n{CURRENT}\n{{end_prompt}}\n")
    assert find_prompt_source(project, CURRENT) is None


def test_replace_block_changes_that_block_only():
    replaced = replace_block(STORE, "Label", TUNED)

    assert f"{{prompt Label}}\n{TUNED}\n{{end_prompt}}" in replaced
    assert "{prompt Other}\nSomething else.\n{end_prompt}" in replaced
    assert replaced.startswith("# prompts\n")


def test_the_proposal_files_are_written(project):
    folder = _propose(project)

    assert json.loads((folder / "proposal.json").read_text())["schema_version"] == 1
    assert (folder / "prompt.txt").read_text() == TUNED + "\n"
    assert "+The label is exactly one of: good, bad." in (folder / "diff.txt").read_text()


def test_accept_writes_the_tuned_prompt_into_its_block(project):
    folder = _propose(project)

    source = accept(project, folder)

    store = (project / "prompt_store" / "wf.md").read_text()
    assert source.block == "Label"
    assert store == replace_block(STORE, "Label", TUNED)
    assert read_proposal(folder)["accepted_at"]


def test_accept_twice_is_refused_because_the_block_changed(project):
    folder = _propose(project)
    accept(project, folder)

    with pytest.raises(TuneError, match="changed since the tuning"):
        accept(project, folder)


def test_an_accept_that_died_after_the_prompt_was_written_ends_the_next_time(project):
    folder = _propose(project)
    with (
        patch("agent_actions.tune.proposal._write_json", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        accept(project, folder)

    accept(project, folder)

    assert (project / "prompt_store" / "wf.md").read_text() == replace_block(STORE, "Label", TUNED)
    assert read_proposal(folder)["accepted_at"]


@pytest.mark.parametrize(
    ("verdict", "reason"),
    [
        (NOT_BETTER, "not better on the held-back records"),
        (UNCHANGED, "no round beat the current prompt"),
    ],
)
def test_accept_refuses_a_prompt_the_held_back_check_did_not_find_better(project, verdict, reason):
    folder = _propose(project, verdict=verdict)

    with pytest.raises(TuneError, match=reason):
        accept(project, folder)
    assert (project / "prompt_store" / "wf.md").read_text() == STORE


def test_accept_refuses_a_sandbox_proposal_whose_mock_answers_ignore_the_prompt(project):
    folder = _propose(project, sandbox=True)

    with pytest.raises(TuneError, match="sandbox tuning"):
        accept(project, folder)
    assert (project / "prompt_store" / "wf.md").read_text() == STORE


def test_accept_refuses_a_prompt_that_is_not_one_blocks_text(project):
    folder = _propose(project, source=False)

    with pytest.raises(TuneError, match="not the text of one prompt_store block"):
        accept(project, folder)


def test_accept_with_no_proposal_says_to_tune_first(project):
    with pytest.raises(TuneError, match="run agac tune first"):
        accept(project, project / "agent_io" / "tune" / "classify")
