# Prompt tuning spike: results on a real model

The same loop as in [FINDINGS.md](FINDINGS.md), run once per tuner against a real OpenAI
model instead of `sim_llm.py`. Two tuning runs only, to keep the cost small.

**Short result:** the loop runs end to end on a real provider with no code change, and the
held-back check works. But neither tuned prompt was accepted, and the large gains of the
simulated model did not come back. The real model already does the task well with the
current prompt (0.87, not 0.59), and most of what is left is noise from a small judge and
debatable gold labels, which a prompt rewrite cannot fix.

## Model

`gpt-5.4-nano`, for the classifier, the `llm_judge` rule and the tuner.

- `GET /v1/models` listed about 100 models. `gpt-5.4-nano` is the only "nano" tier in the
  list, which is OpenAI's smallest and cheapest text tier. It takes JSON output
  (`response_format`).
- The list also had `gpt-4o-mini`, `gpt-4.1-mini`, `gpt-5.4-mini` (larger "mini" tiers) and
  `gpt-5.6-*` / `gpt-6*` models whose size the name does not show. I did not choose those.
- `gpt-5.4-nano` is a reasoning model. Agac already sends `max_completion_tokens` and sends no
  `temperature` unless the action sets one, so **no change** to `use_real_model.py` or to the
  copied projects was needed.

## Commands

From `experiments/prompt_tuning/`, with the project's virtual environment active and
`OPENAI_API_KEY` set:

```bash
python use_real_model.py gpt-5.4-nano
(cd real/simproj && agac run -w csv_classify --fresh --wait)       # smoke test

TUNER_PROJECT=real/tunerproj python tune_loop.py --project real/simproj --workflow csv_classify \
    --action classify_message --prompt-name Classify_Message --gold gold.json \
    --sample 3 --holdout 5 --rounds 2 --select failures --tuner agac --out runs/real_agac

TUNER_PROJECT=real/tunerproj python tune_loop.py --project real/simproj --workflow csv_classify \
    --action classify_message --prompt-name Classify_Message --gold gold.json \
    --sample 3 --holdout 5 --rounds 2 --select failures --tuner compact --out runs/real_compact
```

The smoke test ran 20 records in 47 s; 3 records still failed their checks after repair, and
the store had 27 traces (20 first attempts and 7 repairs).

Both runs used seed 1, so the held-back records are the same: M-06, M-10, M-12, M-18, M-20.
The first pass over the other 15 records chose different samples (the model is not
deterministic).

Score = mean of the expect-rule pass rate and the gold-label accuracy, as in FINDINGS.md.
"Calls" are calls of `classify_message` (its traces), as in FINDINGS.md: the judge calls are
not counted there.

## Run 1: `--tuner agac` (the tuner is an agac LLM action)

Sample: M-17, M-15, M-09. The tuner made 1 call, and its rewrite passed its own
`keeps_variables` and `max_lines` checks at the first attempt.

| Round | Sample score | Rules | Gold | Lines |
|---|---|---|---|---|
| 0 (current) | 0.944 | 0.889 | 1.0 | 11 |
| 1 | **1.0** | 1.0 | 1.0 | 26 |

The loop stopped after round 1 because the sample score reached 1.0.

| Prompt | Held-back 5 | All 20, no repair | All 20, with repair | Calls with repair |
|---|---|---|---|---|
| Current | **0.900** | 0.871 | 0.938 | 30 (1.50 per record) |
| Tuned | 0.783 | **0.929** | **0.946** | **25 (1.25 per record)** |

**Not accepted** (held-back 0.900 → 0.783).

## Run 2: `--tuner compact` (rule-based tuner, no model call)

Sample: M-19, M-15, M-09.

| Round | Sample score | Rules | Gold | Lines |
|---|---|---|---|---|
| 0 (current) | 0.861 | 0.889 | 0.833 | 11 |
| 1 | 0.833 | 0.667 | 1.0 | 17 |
| 2 | **0.889** | 0.778 | 1.0 | 17 |

| Prompt | Held-back 5 | All 20, no repair | All 20, with repair | Calls with repair |
|---|---|---|---|---|
| Current | **0.867** | **0.875** | 0.933 | **26 (1.30 per record)** |
| Tuned | 0.817 | 0.854 | 0.933 | 30 (1.50 per record) |

**Not accepted** (held-back 0.867 → 0.817). The tuned prompt added the judge's reason as a
rule and one example copied from the sample.

## Tuned prompt of the agac run

```diff
--- current
+++ tuned
@@ -3,9 +3,24 @@
 Channel: {{ source.channel }}
 Message: {{ source.message }}
 
-Give three fields:
-- category: billing, bug, account, how_to, feedback or spam.
-- urgency: high when the customer cannot work or loses money now, low for feedback and
-  spam, else normal.
-- summary: one sentence that says what the customer reports or asks for. Do not reply to
-  the customer.
+Return ONLY valid JSON with exactly these fields:
+- category: one of [billing, bug, account, how_to, feedback, spam].
+- urgency: one of [high, normal, low].
+- summary: one sentence describing what the customer is asking/reporting, without answering them.
+
+Rules:
+- category:
+  - billing: payment, invoices, charges, subscriptions, refunds.
+  - bug: app is broken, errors, crashes, sync failures, data loss, incorrect behavior.
+  - account: login, password, 2FA, account access, deletion, ownership.
+  - how_to: instructions, features usage questions, setup/how-to.
+  - feedback: suggestions/requests for improvements.
+  - spam: promotional/scam/unwanted marketing content.
+- urgency:
+  - high if the customer cannot work, or there is immediate risk of losing access/data/money, or urgent lockout.
+  - low for feedback and spam.
+  - normal otherwise.
+- summary:
+  - Must be a single sentence.
+  - Must describe the customer’s report/request (not the support team response).
+  - Must not include promotional/marketing language unless it is the core of the customer’s message (e.g., identifying it as spam/scam).
```

It keeps both template variables, and it gives the category definitions. M-09 ("cancel my
subscription") moved from `account` to `billing`, the gold label.

## Model calls

| Step | `classify_message` | Tuner |
|---|---|---|
| Smoke test | 27 | – |
| Run 1 (agac): first pass 15, rounds 6, held-back 10, all 20 ×4: 95 | 126 | 1 |
| Run 2 (compact): first pass 15, rounds 9, held-back 10, all 20 ×4: 96 | 130 | 0 |
| **Total** | **283** | **1** |

Every answer also gets one `llm_judge` call, so the real number of API requests is about
twice this: about 570. The tuner has no judge.

## What the failures were

I read the stored answers of the "all 20, no repair" runs. Almost no failure is a real error
of the classifier:

- **Judge noise.** Most `summary_is_a_summary` fails are on good summaries. Examples: "The app
  crashes on Android version 4.2 whenever opening a note containing a table." was failed as
  "implies a problem report"; "Customer requests ... and asks why the amount differs" was
  failed because "asks why" is "a response component". The nano judge flips its verdict on
  near-identical sentences between runs.
- **Debatable gold labels.** The steady gold misses are urgency: M-12 and M-20 (how-to
  questions, gold `low`, model `normal`), and M-18 and M-19 (an overcharge and pen lag, gold
  `normal`, model `high`). The prompt says "low for feedback and spam, else normal", so the
  model's `normal` for a how-to question follows the prompt; the gold label does not.
- The one clear classifier error was M-09 (`account` for a cancellation). The agac tuner fixed
  it.

## Comparison with the simulated results

| Finding in FINDINGS.md | On the real model |
|---|---|
| The loop works on the agac CLI with a real provider path | **Held.** No code change; traces, repair and judge all ran on OpenAI. |
| The tuned prompt gains a lot (held-back 0.59 → 0.95) and cuts repair calls (44 → 26) | **Did not hold.** The current prompt already scores 0.87 on all 20 (sim: 0.59). Neither tuned prompt was accepted. |
| The tuner as an agac LLM action works, at a few calls | **Held.** 1 call, passed its own checks, kept the variables, and wrote the best prompt of the two runs. |
| Copied examples overfit; the held-back check rejects them | **Held.** The compact tuner copied a sample example and the judge's reason; it was worse on held-back records and was rejected. |
| "Perfect on the sample" is not a stop signal | **Held.** The agac run reached 1.0 on 3 records in round 1, stopped, then scored lower on the held-back 5. |
| One or two rounds are enough | Not testable here: the gains were inside the noise. |
| Fewer repair calls with a tuned prompt | **Not shown.** 30 → 25 in run 1, but the *same current prompt* took 30 calls in run 1 and 26 in run 2. The run-to-run spread is as large as the gain. |

### New lessons from the real model

1. **A 5-record held-back check is too small for a real model.** One judge flip moves the
   held-back score by about 0.07. In run 1, the tuned prompt scored lower on the held-back 5
   (0.900 → 0.783) but higher on the 17 records outside the sample (0.873 → 0.926). The same
   current prompt scored 0.873 and 0.892 on those 17 records in the two runs. The accept gate
   needs more held-back records, or repeated runs, and a significance test, as `agac traces
   --diff --stats` does.
2. **The judge must be stronger than (or at least as strong as) the model it checks.** A nano
   judge adds more noise than the classifier has errors, and the tuner then rewrites the
   prompt to please the noise. This supports "a stronger tuner model can be set once" in
   FINDINGS.md, and adds: the judge model too.
3. **Check the gold labels before tuning against them.** Two of the four steady gold misses
   contradict the prompt's own rule. A tuning report should list gold misses that the prompt
   rule explains, so a person fixes the label, not the prompt.
4. **Tuning pays only when the baseline is weak.** On an easy task with a capable model, the
   loop spent about 255 classifier calls (about 510 API requests with the judge) to learn
   nothing it could prove. An `agac tune` command should first measure the baseline and the
   noise, and stop early when the room to gain is smaller than the noise.

The run folders (`runs/`) and the real projects (`real/`) are not committed; they are in
`.gitignore`.
