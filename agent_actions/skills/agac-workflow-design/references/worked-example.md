# Worked Example: Release Notes

The design method of this skill, applied to one task from start to end. The result is a small workflow that passes `agac run --sandbox` with no API key.

The same files are the example project `examples/release_notes` in the agent-actions repository, and a test of agent-actions runs it offline.

## The task

> For each merged pull request, write a release note that a user who does not read code can follow. Leave out internal changes. Publish the notes of a release as one Markdown file.

## The decisions, step by step

| Step | Decision | Why |
|---|---|---|
| 1. Outcome | One `RELEASE_NOTES.md` file for each input file, with a headline and a body for each user-facing change | The reader is a user, so the note says what changed for them, not in the code |
| 2. Record | One merged pull request: its `title` and `description`, from a JSON file in `staging/` | A pull request is the unit that changes or not; dozens per release |
| 3. Units of outcome | (a) the type of the change and its impact on users, (b) a note for a feature, (c) a note for a fix, (d) a check that the headlines vary, (e) the published file | Classify and write are separate decisions, and a feature note and a fix note are written differently |
| 4. Kind of each step | (a) LLM, (b) LLM, (c) LLM, (d) the shipped check tool `agac.check_distinct`, (e) a file tool that is a sink | Writing needs a model. Comparing headlines and writing a file are code |
| 5. Context | (a) reads the title and description. (b) and (c) read only the summary and the impact that (a) distilled | The description can be long and full of code words; the writers need the distilled meaning only |
| 6. Control flow | A router on the change type: features to (b), fixes to (c), internal changes filtered. A join gathers (b) and (c) as `notes` | Each record takes exactly one path, and the paths meet again before the check and the sink |
| 7. Checks | (a) an `accepted_values` rule with repair. (b) and (c) a length rule with repair. (d) checks across the notes of the file, and warns | Each check sits where its fault starts. A rule on one note cannot see that all headlines open the same way |
| 8. Cost and scale | Three LLM calls at most per record (one classify, one write, plus repair rounds), online | Dozens of records per release: online is fast enough; switch to batch for a large backlog |
| 9. Test and compare | `agac run --sandbox` first; label the first real run `baseline`; compare each prompt change with `--stats` | The sandbox proves the wiring; only real runs prove the notes |

## The graph

```mermaid
flowchart LR
    S[pull request] --> A[summarize_change]
    A --> R{by_type}
    R -->|feature| F[write_feature_note]
    R -->|fix| X[write_fix_note]
    R -->|internal| D[filtered]
    F --> J[notes: join]
    X --> J
    J --> C[headlines_vary: check]
    C --> P[publish: sink]
```

## The workflow

`agent_workflow/release_notes/agent_config/release_notes.yml`:

```yaml
name: release_notes
description: "Turn merged pull requests into release notes"

defaults:
  json_mode: true
  model_vendor: agac-provider   # the offline mock; set your own vendor and model to use a real LLM
  model_name: mock
  data_source:
    type: local
    folder: ./staging
    file_type: [json]

actions:
  - name: summarize_change
    intent: "Distil one pull request into its type, its user impact and a short summary"
    prompt: $release_notes.Summarize_Change
    schema: change_summary
    context_scope:
      observe: [source.title, source.description]
    expect:
      repair: auto
      max_iterations: 2
      expectations:
        - id: type_is_known
          type: accepted_values
          field: change_type
          params: { values: [feature, fix, internal] }
          hint: "change_type must be feature, fix or internal."

  - route: by_type
    on: summarize_change.change_type
    cases:
      feature: [write_feature_note]
      fix: [write_fix_note]
    default: filter                      # internal changes get no note

  - name: write_feature_note
    intent: "Write the release note of a new feature"
    prompt: $release_notes.Write_Feature_Note
    schema: note
    context_scope:
      observe: [summarize_change.summary, summarize_change.user_impact]
    expect:
      repair: auto
      expectations:
        - { id: body_length, type: word_count_between, field: body, params: { min: 15, max: 80 } }

  - name: write_fix_note
    intent: "Write the release note of a bug fix"
    prompt: $release_notes.Write_Fix_Note
    schema: note
    context_scope:
      observe: [summarize_change.summary, summarize_change.user_impact]
    expect:
      repair: auto
      expectations:
        - { id: body_length, type: word_count_between, field: body, params: { min: 15, max: 80 } }

  - join: notes
    of: [write_feature_note, write_fix_note]

  - name: headlines_vary
    kind: tool
    intent: "Check that the headlines do not all open the same way"
    impl: agac.check_distinct
    granularity: file
    dependencies: [notes]
    args: { field: notes.headline, first_words: 3, min_ratio: 0.8, on_fail: warn }
    context_scope:
      observe: [notes.headline]

  - name: publish
    kind: tool
    impl: publish_notes
    granularity: file
    terminal: true
    dependencies: [headlines_vary]
    intent: "Write the notes to one Markdown file"
    args: { output_dir: release }
    context_scope:
      observe: [notes.headline, notes.body, headlines_vary.passed]
```

`required: true` on each field that a later prompt reads is a design decision too: without it, `agac inspect` warns that the writers read fields that `summarize_change` does not guarantee.

## The schemas

`schema/release_notes/change_summary.yml`:

```yaml
name: change_summary
fields:
  - id: change_type
    type: string
    required: true
    description: "feature, fix or internal"
  - id: user_impact
    type: string
    required: true
  - id: summary
    type: string
    required: true
```

`schema/release_notes/note.yml`:

```yaml
name: note
fields:
  - id: headline
    type: string
    required: true
  - id: body
    type: string
    required: true
```

`change_type` is a plain string, not an `enum`. With `default: filter`, a router refuses an `enum` value that has no case, and `internal` has no case: it is the value the router filters. The `accepted_values` rule keeps the values known instead, and repairs a reply that uses another word.

## The prompts

`prompt_store/release_notes.md`:

```markdown
{prompt Summarize_Change}
Read this merged pull request.

Title: {{ source.title }}
Description: {{ source.description }}

Decide its change_type: feature (users can do something new), fix (something users
saw is no longer broken) or internal (users see no change). State the user impact in
one sentence, and summarize the change in at most two sentences.
{end_prompt}

{prompt Write_Feature_Note}
Write a release note for a new feature, for users who do not read code.

Summary: {{ summarize_change.summary }}
User impact: {{ summarize_change.user_impact }}

The headline names what users can now do. The body says how to use it, in 15 to 80 words.
{end_prompt}

{prompt Write_Fix_Note}
Write a release note for a bug fix, for users who do not read code.

Summary: {{ summarize_change.summary }}
User impact: {{ summarize_change.user_impact }}

The headline names what works again. The body says what users saw before, in 15 to 80 words.
{end_prompt}
```

## The sink

`tools/release_notes/publish.py`. A FILE tool reads the observed fields as flat keys (`item["headline"]`), and its `args` arrive as keyword arguments:

```python
from pathlib import Path
from typing import Any

from agent_actions import udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def publish_notes(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    lines = [f"## {item['headline']}\n\n{item['body']}\n" for item in data]
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "RELEASE_NOTES.md").write_text("\n".join(lines), encoding="utf-8")
    return data
```

## Run it offline

```bash
agac inspect -w release_notes          # the graph and the pre-flight
agac run -w release_notes --sandbox    # the offline mock answers each LLM action
```

The router's line counts the records of each case, and the sandbox run ends with each action complete:

```text
  ✓ by_type  3 records in 0.0s — feature 0, fix 3
  ...
  ✓ notes  3 records in 0.0s
  ✓ headlines_vary  3 records in 0.0s
  ✓ publish  3 records in 0.1s
```

The mock answers at random, so which case each record takes changes from run to run, and the notes read as nonsense. The run proves the wiring: every action reads only what it depends on, the router has a case for each value it sees, and the sink writes its file. To pin the counts for CI, write a `sandbox_expected.yml` and run `agac sandbox check -w release_notes`.

## Then make each change measurable

1. Run on real records with a label: `agac run -w release_notes --label baseline --record-limit 30`.
2. Change one prompt, for example ask for shorter headlines, and run again: `agac run -w release_notes --rerun write_fix_note --label short_headlines --record-limit 30`.
3. Compare: `agac traces -w release_notes -A write_fix_note --diff baseline short_headlines --stats`. The table tests the length of `headline` and `body`, the pass rate of the `body_length` rule, and the answer itself.
4. Keep the change only when the metric you aimed at moved and nothing with a direction got worse.
