# Prompt tuning spike: notes

## Scoring (explorer 2)
- Verdict on record: content[action]["expect"]; to_record_dict: failed/skipped = error ids only; outcomes = all (warn incl).
  types.py:121-163. overall_pass false only on error-severity fail.
- Score stored answers offline: create_expectation_service_from_config(cfg["expect"], action_name, agent_config)
  (service.py:510) -> svc.validate(answer_without_expect, llm_context) -> SuiteResult. Deterministic rules need no model.
- Judge: build_judge_prompt (judge.py:31-53) -> model replies {"passed","reason"}; failing outcome.detail = reason
  (runner.py:146). votes>1: pass drops reasons. CachedJudge keyed (id, def hash, value hash, model).
  judge model = action vendor, params.model overrides model_name only (side_calls.py:35-107).
- Repair feedback: REPAIR_FEEDBACK_TEMPLATE / compose_repair_feedback(response, suite_result, hints) (repair.py:11-144);
  _failed_line "- id [warn]: detail (hint: ...)". Per record; join for many -> tuner input.
- Golden: no framework support; example pattern golden_check tool + seed $file:golden_*.json (7 examples).
- agac expect report [--json] [--fail-under N]: tallies stored verdicts (pass_rate per rule/action). No re-score.
- llm_context for context: refs only in prompt traces (get_prompt_traces).

## Prompt path (explorer 1)
- $wf.Name resolved at load: render_workflow._resolve_prompt_fields (191-234) -> PromptLoader.load_prompt_expanded
  (prompt/handler.py:199). Final template in action_config["prompt"] (POST-processed: alias header for as: includes,
  retrieve.<entry> rewritten to step names). Source block != config text when includes/retrieve.
- Render per record: TaskPreparer.prepare (task_preparer.py:80) -> PromptPreparationService._prepare_prompt_internal
  (prompt/service.py:380) -> _render_prompt_template (:498), StrictUndefined. context_block auto drops printed fields.
  MessageBuilder.build (message_builder.py:324).
- Traces: compiled_prompt, llm_context, response_text, model, attempt (0 + repairs), run_id, source_guid,
  answered_under.config_hash. TEMPLATE TEXT NOT STORED (hash only). read_traces(trace_store, TraceQuery(action, run)).
- Edit detection: prompt text IS in _compute_action_config_hash (executor.py:115-144). Next run: warns "edited since
  it completed", answers stand. --rerun ACT reanswers all (+readers). --rerun ACT --records FILE / --where = sample.
- One-run override hook: config_pipeline.load_workflow_configs after apply_model_overrides (:89-90): prompt already
  resolved there, preflight runs after -> swapped prompt is still checked. Needs post-load form (alias/retrieve).
  Side effect like --model: stamp changes; use sandbox store or scratch copy.
- Checks a rewritten prompt must pass: type checker refs vs producer schemas; _check_template_scope_coverage
  (namespaces in observe/passthrough); reads_not_upstream; find_unguarded_required_refs (warn). StrictUndefined.

## Sample runs + offline model (explorer 3)
- Existing fixture: tests/integration/fixtures/prompt_evaluation/ + test_the_prompt_evaluation_guide_runs.py:102-136
  (baseline --label, edit prompt_store, --rerun, traces --diff previous current --json).
- Mock answers seeded by md5(action:rendered_prompt) -> prompt edit = noise, no signal. Judge = sha256 < pass_rate.
  Scenario hooks (pin, break_rules, errors, records[].match) cannot see the prompt.
- Local model: model_vendor: llamafile + base_url: http://127.0.0.1:PORT/v1, no key; judge uses action vendor,
  params.model -> model_name (give model: judge). Declared endpoints refuse non-JSON calls -> judge fails: avoid.
  Do NOT use --sandbox (it swaps vendor to mock). AA_SKIP_ENV_VALIDATION=1 skips key checks.
- Request: one system msg in JSON mode with <|begin_of_user_instruction|>: PROMPT :<|end_of_user_instruction|>
  <|begin_of_text|>: CONTEXT :<|end_of_text|> + RULES; response_format json_schema; judge = one user msg, no
  response_format, expects {"passed","reason"} (text after "## Value under test").
- Server base: tests/_support/fake_endpoint.FakeEndpoint (answer(body, headers)), .start(port).
- --rerun A --records FILE refuses --model/--record-limit/--fresh. Cheapest loop: stage only sample, run once,
  then --rerun A --label vN. In-process: RunCommand(RunCommandArgs(...)).execute(project_root) (sandbox_check.py:236).
- Read back: agac records -A A --field content.A.expect; agac expect report --json; agac traces --diff.

## Experiment log
- exp1 compact, sample 3 (M-12,M-06,M-18), holdout 5, 5 rounds, seed 1: 28 s, ~30 agac runs.
  holdout 0.65 -> 0.917; all no-repair 0.562 -> 0.917; all with repair 0.863 -> 0.933, calls 44 -> 26 (-41%).
  Score oscillated 0.944/0.889: compact keeps only the latest judge reason; the judge false positive ("your")
  replaced the useful reason. Best-so-far kept the good prompt. Spam never learned (not in sample).
- m1 (40 runs: 4 tuners x random/failures x 5 seeds; sample 3, holdout 5, 5 rounds):
  failures-selected sample: holdout 0.53->0.85, all 0.56->0.93, calls 44->26 (probe costs ~15 calls, no repair).
  random sample: holdout 0.53->0.77, all 0.56->0.83, calls 44->30.
  examples-only tuner: holdout no gain (0.53->0.53), all +0.04..0.10 only on the tuned records -> holdout REJECTED 10/10.
  compact/accumulate/append equal here: prompt stayed ~21 lines < dilution budget 28. No run made all-records worse.
- m2 (append/accumulate x sample 3/6/10, failures, 8 rounds): converges in 1-2 rounds, then flat -> stop rule
  "no gain for 2 rounds". Sample 10 vs 3: holdout 0.895 vs 0.884, all 0.962 vs 0.938, but WITH repair 0.949 vs 0.954:
  long tuned prompt (28-29 lines) + repair feedback (~15 lines) passes the attention budget -> repair weaker.
- m3 noise (SIM_NOISE=0.15, accumulate): failures: hold 0.48->0.83, all 0.55->0.90; random: hold 0.48->0.73, all 0.80.
  Winner's curse: random seed 1 hit sample score 1.0 at round 2 (stopped) but all = 0.646. "Perfect on the sample"
  is not a quality signal; failure-chosen samples start ~0.25, end < 1.0, generalize better.
- m4 dilution (SIM_DILUTION_LINES=16, sample 6, failures, max-lines 16): budget tuner (merged hints, 1 line per judge
  rule, <=2 examples, line cap) hold 0.54->0.88, all 0.56->0.91, rep 0.72->0.89, calls 50->28, 19 lines;
  append/accumulate hold 0.77, all 0.86, rep 0.86, calls 33, 24-25 lines. Repair itself weak under tight budget
  (current+repair 0.72 vs 0.86): repair feedback lengthens the prompt.

## agac-side proofs
- One-run prompt override via the apply_model_overrides hook (override_probe.py): prompt_store untouched, traces
  compiled_prompt = tuned prompt (26 calls). Next plain run warns "edited since it completed (action config)":
  the override stamps the real store -> tuning needs its own store (like *.sandbox.db).
- Bad rewrites: added unobserved var -> refused early (0.4 s); Jinja syntax error -> preflight refuses (0 calls);
  DROPPED var ({{ source.message }}) -> ACCEPTED, all 20 run blind and end exhausted after repairs (1 min).
  -> the tuner must check variables itself (jinja2.meta).
- Break-even (m1, accumulate): random: tuning ~20 calls, saves 0.69 calls/rec, break-even 19-40 recs, net +118 on 200;
  failures: ~41 calls (incl. probe), saves 0.90/rec, break-even 34-48, net +139 on 200. <40 records: quality only.
- traces --diff prompt-current prompt-tuned --stats works across two labels in one store, but compares FINAL answers
  (after repair): rule.all 80% -> 90%, nothing significant on 20 pairs (BH). Cost (44 vs 26 calls) only in --runs.
  Hooks: a first-attempt view (attempt 0) and a calls/repair-rounds metric; proposal must state significance honestly.

## Tuner as an agac action (tunerproj)
- rewrite_prompt LLM action (model tuner), observe target_action/template/failures/gold/must_keep; expect: custom
  @expectation_check keeps_variables (params must_keep) + max_lines; repair auto, on_exhausted fail.
- Staging field "action" is reserved (agac refuses: reserved namespace names) -> target_action.
- PromptValidator warns "No prompt sections found in file 'tuner.md'" but the prompt resolves (false warning? check).
- Attempt 0 dropped Channel line -> keeps_variables failed -> repair -> attempt 1 valid. Tuner calls traced like any action.
- One round: unseen 16 recs 0.589 -> 0.953; all 20 with repair 0.863 -> 0.971, calls 44 -> 26.
- FOLLOW-UP BUG: validation/prompt_validator.py:99-102 warns "No prompt sections found" when the file has no
  Markdown '#' heading (_PROMPT_SECTION_PATTERN), even though its {prompt X} blocks load. Should test prompt_ids_in_file.
- m5 (agac tuner vs budget, failures/random, 5 seeds, 3 rounds): agac/failures hold 0.53->0.857, all 0.94, rep 0.933,
  calls 44->24.8; budget/failures 0.85 / 0.927 / 0.943 / 26. agac/random 0.78 / 0.85. Tuner calls 2-5 per tuning run.
