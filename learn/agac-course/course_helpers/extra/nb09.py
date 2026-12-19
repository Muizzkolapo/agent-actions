"""Helpers of notebook 09, the checkpoint project: the scaffold, the model solution, the grader.

The project sorts twelve short reviews of a kettle sold by a small online shop. The
scaffold writes every file except five gaps in the workflow and the prompt. ``build``
fills each gap with your answer, or with the model solution when your answer is None,
and says which one it used.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.shell import agac
from course_helpers.workspace import write_files

WORKFLOW = "reviews"
WORKFLOW_FILE = f"agent_workflow/{WORKFLOW}/agent_config/{WORKFLOW}.yml"

REVIEWS = [
    ("R-01", 5, "The kettle boils fast and looks great on my counter. Very happy."),
    ("R-02", 1, "It arrived two weeks late and the box was crushed."),
    ("R-03", 2, "The lid broke after one month. Poor quality for the money."),
    ("R-04", 4, "Good kettle, quiet and quick. The handle gets a bit warm."),
    ("R-05", 3, "Nice design, but it costs more than similar kettles."),
    ("R-06", 1, "I wrote to support three times and nobody answered."),
    ("R-07", 5, "Perfect. Delivery was next day and it works well."),
    ("R-08", 2, "The cable is too short and the base wobbles."),
    ("R-09", 3, "Works fine, but the price went up a week after I bought it."),
    ("R-10", 5, "Best kettle I have owned. The temperature setting is great."),
    ("R-11", 4, "Solid build. Support helped me register the warranty quickly."),
    ("R-12", 3, "It boils well but the courier left it in the rain."),
]

POLICY = """\
# The shop's rules for reviews. The workflow reads them as seed data.
queues:
  delivery: Logistics
  quality: Product team
  price: Pricing
  support: Customer care
reply_rules:
  max_words: 40
  tone: "Warm and short. Thank the customer and say what happens next."
"""

ROUTE_TOOL = '''\
from agent_actions import udf_tool


@udf_tool()
def route_review(data: dict) -> dict:
    """The team that follows up a review, read from the shop's policy by its topic."""
    return {"queue": data["seed"]["policy"]["queues"][data["rate"]["topic"]]}
'''

SCENARIO = """\
# The mock answers rate; these pins fix its sentiment from the stars, so the counts
# below do not depend on the wording of your prompt.
seed: 7
records:
  - {match: {source.stars: 5}, actions: {rate: {pin: {sentiment: positive}}}}
  - {match: {source.stars: 4}, actions: {rate: {pin: {sentiment: positive}}}}
  - {match: {source.stars: 3}, actions: {rate: {pin: {sentiment: mixed}}}}
  - {match: {source.stars: 2}, actions: {rate: {pin: {sentiment: negative}}}}
  - {match: {source.stars: 1}, actions: {rate: {pin: {sentiment: negative}}}}
"""

EXPECTED = """\
# What a correct workflow gives on the twelve reviews under sandbox.yml.
exit_code: 0
scenario: {errors: 0, rules_broken: 0}
actions:
  rate: {status: completed, success: 12}
  sentiment_mix: {status: completed, success: 12}
  route_review: {status: completed, success: 12}
  draft_reply: {status: completed, success: 7, guard_skipped: 5, failed_checks: 0}
"""

PROMPTS = """\
{prompt Rate}
Read this product review of a kettle.

Stars: {{ source.stars }}
GAP 1

Give the sentiment (positive, mixed or negative) and the main topic (delivery, quality,
price or support).
{end_prompt}

{prompt Draft_Reply}
Write a public reply to this review.

Sentiment: {{ rate.sentiment }}, topic: {{ rate.topic }}
Review: {{ source.text }}
The team that follows up: {{ route_review.queue }}

Rules: {{ seed.policy.reply_rules.tone }} At most {{ seed.policy.reply_rules.max_words }} words.
{end_prompt}
"""

WORKFLOW_TEMPLATE = """\
name: reviews
description: "Sort kettle reviews and draft public replies"
version: "0.1.0"

defaults:
  json_mode: true
  model_vendor: agac-provider
  model_name: mock
  data_source:
    type: local
    folder: ./staging
    file_type: [json]
  context_scope:
    seed:
      policy: $file:shop_policy.yml

actions:
  - name: rate
    intent: "Give each review a sentiment and a topic"
    prompt: $reviews.Rate
    schema: rating
    context_scope:
      observe: [source.stars, source.text]

  - name: sentiment_mix
    kind: tool
    impl: agac.check_distribution
    granularity: file
    intent: "No sentiment holds more than 60% of the reviews"
    dependencies: [rate]
    args: {field: rate.sentiment, max_share: 0.6}
    context_scope:
      observe: [rate.sentiment]

  - name: route_review
GAP 2
    intent: "Pick the team that follows up, from the policy"
    dependencies: [rate]
    schema: routing
    context_scope:
      observe: [rate.topic, seed.policy]

  - name: draft_reply
    intent: "Draft a public reply to each review that is not positive"
GAP 3
    prompt: $reviews.Draft_Reply
    schema: reply
GAP 4
    context_scope:
      observe: [rate.sentiment, rate.topic, route_review.queue, source.text]
      passthrough: [source.id]
GAP 5
"""

GAPS = {
    1: ("prompt_store/reviews.md", "", "The line of the prompt Rate that gives the model the review's text"),
    2: (WORKFLOW_FILE, "    ", "The two lines that make route_review run the Python function route_review"),
    3: (WORKFLOW_FILE, "    ", "The line that names the actions draft_reply reads"),
    4: (WORKFLOW_FILE, "    ", "A guard: draft_reply runs only for a review that is not positive; the others go on unchanged"),
    5: (WORKFLOW_FILE, "    ", "An expect: block: a reply has at most 40 words; a longer one is asked again, with a hint"),
}

SOLUTION = {
    1: "Review: {{ source.text }}",
    2: "kind: tool\nimpl: route_review",
    3: "dependencies: [rate, route_review]",
    4: "guard: {condition: \"rate.sentiment != 'positive'\", on_false: skip}",
    5: ("expect:\n  repair: auto\n  expectations:\n"
        "    - {id: reply_short, type: word_count_between, field: reply, params: {max: 40},\n"
        "       hint: \"Cut the reply to at most 40 words.\"}"),
}


def scaffold(root: Path) -> Path:
    """Write the project without its gaps' answers; return *root*."""
    io = f"agent_workflow/{WORKFLOW}"
    write_files(root, {
        "agent_actions.yml": "project_name: kettle_reviews\nschema_path: schema\nseed_data_path: seed_data\n",
        f"{io}/agent_io/staging/reviews.json": [{"id": i, "stars": s, "text": t} for i, s, t in REVIEWS],
        "seed_data/shop_policy.yml": POLICY,
        "schema/reviews/rating.yml": ("name: rating\nfields:\n"
                                      "  - {id: sentiment, type: string, enum: [positive, mixed, negative], required: true}\n"
                                      "  - {id: topic, type: string, enum: [delivery, quality, price, support], required: true}\n"),
        "schema/reviews/routing.yml": "name: routing\nfields:\n  - {id: queue, type: string, required: true}\n",
        "schema/reviews/reply.yml": "name: reply\nfields:\n  - {id: reply, type: string, required: true}\n",
        "tools/reviews/route.py": ROUTE_TOOL,
        "sandbox.yml": SCENARIO,
        "sandbox_expected.yml": EXPECTED,
    })
    (root / "templates").mkdir(exist_ok=True)
    return root


def template(gap_file: str) -> str:
    """The scaffold's text of the workflow or the prompt file, with its GAP lines."""
    return WORKFLOW_TEMPLATE if gap_file == WORKFLOW_FILE else PROMPTS


def build(root: Path, answers: dict[int, str | None], quiet: bool = False) -> list[list[str]]:
    """Fill each gap with *answers*[n], or the model solution when it is None; write the files."""
    texts = {WORKFLOW_FILE: WORKFLOW_TEMPLATE, "prompt_store/reviews.md": PROMPTS}
    used = []
    for n, (path, indent, what) in GAPS.items():
        mine = answers.get(n)
        text = SOLUTION[n] if mine is None else textwrap.dedent(mine).strip("\n")
        texts[path] = texts[path].replace(f"GAP {n}", textwrap.indent(text, indent), 1)
        used.append([f"GAP {n}", what, "model solution" if mine is None else "your answer"])
    write_files(root, texts)
    return used


def grade(root: Path, scenario: str | None = None, show: bool = True):
    """Run ``agac sandbox check`` against sandbox_expected.yml; return the Result."""
    args = ["sandbox", "check", "-w", WORKFLOW] + (["--scenario", scenario] if scenario else [])
    result = agac(*args, cwd=root, show=False)
    if show:
        table = result.out[result.out.find("Sandbox check of"):].strip() or result.text.strip()[-800:]
        print(f"$ {result.command}\n... (the run's own output is not shown)\n{table}\n[exit code {result.code}]")
    return result


def has_reply_rule(root: Path) -> bool:
    """Whether draft_reply will run a word_count_between rule with max 40 (``agac expect list --json``)."""
    result = agac("expect", "list", "-w", WORKFLOW, "-A", "draft_reply", "--json", cwd=root, show=False)
    if result.code != 0:
        return False
    rules = [r for a in json.loads(result.out)["actions"] for r in a["rules"]]
    return any(r["type"] == "word_count_between" and r["params"].get("max") == 40 for r in rules)


def rubric(root: Path, check_result) -> list[list[str]]:
    """The rubric rows, each with a mark read from the sandbox check and the project."""
    rows = check_result.text.splitlines()

    def holds(label: str) -> bool:
        return any(line.strip().startswith("✓") and label in line for line in rows)

    marks = [
        ("The workflow loads and runs (prompt, references, dependencies)", "exit code row", holds("exit code")),
        ("Code decides the team: route_review is a tool action", "route_review success 12", holds("route_review success")),
        ("The guard skips the 5 positive reviews and keeps them", "draft_reply guard_skipped 5", holds("draft_reply guard_skipped")),
        ("Every reply passes its rules", "draft_reply failed_checks 0", holds("draft_reply failed_checks")),
        ("The 40-word rule is declared on draft_reply", "agac expect list", has_reply_rule(root)),
    ]
    return [[what, how, "✔" if ok else "✘"] for what, how, ok in marks]


def workflow_diagram():
    nodes = [
        Node("in", "12 reviews\n(staging)", "data"),
        Node("rate", "rate\n(sentiment, topic)", "llm"),
        Node("mix", "sentiment_mix\n(check tool)", "check"),
        Node("route", "route_review\n(record tool)", "tool"),
        Node("guard", "guard: not positive", "gate"),
        Node("reply", "draft_reply\n(≤ 40 words)", "llm"),
    ]
    edges = [Edge("in", "rate"), Edge("rate", "mix"), Edge("rate", "route"), Edge("route", "guard"),
             Edge("guard", "reply", "7 reviews")]
    return flow(nodes, edges, title="The workflow you complete",
                note="The policy (seed data) gives the teams and the reply rules; the mock answers both LLM actions.")
