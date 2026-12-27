"""`agac run` names, once each, the key that a staged file and an answer give twice."""

import json
import re
import shutil
from pathlib import Path

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
CONFIG = """name: twice
description: "keys given twice"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  record_concurrency: 2
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: classify
    intent: "Classify"
    model_vendor: lab
    model_name: lab-model
    schema: { label: string }
    prompt: $p.Summarize
    context_scope: { observe: [source.page_content] }
"""


def test_a_run_ends_well_and_names_the_key_of_the_file_and_of_the_answers(tmp_path):
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    project = root / "agent_actions.yml"
    project.write_text(
        project.read_text() + '\nendpoints:\n  lab: { url: "${LAB_URL}", auth: none }\n'
    )
    flow = root / "agent_workflow" / "twice"
    (flow / "agent_config").mkdir(parents=True)
    (flow / "agent_io" / "staging").mkdir(parents=True)
    (flow / "agent_config" / "twice.yml").write_text(CONFIG)
    rows = [json.dumps({"page_id": f"p{n}", "page_content": f"text {n}"}) for n in range(4)]
    (flow / "agent_io" / "staging" / "pages.json").write_text(
        "[" + ", ".join(row[:-1] + ', "page_id": "last"}' for row in rows) + "]"
    )

    with FakeEndpoint() as lab:
        lab.content = '{"label": "a", "label": "b"}'
        result = run_agac(root, "run", "-w", "twice", env={"LAB_URL": lab.base_url})

    output = " ".join(re.sub(r"[│╭╰─╮╯]", " ", result.stdout + result.stderr).split())
    assert result.returncode == 0, output
    assert len(lab.requests) == 4
    assert output.count('pages.json has the key "page_id" more than once') == 1, output
    assert output.count("An answer of action 'classify' has the key \"label\"") == 1, output
