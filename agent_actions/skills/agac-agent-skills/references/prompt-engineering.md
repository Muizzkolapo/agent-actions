# Prompt Engineering

**One unit of outcome per action.** Each action produces exactly one thing — a concept tag, an extracted passage, a ranked candidate list. Actions that attempt two things produce worse output on both. If a prompt has two `##` output sections, split it into two actions.

**Anchor on distilled inputs.** The prompt should receive the smallest context window that contains what it needs. A summary-writing action needs the relevant passage and the extracted facts — not the full source page. Enforce this at the config level: extract the context first, then observe the extracted field.

**Seed data for invariants.** Style guides, authoring rules, and few-shot examples belong in seed files, not embedded in prompt text. Reference as `{{ seed.key.subkey }}`. Seed content is stable across records — putting it in the prompt text repeats it every LLM call for nothing. Small models also follow seed data more reliably than prose: a level list in seed (`{{ seed.levels.foundational }}`) is treated as fact, while the same list in a paragraph is treated as advice.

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

**Name the tension, not a checklist.** A small model turns a rigid checklist into a hard boundary. Say what the rule protects: "basic does not mean useless: keep an item that is a building block for harder ideas." In one pipeline, this sentence took a filter rate of 77% back to a normal range.

**The words next to a score range are the decision.** "5-6: basic. FILTER." makes the model filter every 5 and 6. To keep the borderline items, say so at that range: "5-6: basic but useful. Keep."

**Never put a target rate in a prompt.** "A good pipeline filters 20-40%" makes the model hit that range, whatever the quality of the input. Measure rates after the run, outside the prompt.

**State every goal.** A model optimizes the goal that the prompt makes most visible. When a judge must balance two goals (for example, accuracy and readability), name both and say how they interact.

**One question beats a list of criteria.** A small model applies a list as AND gates and rejects an item on any miss. One question gives the same intent with room for judgment: "If the reader gets this wrong, does the text teach them something they need?"

**Never name a field in the prompt text.** "Explain why option_2_text is wrong" produces "People choose option_2_text because...". Use plain words ("the second option"). The context block already shows the values.

**Keep the output schema to one field when you can.** With two required fields, a small model dropped or repeated one of them in about 15% of the records. One field, with its structure described in the prompt ("three sentences: the claim, the evidence, the limit"), was more reliable.

**A judge does not write what it judges.** A field in the `schema` of an action is generated again by that action, and it drifts from the input. A judge's schema holds only its verdict and its reasons. The judged data goes through `passthrough`, or through `observe` when the judge only reads it. A field is never in both the `schema` and the `observe` or `passthrough` of one action.

**Parallel calls with one prompt converge on one phrasing.** Three parallel actions with the same prompt all started "However, the documentation...". Let one upstream action see all three cases and write three different openings. Each parallel action then observes only its own opening.

