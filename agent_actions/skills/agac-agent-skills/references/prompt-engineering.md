# Prompt Engineering

**One unit of outcome per action.** Each action produces exactly one thing — a concept tag, an extracted passage, a ranked candidate list. Actions that attempt two things produce worse output on both. If a prompt has two `##` output sections, split it into two actions.

**Anchor on distilled inputs.** The prompt should receive the smallest context window that contains what it needs. A summary-writing action needs the relevant passage and the extracted facts — not the full source page. Enforce this at the config level: extract the context first, then observe the extracted field.

**Seed data for invariants.** Style guides, authoring rules, and few-shot examples belong in seed files, not embedded in prompt text. Reference as `{{ seed.key.subkey }}`. Seed content is stable across records — putting it in the prompt text repeats it every LLM call for nothing. Small models also follow seed data more reliably than prose: a priority list in seed (`{{ seed.priorities.high }}`) is treated as fact, while the same list in a paragraph is treated as advice.

**Strict output contracts.** An explicit contract block in the prompt, combined with `additionalProperties: false` in the schema, is the most reliable way to keep output parseable. Put it at the end of every generation prompt:

```
STRICT OUTPUT CONTRACT
- Output valid JSON only — no prose, no markdown fences
- Do not add fields not listed above
- Do not escape special characters in string values
```

**Version diversity.** When running N parallel versions, vary the instruction angle slightly across versions — different emphasis, different framing — to reduce correlation. Correlated voters add noise without adding signal.

**Guard prompts as decision anchors.** Guard-feeding actions should return a simple, unambiguous boolean or enum — not a prose judgement. Downstream guards evaluate exactly that field. Keep the reasoning in a separate `reasoning` field so it's on the bus but not in the gate condition.

## Prompting small models in pipelines

Small models are cheap enough to run on every record, but they read a prompt literally. These lessons come from production pipelines. Each lesson is a rule, its reason and, where it helps, an example.

**Name the tension, not a checklist.** A small model turns a rigid checklist into a hard boundary. Say what the rule protects: "short does not mean low quality: keep a reply that solves the problem in one sentence." A filter that removed most items went back to a normal rate after one sentence like this.

**The words next to a score range are the decision.** "1-2: low priority. DROP." makes the model drop every 1 and 2. To keep the borderline items, say so at that range: "2: low priority but real. Keep."

**Never put a target rate in a prompt.** "A good pipeline filters 20-40%" makes the model hit that range, whatever the quality of the input. Measure rates after the run, outside the prompt.

**State every goal.** A model optimizes the goal that the prompt makes most visible. When a judge must balance two goals (for example, accuracy and readability), name both and say how they interact.

**One question beats a list of criteria.** A small model applies a list as AND gates and rejects an item on any miss. One question gives the same intent with room for judgment: "Does a customer who reads this reply know what to do next?"

**Never name a field in the prompt text.** "Summarize customer_message_text" produces "The customer_message_text says...". Use plain words ("the customer's message"). The context block already shows the values.

**Keep the output schema to one field when you can.** With two required fields, a small model often drops or repeats one of them. One field, with its structure described in the prompt ("three sentences: the claim, the evidence, the limit"), is more reliable.

**A judge does not write what it judges.** A field in the `schema` of an action is generated again by that action, and it drifts from the input. A judge's schema holds only its verdict and its reasons. The judged data goes through `passthrough`, or through `observe` when the judge only reads it. A field is never in both the `schema` and the `observe` or `passthrough` of one action.

**Parallel calls with one prompt converge on one phrasing.** Three parallel summaries with the same prompt all started "This article discusses...". Let one upstream action see all three cases and write three different openings. Each parallel action then observes only its own opening.

## Tune a prompt from its failures

`agac tune -w <workflow> -A <action>` rewrites the prompt of one LLM action from the failures of its last run. A tuner model reads the records that failed, their answers, and the rules they broke with each rule's `hint`. It rewrites the whole template and keeps every template variable. Records that the tuner never sees, the held-back records, then decide if the rewrite is better than the current prompt. Nothing in `prompt_store/` changes until `--accept`.

**Tune only after the rules are right.** The score is the share of `error` rules that pass, averaged with the share of correct `--gold` fields when you give a gold file. A wrong rule tunes the prompt toward the wrong output. Calibrate each rule first (the `agac-expectations` skill). A free-text field needs an `llm_judge` rule, or nothing scores it.

**Tune only when the prompt is the cause.** A namespace typo, a missing `observe` entry or a field that the schema drops is a config bug, and a new prompt cannot fix it. Work through the Debugging checklist of `SKILL.md` first.

**The steps:**

1. Run the workflow with a label: `agac run -w <workflow> -u tools --label before`.
2. See the records and the most model calls, with no call: `agac tune -w <workflow> -A <action> -u tools --dry-run`.
3. Tune: `agac tune -w <workflow> -A <action> -u tools`. The last lines give the verdict: `better`, `not_better` or `unchanged`.
4. If the verdict is `better`, read `agent_io/tune/<action>/diff.txt`.
5. Write the prompt into its block: `agac tune -w <workflow> -A <action> --accept`. Then answer every record with it: `agac run -w <workflow> -u tools --rerun <action>`.
6. Compare all records: `agac traces -w <workflow> -A <action> --diff before current --stats`.

**Read the diff with the lessons above.** A rewrite often adds rule lines, and a small model can apply each line as a hard gate. If the diff adds a long checklist, shorten it to one question or one named tension after `--accept`, and run again.

**One action at a time, in workflow order.** A later action reads what an earlier one wrote. Accept and rerun each proposal before you tune the next action.

**The held-back check is small.** It uses 5 records by default, so a small gain can be chance. Give `--holdout` more records, and compare all records after the rerun.

**Write each hint as the fix.** The tuner reads the hint of each failed rule. A hint that says what to do gives a better rewrite than one that says what went wrong.

**Choose the tuner model once.** Set `tuner_model:` in `agent_actions.yml` to a stronger model than the action's. The call uses the action's vendor and credentials. `--tuner-model` overrides it for one tuning.

**`--sandbox` tests the wiring only.** The mock's answers do not depend on the prompt, so a sandbox tuning cannot find a better prompt, and `--accept` refuses its proposal.

**What a tuning leaves alone.** The rules, the schema, the model, seed files and every other action. A tuning run answers its records in a copy of the store and writes none of the workflow's `outputs:` tables. A prompt built from includes cannot be accepted: copy `prompt.txt` into it by hand. If a rule is a custom check in your tools folder and nothing sets `tool_path`, give `-u tools`.
