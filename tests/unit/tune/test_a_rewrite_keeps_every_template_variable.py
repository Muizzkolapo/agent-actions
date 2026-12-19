"""A tuner rewrite that drops or adds a template variable is refused.

A run accepts a template that lost `{{ source.message }}` and answers every record
without the message, so `agac tune` checks the variables itself.
"""

from agent_actions.tune.guard import rewrite_problems, template_variables

ORIGINAL = "Channel: {{ source.channel }}\nMessage: {{ source.message }}\n{{ note }}"


def test_dotted_paths_and_bare_names_are_both_read():
    assert template_variables(ORIGINAL) == {"source.channel", "source.message", "note"}


def test_a_rewrite_with_the_same_variables_is_usable():
    rewritten = "Read {{ source.message }} ({{ source.channel }}). {{ note }}\nBe brief."
    assert rewrite_problems(ORIGINAL, rewritten) == []


def test_a_dropped_variable_is_named():
    rewritten = "Message: {{ source.message }}\n{{ note }}"
    assert rewrite_problems(ORIGINAL, rewritten) == ["it drops source.channel"]


def test_an_added_variable_is_named():
    rewritten = ORIGINAL + "\n{{ seed.rules }}"
    assert rewrite_problems(ORIGINAL, rewritten) == ["it adds seed.rules"]


def test_a_template_that_does_not_parse_is_refused():
    (problem,) = rewrite_problems(ORIGINAL, "{{ source.message ")
    assert problem.startswith("the rewrite is not a valid template")


def test_an_empty_rewrite_is_refused():
    assert rewrite_problems(ORIGINAL, "  \n") == ["the rewrite is empty"]


def test_a_variable_inside_inline_code_is_text_as_the_renderer_reads_it():
    template = "Message: {{ source.message }}\nWrite `{{ name }}` literally."
    assert template_variables(template) == {"source.message"}
