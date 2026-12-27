"""A template that does not parse says what is wrong with it, in which file and on which line:
never "undefined variables", of which there are none."""

import pytest

from agent_actions.errors import TemplateVariableError
from agent_actions.logging.events import TemplateRenderingFailedEvent
from agent_actions.prompt.handler import PromptLoader
from agent_actions.prompt.service import PromptPreparationService

STORE = """# Prompts

{prompt Rules}
Be short.
{end_prompt}

{prompt Ask}
{{ load_prompt("wf.Rules") }}
Write `{{ this }}` as it is.
Read {{ source.body }.
{end_prompt}

{prompt Other}
Read {{ source.body }}.
{end_prompt}
"""
WORKFLOW = """name: wf
actions:
  - name: ask
    prompt: |
      Hello.
      {% if source.body %}
      {% end %}
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "prompt_store").mkdir()
    (tmp_path / "prompt_store" / "wf.md").write_text(STORE, encoding="utf-8")
    config = tmp_path / "agent_workflow" / "wf" / "agent_config"
    config.mkdir(parents=True)
    (config / "wf.yml").write_text(WORKFLOW, encoding="utf-8")
    monkeypatch.chdir(tmp_path)


def _error(template: str) -> str:
    with pytest.raises(TemplateVariableError) as raised:
        PromptPreparationService._render_prompt_template(
            template, {"source": {"body": "b"}}, agent_name="ask", mode="online"
        )
    return str(raised.value)


def test_a_prompt_of_the_store_names_its_file_and_line(project):
    error = _error(PromptLoader.load_prompt_expanded("wf.Ask"))
    assert "Template for 'ask' does not render: unexpected '}'" in error
    assert "(prompt_store/wf.md, line 10)" in error
    assert "undefined" not in error


def test_a_prompt_of_the_workflow_names_the_workflow_s_file(project):
    error = _error("Hello.\n{% if source.body %}\n{% end %}\n")
    assert "unknown tag 'end'" in error
    assert "(agent_workflow/wf/agent_config/wf.yml, line 7)" in error


def test_a_template_that_no_file_or_two_files_hold_keeps_its_own_line(project, tmp_path):
    assert "(line 2)" in _error("One.\n{{ two\n")
    (tmp_path / "prompt_store" / "copy.md").write_text(
        STORE.replace("Rules", "Rules2"), encoding="utf-8"
    )
    template = "Be short.\nWrite `{{ this }}` as it is.\nRead {{ source.body }.\n"
    assert "(line 3)" in _error(template)


def test_the_event_of_the_log_says_the_same(project):
    error = _error("Hello.\n{% if source.body %}\n{% end %}\n")
    event = TemplateRenderingFailedEvent(action_name="ask", error_message=error)
    assert event.message == error
    event = TemplateRenderingFailedEvent(action_name="ask", missing_variables=["source.a"])
    assert event.message == "Template for 'ask' references undefined variables: source.a"
