"""Half a character (`"\\ud83d"` in JSON) in an answer or a tool's error fails its record only.

Every run is an `agac run` through the CLI against a stub server.
"""

from __future__ import annotations

import json

import pytest

from tests._support.fake_endpoint import FakeEndpoint
from tests.integration.test_a_run_that_finishes_with_an_exhausted_record_exits_3 import (
    WORKFLOW,
    _dispositions,
    _project,
    _run,
)

HALF = "cut in an emoji \ud83d"


@pytest.fixture
def provider():
    with FakeEndpoint() as endpoint:
        endpoint.sdk_retries = False
        yield endpoint


def test_a_model_answer(tmp_path, provider):
    root = _project(tmp_path, pages=3)
    honest = provider.answer

    def answer(body, headers):
        status, reply = honest(body, headers)
        if "Page 1." in json.dumps(body):
            reply["choices"][0]["message"]["content"] = json.dumps({"label": HALF})
        return status, reply

    provider.answer = answer
    code, said = _run(root, provider)

    assert _dispositions(root) == ["failed", "success", "success"], said
    assert code == 3


@pytest.mark.parametrize("said", [f"no JSON {HALF}", json.dumps({"other": HALF})])
def test_an_answer_that_breaks_the_schema(tmp_path, provider, said):
    root = _project(tmp_path, pages=3)
    honest = provider.answer

    def answer(body, headers):
        status, reply = honest(body, headers)
        if "Page 1." in json.dumps(body):
            reply["choices"][0]["message"]["content"] = said
        return status, reply

    provider.answer = answer
    code, shown = _run(root, provider)

    assert _dispositions(root) == ["failed", "success", "success"], shown
    assert code == 3


def test_an_error_of_a_tool(tmp_path, provider):
    root = _project(tmp_path, pages=2)
    (root / "tools" / WORKFLOW).mkdir()
    (root / "tools" / WORKFLOW / "label.py").write_text(
        "from agent_actions import udf_tool\n\n@udf_tool()\ndef label(data):\n"
        "    if 'Page 1' in str(data):\n        raise ValueError('bad \\ud83d end')\n"
        "    return {'label': 'x'}\n"
    )
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    text = config.read_text().replace(
        "    prompt: $p.Summarize\n", "    kind: tool\n    impl: label\n"
    )
    config.write_text(text)

    code, said = _run(root, provider)

    assert _dispositions(root) == ["failed", "success"], said
    assert code == 3
