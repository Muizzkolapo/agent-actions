# Prompt tuning spike

A prototype of the prompt tuning idea in #2052. It is a record of an experiment, not
product code: nothing in `agent_actions/` imports it, and the tests do not run it.

The loop tunes the prompt of one LLM action on a few records, then checks the result on
records it did not see:

1. Run the action on a small sample and score each answer with the action's own `expect`
   rules (and gold labels, if you give them).
2. Give the failures to a tuner, which rewrites the prompt.
3. Repeat for a few rounds and keep the best prompt.
4. Check the best prompt on held-back records. Accept it only if it is better there.
5. Run the current and the tuned prompt on every record, with and without repair, and
   compare the scores and the model calls.

Each evaluation runs `agac run --fresh` in its own copy of the project, so the runs never
share a store.

The results are in [FINDINGS.md](FINDINGS.md), which is also posted on #2052. The results of the same loop on a real OpenAI model are in
[REAL_MODEL_RESULTS.md](REAL_MODEL_RESULTS.md). The working
notes (which agac code each step uses) are in [NOTES.md](NOTES.md).

## Files

| File | What it does |
|---|---|
| `tune_loop.py` | The loop. Writes `log.json`, `tuned_prompt.txt` and `diff.txt` to `--out` |
| `sim_llm.py` | A simulated model: a local OpenAI-compatible server with faults that a better prompt removes. It also plays the judge and a rule-based tuner |
| `simproj/` | `examples/csv_classify` cut down to `classify_message`, pointed at the simulated model |
| `tunerproj/` | The tuner as an agac workflow: one LLM action with an `expect` rule that refuses a rewrite that drops a template variable |
| `gold.json` | Gold labels for the 20 messages (from the `sandbox.yml` pins of `examples/csv_classify`) |
| `template_guard.py` | Lists the variables a template reads, and the ones a rewrite drops or adds |
| `override_probe.py` | Runs one workflow with a prompt that replaces the stored one, in-process, with no file edit |
| `matrix.py`, `summarize.py` | Run `tune_loop.py` over a grid of options, then print a table of the results |

## Run it

Run from this folder, with the project's virtual environment active.

```bash
export AA_SKIP_ENV_VALIDATION=1
python sim_llm.py 8099 &          # the simulated model

python tune_loop.py --project simproj --workflow csv_classify \
    --action classify_message --prompt-name Classify_Message --gold gold.json \
    --sample 3 --holdout 5 --rounds 2 --select failures --tuner agac --out runs/exp1
```

- `--tuner`: `compact`, `append`, `examples`, `accumulate`, `budget` or `agac` (runs `tunerproj`).
- `--select failures` chooses the sample from one cheap pass over a pool; `random` takes any records.
- `--max-lines` caps the length of the prompt for the `budget` tuner.

A grid of runs, 4 at a time:

```bash
python matrix.py m1 '{"tuner": ["compact", "agac"], "seed": [1, 2, 3]}' --sample 3 --holdout 5
python summarize.py matrix/m1/results.jsonl tuner
```

Set `SIM_NOISE` (for example `0.1`) for random wrong answers, and `SIM_DILUTION_LINES` for
the prompt length past which the simulated model starts to ignore instructions.

## Use a real model

The simulated model decides which instructions work, so its numbers show how the loop
behaves, not how much a real model gains. To use a real model, change the `defaults` in
`simproj/agent_workflow/csv_classify/agent_config/csv_classify.yml` and in
`tunerproj/agent_workflow/tuner/agent_config/tuner.yml` to your provider, model and key.
Remove `params.model: judge` from the judge rule so that the judge uses the action's model.
