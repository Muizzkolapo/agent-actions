# Tune Manifest

`agac tune`: tune one LLM action's prompt on a few records of its last run. The sample is chosen from the last run's verdicts, a tuner model rewrites the prompt from the failures, and held-back records decide whether the best rewrite beats the current prompt. Each scoring run answers its records in a copy of the store, loading only the action and what it reads. Nothing in `prompt_store/` changes until `--accept`.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `override.py` | Module | What a tuning run changes in the workflow it loads, held for the config pipeline (`tuning_run(TuneOverride)`): `keep_only(user_agents)` loads the tuned action and its ancestors only, so nothing that reads it runs; `apply(action_configs)` puts the prompt under test on the action, sets `run_mode: online`, drops `judge_mode`, and for a scoring run sets `repair: none` (`structural: retry`, `on_exhausted: return_last`); with `judge_votes` it writes the action's resolved rules (`TuneOverride.rules`, from its inline list, suite or schema) inline, each `llm_judge` rule voting at least that often. Outside a tuning run both do nothing. | `workflow.config_pipeline` |
| `TuneOverride` | Class | The action, the prompt under test, the actions to keep, `repair`, `judge_votes`. | - |
| `guard.py` | Module | `template_variables(template)`: the dotted paths and bare names a Jinja template reads (raises on a template that does not parse). `rewrite_problems(original, rewritten)`: why a rewrite cannot replace the original (empty, does not parse, drops or adds a variable); empty when it can. | `jinja2` |
| `scoring.py` | Module | `score_records(rows, action, record_ids, rule_count, gold=, key_field=)`: a `Score` of the asked records from what a store holds. Only error-level rule outcomes that ran count; a record with no answer fails every rule (`NO_ANSWER_RULE`, `rule_count` rules) and every gold field. `Score.value` is the rule pass rate, averaged with the gold accuracy when gold is given, rounded to 9 places so equal scores compare equal. `stored_rows`, `answered_rows`, `record_key` (the record's `source.<key_field>`, else its id), `error_outcomes`. | `storage` |
| `sample.py` | Module | `choose_records(backend, action, sample, holdout, seed=, gold=, key_field=)`: the `Selection`. The sample is a greedy cover of the failure kinds of the last run (failed error rules, a repaired current answer, gold misses), filled with other records; the held-back records are the rest, in a seeded random order. Refuses (`TuneError`) when the action has fewer answered records than both need. | `storage`, `traces` |
| `evaluate.py` | Module | `evaluate(workspace, template, record_ids, label, repair=, judge_votes=, folder_name=, fresh=)`: one scoring run in `<tune folder>/runs/<folder_name or label>/`. With `fresh` (the default) it copies the store (`snapshot_store`, SQLite backup) and status file there; with `fresh=False` it runs in the copy an earlier run made, so the rounds share `runs/sample/` (`SAMPLE_DIR`) and the two held-back runs `runs/holdout/` (`HOLDOUT_DIR`), each under its label. It writes the record ids and runs the filtered rerun (`cli.run.rerun_selected_records`, with `Workspace.user_code` as `-u`) inside `sandbox.isolated_output` and `override.tuning_run`, printing to `<label>.log`. The isolated output writes none of the workflow's declared `outputs:`. Reads back the run's `Score` (only records with an answered trace in this run count as answered: a failed call leaves the row an earlier run stored), its calls per kind (`usage_tracker.stored_usage`) and each record's first-attempt context. In a sandbox run it follows `scoped_scenario` (the project's scenario cut to the loaded actions, else the `happy` preset) and clears the mock's attempt counts for the asked records. `Workspace` holds the paths, the kept actions, the rule count and the gold labels. | `cli.run`, `config.sandbox`, `storage`, `traces` |
| `tuner.py` | Module | `rewrite_with_model(template, evaluation, ask=, hints=, output_fields=, gold_fields=)`: the tuner prompt (`tuner_prompt`: the template, the output fields, `failure_report` with each failed record's input, answer, failed rules with hints and expected gold values), the reply read by `parse_reply`, the rewrite checked by `guard.rewrite_problems` and asked once more with the reason (`ATTEMPTS`). `model_asker(action_config, action, tuner_model)` sends it with the action's vendor as structured output (`tuner_config`: `REWRITE_SCHEMA`, `json_mode: true`, and none of the action's answer limits: `max_tokens` (a Claude action keeps one above the 4096 that agac sends for none), `stop` and their `vendor_params` forms, nor its seed, nor its `reasoning` level when the tuner has a model of its own, where only `off` stays), counted as `tuner`. `rewrite_by_rules` is the sandbox tuner: one line per failed rule (its hint, else its id and reason) under a heading it replaces each round. | `llm.realtime`, `output.response` |
| `loop.py` | Module | `prepare(project_root, workflow, action, settings)`: loads the workflow read-only in a scratch `isolated_output` folder (a load writes a manifest where runs keep it), resolves the action's rules (`resolved_rules`: inline list, suite or schema, each with the id its outcomes carry) for the rule count, the judge count, the hints and the held-back votes, refuses an action that cannot be tuned (unknown, not `llm`, no prompt, no `expect:`, no error-level rule, no answers or no store), chooses the records and builds the `Workspace` (`ancestors` gives the kept actions; `TuneSettings.user_code` is the `-u` tools folder, for the load and the runs). `tune(prepared, settings, ask=, say=)`: round 0 scores the current prompt on the sample; each round rewrites the best prompt so far and scores it; it stops at `target`, after two rounds without gain, or on a refused rewrite. A best prompt equal to the current one is `unchanged` with no held-back run; else both run on the held-back records with `holdout_votes` judge votes and the verdict is `better` only when the tuned prompt scores higher. Returns the proposal dict. `retrieve_entries(action, configs)` gives the action's retrieve entries and their steps (`builtin.retrieve_steps_of`: a version such as `score_1` has the steps of `score`). `prompt_block(project_root, template, steps)` finds the block from the loaded prompt, else from the prompt with each step written back as `retrieve.<entry>` (`config.retrieve.written_prompt`), as a block may name a step itself; the proposal's `current_prompt` and `tuned_prompt` are written in the form that matched (`Prepared.written_steps`; written back when no block holds the prompt), and `--accept` compares that form with the block, while the scoring runs use the loaded text. `most_calls` gives the `--dry-run` estimate; `tuner_model` comes from the flag, else `tuner_model:` in `agent_actions.yml`, else the action's model. | `config`, `storage`, `llm.providers.tools` |
| `report.py` | Module | `list_tunings(project_root)`: every `proposal.json` under each `agent_io/tune/` and `agent_io/sandbox/tune/` (found with `find_project_dirs`), the newest first, each with `sandbox`, `folder`, the `diff`, the `accept_command` (`null` for a sandbox tuning, which `--accept` refuses) and `comparable` (it has a held-back check and the store that holds both held-back runs exists). A proposal that does not parse or has another `schema_version` is left out with a warning. `tuning_folder(project_root, workflow, action, in_sandbox)` and `holdout_store(folder, workflow, in_sandbox)` find the store the dashboard compares. | `utils.file_handler` |
| `proposal.py` | Module | `write_proposal(folder, proposal)` writes `proposal.json` (`SCHEMA_VERSION`), `prompt.txt` and `diff.txt`; `read_proposal`. `find_prompt_source(project_root, template)`: the one prompt_store block whose text is the prompt, else None. `accept(project_root, folder)` writes the tuned prompt into that block (`replace_block`) and stamps `accepted_at`; it refuses a sandbox proposal (the mock's answers do not depend on the prompt), a verdict other than `better`, a prompt with no single source block, and a block that changed since the tuning. | `prompt.handler` |
| `errors.py` | Module | `TuneError`: a refusal whose message names the fix; `agac tune` prints it and exits 1. | - |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `prepare` | `agent_io/store/{workflow}.db` | Reads (the last run's answers, verdicts and traces) | - |
| `prepare` | `agent_actions.yml` | Reads | `tuner_model` |
| `prepare` | `agent_config/{workflow}.yml` | Reads (the action's prompt, `expect:` and dependencies) | `expect` |
| `evaluate` | `agent_io/tune/{action}/runs/sample/`, `runs/holdout/` | Writes (a copy of the store and status file, the run's logs, `<label>.log`, `records.txt`) | - |
| `list_tunings` | `agent_io/tune/{action}/proposal.json`, `diff.txt` | Reads | - |
| `scoped_scenario` | `sandbox.yml`, `sandbox.{workflow}.yml` | Reads; writes the cut copy to `scenario.yml` in the run folder (`agent_io/sandbox/tune/{action}/runs/sample/`, `runs/holdout/`) | - |
| `write_proposal` | `agent_io/tune/{action}/proposal.json`, `prompt.txt`, `diff.txt` | Writes | - |
| `accept` | `prompt_store/{workflow}.md` | Writes (the body of the prompt's block) | - |

A sandbox tuning (`--sandbox`) reads `agent_io/store/{workflow}.sandbox.db` and writes under `agent_io/sandbox/tune/{action}/`.

## Dependencies

| Module | Direction | Description |
|--------|-----------|-------------|
| `cli` | inbound | `agac tune` (`cli/tune.py`) calls `prepare`, `tune`, `write_proposal` and `accept` |
| `tooling.docs` | inbound | The docs server's `/api/tune` calls `report.list_tunings`; `/api/compare?tune=1` reads `report.holdout_store` |
| `workflow.config_pipeline` | inbound | `load_workflow_configs` calls `override.keep_only` and `override.apply` |
| `cli.run` | outbound | `evaluate` runs `rerun_selected_records` |
| `config.sandbox` | outbound | `isolated_output`, `store_file`, `run_dir`, `scenario_choice`, `forget_attempts` |
| `storage` | outbound | `SQLiteBackend` (read-only reads, the attempt-count reset) |
| `traces` | outbound | `read_traces`, `TraceQuery` for repairs, contexts and the run's id |
| `llm` | outbound | `ClientInvocationService.invoke_client`, `usage_tracker.counted_as` and `stored_usage` |
| `prompt` | outbound | `PromptLoader` finds and reads the prompt's block |
| `config.retrieve` | outbound | `loop.prompt_block` and the proposal's prompts write each retrieve step back as `retrieve.<entry>` (`written_prompt`) |
| `llm.providers.tools` | outbound | `loop.retrieve_entries` finds the action's retrieve steps with `builtin.retrieve_steps_of` |

## Notes

- The tuner never sees or changes the `expect:` rules or the gold labels, only their verdicts.
- A scoring run reads first answers (repair off); the proposal's held-back scores are first-answer scores too.
- Usage is counted per run in the copy's store; `proposal.json` sums it per kind across the runs, with the tuner's own calls.
