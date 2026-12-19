## Findings from a spike: prompt tuning on agac today

I built a prototype tuning loop on top of the `agac` CLI, ran about 100 tuning runs offline, and tested the agac hooks that a real feature needs. No product code changed. The loop works, and the results answer most of the design decisions above. The prototype is in this folder (`tune_loop.py`, `sim_llm.py`, `tunerproj/`).

### How I tested without an API key

The sandbox mock answers from the schema, not from the prompt, so a prompt change only reshuffles random words. I wrote a **simulated model**: a local OpenAI-compatible server that agac calls with `model_vendor: llamafile` and `base_url` (the real provider path, real traces, real repair and judge). It has fixed, realistic faults that a better prompt removes: a category outside the list unless the prompt says "exactly one of", `medium` for a normal urgency, two-sentence summaries, thanking the customer, missed spam. Examples in the prompt are copied to similar messages. A long prompt dilutes attention. It also plays the `llm_judge` (with a reason for each fail, and one false positive) and the tuner.

**Main caveat:** the simulator decides which instructions work, so the numbers show how the loop behaves, not how much a real model gains. The next step is the same scripts against a real model (they need only a `base_url` and a key).

Task: `examples/csv_classify`, action `classify_message`, 20 records, gold labels from its `sandbox.yml` pins. Score = mean of the expect-rule pass rate and the gold-label accuracy.

### Results

**1. The loop works, and the tuned prompt also cuts repair cost.** One run (sample 3, holdout 5, failure-chosen sample, agac tuner action):

| Prompt | 16 unseen records, no repair | All 20, with repair | Model calls with repair |
|---|---|---|---|
| Current | 0.59 | 0.86 | 44 (2.2 per record) |
| Tuned on 3 records | **0.95** | **0.97** | **26 (1.3 per record)** |

**2. Choose the sample from failures, not at random.** 40 runs (4 tuners × 2 sample choices × 5 seeds):

| Sample | Held-back score | All 20, no repair | Calls with repair |
|---|---|---|---|
| Failure-chosen (one cheap pass over a pool, then greedy cover of distinct failures) | 0.53 → **0.85** | 0.56 → **0.93** | 44 → **26** |
| Random 3 | 0.53 → 0.77 | 0.56 → 0.83 | 44 → 30 |

A random 3 often holds only easy records, and it never saw spam.

**3. Rules generalize; copied examples overfit.** A tuner that only adds examples from the sample improved only those records: held-back 0.53 → 0.53. The held-back check rejected it in **10 of 10** runs. The safeguard works.

**4. "Perfect on the sample" is not a stop signal.** With model noise, a random sample reached a score of 1.0 in round 2 and stopped, yet scored 0.65 on all 20. Failure-chosen samples end below 1.0 and still generalize better.

**5. One or two rounds are enough.** Every run reached its best score in 1–2 rounds, then stayed flat. Larger samples help little: sample 10 vs 3 gives 0.96 vs 0.94 on all records, at more than 3 times the cost per round.

**6. The tuner must compress, not append.** With a tight attention budget, a tuner that merges rules and caps the length beat appending: held-back 0.88 vs 0.77, calls 28 vs 33. A long tuned prompt also weakens repair, because repair adds about 15 feedback lines.

**7. Break-even is about 20–50 records.** A tuning run costs about 20 calls (random sample) or 40 (failure-chosen, including the first pass), and saves 0.7–0.9 calls per record. On 200 records the net saving is about 120–140 calls. Under about 40 records, tuning pays only through quality.

### What I proved on the agac side

| Hook | Result |
|---|---|
| **One-run prompt override** at the hook `--model` uses (`config_pipeline.load_workflow_configs`, after `apply_model_overrides`) | Works in-process with no file edit; the traces show the new prompt in `compiled_prompt`; preflight still checks it. **But** the run stamps the real store, so the next plain run warns "edited since it completed". A tuning run needs **its own store**, as sandbox runs have `*.sandbox.db`. |
| **Template safety** | Agac refuses an added unobserved variable (0.4 s) and a Jinja syntax error (preflight). It **accepts a dropped variable** (`{{ source.message }}`): all 20 records ran blind and ended exhausted after every repair. The tuner must compare template variables itself (a Jinja-AST check; done in the prototype). |
| **The tuner as an agac LLM action** (`rewrite_prompt`, with custom `@expectation_check` rules `keeps_variables` and `max_lines`, `repair: auto`) | Works. The tuner dropped a variable on attempt 0; agac's own repair fixed it on attempt 1. The tuner gets traces, cost counting and repair for free. It matched the best hand-written tuner (held-back 0.86, calls 25) at 2–5 tuner calls per tuning run. |
| **Scoring stored answers** | `create_expectation_service_from_config(...).validate(...)` scores answers with no model call for deterministic rules; a judge fail keeps its reason in `outcome.detail`; `compose_repair_feedback` already writes the failure lines a tuner needs. |
| **`agac traces --diff A B --stats`** as the proposal report | Works across two labels, but it compares **final** answers after repair, which hides most of the gain (80% → 90%, not significant on 20 pairs). The cost difference (44 vs 26 calls) shows only in `--runs`. |

### Answers to the six decisions (from the evidence)

1. **Key or command:** both. `tune:` on the action marks what may be tuned; `agac tune` runs it, never `agac run`.
2. **Score:** expect-rule pass rate on the **first attempt** (no repair), plus gold labels when the workflow has them; report calls per record too. Count warn-level judge fails, since the tuner needs those reasons.
3. **What may change:** the whole template, but with a variable guard and a line budget. Marked sections can come later.
4. **Tuner model:** an agac LLM action, so it is configured, traced and sandbox-testable like any action. Default: the action's own vendor; a stronger model can be set once.
5. **Accept:** CLI `--accept` writes the block back into `prompt_store/`; the proposal must show held-back scores, calls per record, and say when the gain is not significant.
6. **Order:** one action at a time, in execution order (not tested in the spike; an upstream change changes the inputs of later actions).

### New requirements the spike found

- A **separate tuning store** and run label, so tuning never stamps or changes real state.
- **Failure-chosen sampling** with a first pass over a pool (the holdout picked first, never shown to the tuner).
- **Stop on no held-back gain** for 2 rounds, not on "perfect" on the sample; 3 rounds by default.
- A **template variable guard** before any scoring call.
- A **first-attempt view and a calls metric** in `agac traces --diff` (or in the tune report).
- A **line budget** in the tuner, because repair needs room in the prompt too.

### Follow-ups found on the way (not part of this feature)

- `validation/prompt_validator.py:99-102` warns "No prompt sections found" for any prompt file without a Markdown `#` heading, even when its `{prompt X}` blocks load. It should count the prompt blocks.
- A staging field named `action` is refused as a reserved name; a tuner input needs another name (`target_action`).

### Not tested yet

A real model; a workflow with several tuned actions; batch actions (tuning would call online); tasks other than classification.

---
_Generated by [Claude Code](https://claude.ai/code)_
