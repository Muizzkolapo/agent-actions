"""A `render_fields` name matches the field the review page shows, wherever the action's scope
comes from, and the page's own code applies it.

The load checked names against the action's own `observe` list, so an observe from `defaults:`,
a review with no `observe` (it shows every field) and an `as:` include (its references are
renamed) were refused. The page matched only a bare field key, so a field shown as
`action.field` (two observed fields share a name) kept the markdown view. The raw view wrote a
value with `JSON.stringify`, which fails on a value nested deeper than it can recurse.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from agent_actions.config.includes import _renamed_refs
from agent_actions.output.response.expander_action_types import process_hitl_action
from tests.unit.hitl.test_hitl_a_deep_record import TEMPLATE, _js_function

DEPTH = 20_000


def _review(render_fields, scope=None):
    action = {"name": "review", "kind": "hitl"}
    action["hitl"] = {"instructions": "Check it", "render_fields": render_fields}
    if scope is not None:
        action["context_scope"] = scope
    return action


def test_a_name_observed_through_defaults_is_accepted():
    agent: dict = {}

    process_hitl_action(
        agent, _review({"title": "text"}), {"context_scope": {"observe": ["source.title"]}}
    )

    assert agent["hitl"]["render_fields"] == {"title": "text"}


def test_any_name_is_accepted_by_a_review_with_no_observe():
    agent: dict = {}

    process_hitl_action(agent, _review({"anything": "code"}, {"passthrough": ["write.text"]}), {})

    assert agent["hitl"]["render_fields"] == {"anything": "code"}


def test_an_include_renames_the_references_of_render_fields_and_keeps_bare_names():
    names = {"write": "c__write"}
    scope = {"observe": ["write.text"]}

    renamed = _renamed_refs(
        _review({"write.text": "html", "text": "code", "write": "text"}, scope), names
    )
    accepted = _renamed_refs(_review({"write.text": "html"}, scope), names)

    assert renamed["hitl"]["render_fields"] == {
        "c__write.text": "html",
        "text": "code",
        "write": "text",
    }
    process_hitl_action({}, accepted, {})


def _page(script: str) -> dict:
    page = TEMPLATE.read_text(encoding="utf-8")
    names = ["esc", "renderModeFor", "fieldText", "renderFieldBody"]
    names += re.findall(r"function (jsonText\w*)\(", page)
    source = "\n".join(_js_function(page, name) for name in names)
    ran = subprocess.run(
        ["node", "-e", "function renderValue() { return 'MARKDOWN'; }\n" + source + script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.returncode == 0, ran.stderr[-2000:]
    return json.loads(ran.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
def test_the_page_finds_the_mode_of_a_field_by_its_reference_its_name_or_its_shown_key():
    shown = _page(
        """
var renderFields = {"write.question": "html", "note": "text", "check.score": "code"};
process.stdout.write(JSON.stringify({
    by_reference: renderModeFor("question"),
    by_name: renderModeFor("note"),
    by_name_shown_qualified: renderModeFor("write.note"),
    by_reference_shown_qualified: renderModeFor("write.question"),
    other_action_same_name: renderModeFor("grade.question"),
    unnamed: renderModeFor("summary"),
    other_action_reference: renderModeFor("grade.score"),
}));
"""
    )

    assert shown == {
        "by_reference": "html",
        "by_name": "text",
        "by_name_shown_qualified": "text",
        "by_reference_shown_qualified": "html",
        "other_action_same_name": "markdown",
        "unnamed": "markdown",
        "other_action_reference": "markdown",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
def test_each_mode_writes_the_field_as_named_and_the_raw_view_writes_it_as_text():
    shown = _page(
        f"""
var previewMode = 'rendered';
var html = renderFieldBody('<p title="a">Hi</p><script>x()</script>', 'html');
var code = renderFieldBody('SELECT * -- **x**', 'code');
var text = renderFieldBody({{a: 1}}, 'text');
var md = renderFieldBody('**b**', 'markdown');
var deep = "leaf"; for (var i = 0; i < {DEPTH}; i++) deep = [deep];
previewMode = 'raw';
var rawHtml = renderFieldBody('<p>Hi</p>', 'html');
var rawDeep = renderFieldBody(deep, 'markdown');
process.stdout.write(JSON.stringify({{
    html: html, code: code, text: text, md: md, rawHtml: rawHtml,
    rawDeepLength: rawDeep.length, rawDeepStart: rawDeep.slice(0, 25),
}}));
"""
    )

    assert shown["html"] == (
        '<iframe class="fv-html" sandbox="" srcdoc="&lt;p title=&quot;a&quot;&gt;Hi&lt;/p&gt;'
        '&lt;script&gt;x()&lt;/script&gt;" title="The field rendered as HTML"></iframe>'
    )
    assert shown["code"] == '<pre class="fv-source"><code>SELECT * -- **x**</code></pre>'
    assert shown["text"] == '<div class="fv-plain">{\n  &quot;a&quot;: 1\n}</div>'
    assert shown["md"] == "MARKDOWN"
    assert shown["rawHtml"] == '<pre class="fv-raw">&lt;p&gt;Hi&lt;/p&gt;</pre>'
    assert shown["rawDeepStart"] == '<pre class="fv-raw">[[[[['
    assert shown["rawDeepLength"] < 3 * DEPTH


def test_a_field_of_a_version_is_accepted_by_its_version_name():
    process_hitl_action({}, _review({"write_1.summary": "html"}, {"observe": ["write.*"]}), {})
    process_hitl_action(
        {}, _review({"write_2.summary": "html"}, {"observe": ["write.summary"]}), {}
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the page's script")
def test_the_page_applies_a_reference_to_every_version_of_its_action():
    shown = _page(
        """
var renderFields = {"write.summary": "html", "body": "code"};
process.stdout.write(JSON.stringify({
    version_one: renderModeFor("write_1.summary"),
    version_two: renderModeFor("write_2.summary"),
    other_action: renderModeFor("rewrite.summary"),
    bare_in_a_whole_action: renderModeFor("write_1.body"),
}));
"""
    )

    assert shown == {
        "version_one": "html",
        "version_two": "html",
        "other_action": "markdown",
        "bare_in_a_whole_action": "code",
    }
