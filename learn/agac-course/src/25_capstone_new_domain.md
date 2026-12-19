# 25 · Capstone B: a new domain

**Time:** about 45 minutes with the model solution; more if you build your own. **You need:**
notebook 23 (the design method).

**Questions this notebook answers:**

1. How do you turn a brief in a new domain into a design, step by step?
2. What does a good design have, and which decisions of the course back each point?
3. How do you build the design and grade it offline with `agac sandbox check`?
4. Where does the model solution meet the rubric, and where does it fall short?

**🔁 Review first** (notebooks 22–24):

1. agac 5.1.0 deprecates a flag. Can 5.3.0 remove it?
2. Which line of the ten-line review did `release_notes` fail first in notebook 23, and what
   fixed it?
3. In notebook 24, a bug passed 58 of 58 checks of `support_desk`. What kind of bug, and what
   catches it?

<details><summary>Answers</summary>

1. No. A deprecated form keeps working in the release that deprecates it and in at least the next
   two minor releases; only a major release (6.0.0 or later) can remove it.
2. Line 10: nothing pinned the counts, so `agac sandbox check` stopped with exit code 2. Version
   v1 added `sandbox_expected.yml`.
3. A bug that changes values and no count: a tool read the key `quotes` instead of `quote`, and
   every ticket went to a person. A value check on the stored statuses catches it.
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb25 as here
work = fresh_workspace("25_capstone_new_domain")
```

+++
## 1. The brief

> **📌 Ask 25a · A brief in a new domain.** You can read a brief that is not about support
> tickets, and design a workflow for it with the nine steps of notebook 23.
>
> **Why this section:** in an interview you are asked to design for a domain you have not seen.
> The course's ticket project and the starter both sort tickets; this brief tests transfer.

A **brief** is the task statement a team gives you: the job, the input, the rules and the
output, with no design. Here is ours:

> **Expense claims.** The finance team checks **expense claims**: an employee asks the company
> to pay back money spent for work, with a receipt. For each claim, decide `approve` or
> `needs_person`, give the reasons, and write a short message to the employee. The rules are in
> the policy file: a limit per category in EUR, a receipt for any claim over 25 EUR, a receipt
> total that matches the claimed amount, and items that are never refunded (wine, minibar...).
> Amounts in other currencies count in EUR. A person decides every claim that the checks cannot
> clear. The workflow must run offline and be tested before it costs money.

The input is 14 claims (a JSON file in `staging/`), and the policy is seed data. Both are given:

```python cell
table(here.claims_table(), headers=["claim", "category (employee)", "amount", "description", "receipt"],
      title="The 14 claims of the brief", read="Each row becomes one record. The receipt text is in the file; the table only says if there is one.")
show_json(here.POLICY, title="seed_data/expense_policy.json (the policy)")
```

+++
The finance team also wrote the correct status of each claim, the **golden statuses**. A good
design gets all 14 right; the grade in section 4 uses them.

```python cell
gold = here.GOLD
print({status: sum(1 for s in gold.values() if s == status) for status in ("approve", "needs_person")})
```

<details><summary>The 14 golden statuses, with the reason (open after you designed)</summary>

| claim | status | why |
|---|---|---|
| C-05 | needs_person | the receipt lists a glass of wine |
| C-06 | needs_person | 54 EUR and no receipt |
| C-07 | needs_person | 240 EUR is over the lodging limit of 180 |
| C-08 | needs_person | the receipt total (13.20) is not the claimed amount (31.20) |
| C-12 | needs_person | a taxi claimed as `office`: the category is wrong |
| the 9 others | approve | every rule holds; C-09 (64 USD) and C-10 (120 GBP) are under their limits in EUR |
</details>

<details><summary>❓ Check: C-10 is 120.00 GBP of train tickets. Is it over the travel limit? (click)</summary>

No. The policy counts in EUR: 120.00 × 1.17 = 140.40 EUR, under the travel limit of 400 EUR. This
is a rule with numbers, so code does it (`read_claim` converts, `check_claim` compares).
</details>

+++
## 2. The rubric

> **📌 Ask 25b · A rubric for a good design.** You can say what a good design of this brief has,
> tie each point to a decision of the course (D1–D22) and to an anti-pattern of notebook 23, and
> check each point with evidence.
>
> **Why this section:** "it runs" is not a grade. A rubric (notebook 09) lists what a grader looks
> at; written before anyone answers, it lets two reviewers give the same grade.

| # | A good design… | Decision | Anti-pattern it avoids | How we check it (section 5) |
|---|---|---|---|---|
| R1 | gives each claim (one record) exactly one stored status and its reasons | D4, D5 | — | `decide` stores 14 records |
| R2 | gives each action one unit of outcome, named by its `intent` | D2 | 1 (one prompt does it all) | the intents |
| R3 | lets code convert, add, compare and apply limits, and set the status | D8 | 4 (a model counts or decides by rule) | the tool actions |
| R4 | gives each action the least context: the writers never read the receipt | D3 | 2 (every action reads `source.*`) | the observe lists |
| R5 | sends each claim down exactly one path, and joins the paths again | D7 | 3 (a chain of guards) | routers, joins, guards |
| R6 | checks each model output that matters with code, against a source | D9 | 5 (quality only in the prompt) | which model fields a tool checks |
| R7 | never lets an action grade its own output | D10 | 1 | who sets the status |
| R8 | retries the transport faults, so the chaos preset completes | D11 | — | a chaos check |
| R9 | keeps what a person must decide as data: the status and its reasons | D19 | — | the `needs_person` rows |
| R10 | is tested offline: the counts pinned, and the values checked | D13 | 10 (a change kept because it looks better) | `sandbox check` and a value check |
| R11 | knows its cost: model calls per claim | D14 | — | `agac usage` |

<details><summary>❓ Check: a design has one LLM action that reads the whole claim and answers <code>{"status": ..., "message": ...}</code>. Which rubric lines does it fail? (click)</summary>

**R2** (one action makes two units of outcome: a decision and a message), **R3** (a model applies
the limits and the currency rates), **R6** and **R7** (nothing checks the status; the model that
writes the message also decides), and **R4** (the message writer reads the whole receipt). It can
still pass R8 to R10, which is why a run that passes its tests is not yet a good design.
</details>

+++
## 3. Design it on paper

Answer the nine steps of notebook 23 for the brief, in your notes or on paper, before you open
the model's answers. Three checks test three of the steps.

**Step 2, the record.** Set `my_record` to `"a"`, `"b"` or `"c"`: (a) all claims of one employee
in a month, (b) one claim, (c) one line of a receipt.

```python cell
my_record = None
check_answer("step 2: one record is", my_record, "b",
             "The status and the message are per claim. A file tool can still group claims by employee later.");
```

+++
**Step 4, the kind of each step.** Which of these jobs should be code? Put their letters in a
list: (a) convert USD to EUR, (b) read the category from what was bought, (c) compare the
receipt total with the claimed amount, (d) check the limit of the category, (e) write the message
to the employee, (f) set `approve` or `needs_person`.

```python cell
my_code_steps = None
check_answer("step 4: the jobs for code", my_code_steps, ["a", "c", "d", "f"],
             "b and e need language; the others follow fixed rules, so code does them the same way each time, for free.");
```

+++
**Step 6, control flow.** Clean claims get an approval message, the others a question. Do you use
two guards with `on_false: filter`, or a router and a join? Set `my_flow` to `"guards"` or
`"router"`.

```python cell
my_flow = None
check_answer("step 6: the control flow", my_flow, "router",
             "A filtered record is in no later action, so decide would lose the claims that a guard filtered. A router sends each claim to one writer, and the join brings both back.");
```

+++
<details><summary>The model solution's nine answers (open after you wrote yours)</summary>

| Step | Model answer |
|---|---|
| 1. Outcome | One status (`approve` or `needs_person`), its reasons and a message per claim, stored by `decide`; the `needs_person` rows are a person's queue |
| 2. Record | One claim from `staging/claims.json`; 14 per run here, a new file each week |
| 3. Units of outcome | (a) the claim in EUR with its receipt total, (b) the category and purpose, (c) the policy check, (d) a message, (e) the status |
| 4. Kind | (a) tool, (b) LLM, (c) tool, (d) LLM, one writer per lane, (e) tool |
| 5. Context | (b) reads the description and the masked receipt; the writers read the purpose and the amount, or the problems, never the receipt |
| 6. Control flow | A router on the lane (`clean` or `query`), a join, then `decide` |
| 7. Checks | Schema enums; a length rule with repair on each LLM output; the tool compares the model's category with the employee's |
| 8. Cost | 2 model calls per claim (facts and one message), plus repair rounds and retries |
| 9. Test | A scenario with faults that heal and pins of the category, `sandbox_expected.yml`, a chaos check, a value check against the golden statuses |
</details>

+++
## 4. Build it and grade it

> **📌 Ask 1c · End to end.** You can build a design from the brief to a tested project: files,
> a sandbox run, an expectations file, a chaos check and a value check.
>
> **Why this section:** a design on paper can still fail the check before the run. Only a run
> shows the counts that the tests pin.

**Your parts.** Each variable below is one part of the project. Leave it `None` to use the model
solution's part, or set it to your text (or to a `Path` of your file). The schemas are a dict
`{name: text}`. The names must fit together: your workflow with the model's tools works only if
it uses the model's names.

```python cell
my_workflow = None    # agent_workflow/expense_check/agent_config/expense_check.yml
my_prompts = None     # prompt_store/expense_check.md
my_schemas = None     # {"claim": "...", "claim_facts": "...", ...}: schema/expense_check/<name>.yml
my_tools = None       # tools/expense_check/expense_tools.py
my_scenario = None    # sandbox.yml
my_expected = None    # sandbox_expected.yml
```

+++
**Spoiler:** the next cells show the model solution. Design yours first (section 3). When every
part is the model's (`model_only`), each command must give its expected exit code, or the notebook
stops; with a part of yours, the notebook shows the result and goes on.

```python cell
project = work / "expense"
used = here.build(project, workflow=my_workflow, prompts=my_prompts, schemas=my_schemas,
                  tools=my_tools, scenario=my_scenario, expected=my_expected)
model_only = set(used.values()) == {"model solution"}
show_file(project / here.WORKFLOW, root=project)
```

+++
```python cell hidden
here.solution_diagram();
```

+++
How to read the diagram (the model solution): **green** boxes are tools, **blue** boxes call a
model, **yellow** boxes are the router `by_lane` and the join `messages`. Every claim goes through
the tool `read_claim` (not drawn), then `claim_facts` and `check_claim`; the router sends it to one
writer; the join brings both lanes to `decide`. Note `passthrough: [check_claim.lane]` on
`write_approval`: it is the anchor of its dependency on `check_claim` (notebook 23, Experiment
23.6), and it is not sent to the model.

The tool `check_claim` holds every rule of the policy (`read_claim` did the currency):

```python cell
here.show_tool(project, "check_claim")
```

+++
#### 🧪 Experiment 25.1 · The grade
- **What we test:** whether the design passes the check before the run and its own expectations.
- **What we do:** `agac inspect`, then `agac sandbox check` against `sandbox_expected.yml`.
- **What to look at:** the scenario line, and each row of the verdict.

> **🤔 Predict first:** the scenario gives every first call of `claim_facts` a rate limit, and
> breaks the length rule of every first message of `write_query`. What do you expect in the
> scenario line?

```python cell
agac("inspect", "-w", "expense_check", cwd=project, expect=0, head=1)
show_file(project / "sandbox.yml", root=project, lines=(1, 10))
grade = here.sandbox_check(project, "expense_check", expect=0 if model_only else None)
```

+++
**What it means** (for the model solution): 14 errors (every first call of `claim_facts`, healed
by `retry:`) and 5 broken rules (the first message of each of the 5 claims in the `query` lane,
healed by repair). The router sent 9 claims to `write_approval` and 5 to `write_query`, and
`decide` stored 14 records.

The counts do not say if the statuses are right (notebook 24, break E). A value check (notebook
24) compares each stored status with the golden status:

```python cell
agac("records", "-w", "expense_check", "-A", "decide", "--sandbox", "--field", "content.decide.status",
     cwd=project, expect=0 if model_only else None, head=6)
right, wrong = here.against_gold(project)
print(f"{right} of 14 statuses match the golden statuses; wrong: {wrong or 'none'}")
statuses = here.statuses(project)
happy = here.counts(project)
table([[c, statuses.get(c), gold[c]] for c in ["C-05", "C-07", "C-09", "C-12"]],
      headers=["claim", "decide said", "golden"], title="Four claims that test one rule each",
      read="Wine, a limit, a currency, a wrong category: each is decided by code in check_claim.")
if model_only:
    check("statuses that match the golden statuses", right, 14)
```

+++
#### 🧪 Experiment 25.2 · The chaos rehearsal
- **What we test:** rubric line R8: does the design complete under the chaos preset?
- **What we do:** `agac sandbox check --scenario chaos --expected chaos_expected.yml`, which only
  asks for exit code 0 and 14 records at `decide`.
- **What to look at:** the verdict, and the statuses after the run.

```python cell
chaos = here.sandbox_check(project, "expense_check", "--scenario", "chaos", "--expected",
                           "chaos_expected.yml", expect=0 if model_only else None)
stormy = here.counts(project)
table([["sandbox.yml (pins)", happy["approve"], happy["needs_person"]],
       ["chaos preset", stormy["approve"], stormy["needs_person"]]], headers=["scenario", "approve", "needs_person"],
      title="The statuses of decide in the two runs", read="Both runs complete with 14 records; the lanes differ.")
```

+++
**What it means:** the design completes: `retry:` heals the transport faults and repair heals the
cut-off answers and the broken rules. The statuses changed, and that is expected: a preset keeps
only the `stub` entries of `sandbox.yml`, not its `records:` pins, so the mock picks the categories itself,
and `check_claim` finds that most of them differ from the employee's. That is why
`chaos_expected.yml` pins completion only, not the lanes.

#### 🧪 Experiment 25.3 · A policy change shows in the tests
- **What we test:** whether the tests notice a change of the policy file, with no change of code.
- **What we do:** someone raises the lodging limit from 180 to 300 EUR in
  `seed_data/expense_policy.json`. We run the grade and the value check again.
- **What to look at:** which rows fail, and which claim changed.

> **🤔 Predict first:** which claim changes its status?

This failure is the result we want: the tests must notice a policy change.

```python cell
here.edit(project, "seed_data/expense_policy.json", '"lodging": 180', '"lodging": 300')
changed = here.sandbox_check(project, "expense_check", expect=1 if model_only else None, rows="failed")
right_after, wrong_after = here.against_gold(project)
table([["180 (the policy)", statuses["C-07"], right], ["300 (the edit)", here.statuses(project)["C-07"], right_after]],
      headers=["lodging limit", "C-07 (240 EUR hotel)", "statuses that match the golden ones"],
      title="One edit of the policy file", read=f"The value check names the claim that changed: {wrong_after}.")
here.edit(project, "seed_data/expense_policy.json", '"lodging": 300', '"lodging": 180')
```

+++
**What it means:** with a limit of 300, `C-07` (240 EUR for one hotel night) was approved. The
router's counts moved (10 claims to `write_approval`, 4 to `write_query`), the scenario line
counted 4 broken rules instead of 5 (one first message less in `write_query`), so the check
failed, and the value check named the claim. One claim, `C-07`: the correct status is `needs_person`; it
got `approve`; the cause is the edited limit.

**Consequence:** the policy is data, and the tests pin its effect. A policy change must come with
new golden statuses and a new `sandbox_expected.yml`, reviewed like code. The cell put the limit
back to 180.

<details><summary>❓ Check: a 15th claim arrives, clean (it passes every rule). Which values of <code>sandbox_expected.yml</code> must change? (click)</summary>

Every count that counts all claims: `read_claim` records 15, `claim_facts`, `check_claim`,
`by_lane` and `decide` success 15, `messages` records 15, and `scenario.errors` 15 (every first call
of `claim_facts` gets a rate limit). On the clean lane, `write_approval` success 10 and
`write_query` sent_elsewhere 10. `rules_broken` stays 5: the new claim writes no query. Two more
files change: `sandbox.yml` needs a pin of its category (else the mock's category differs from the
employee's, and `check_claim` sends the claim to the query lane), and the golden statuses get
`approve` for it.
</details>

> **🎤 Say it in the interview**
> - **The problem:** I had to design for a domain I had not seen, and show that the design works
>   before it spends money.
> - **Why it happened:** a new domain has new rules; a design copied from another project brings
>   the wrong ones.
> - **How agac solves it:** the nine steps turned the brief into units of outcome and kinds; the
>   rules became code, the reading and writing became LLM actions; `sandbox check` pinned 21
>   counts, a chaos run proved recovery, and a value check compared the statuses with the golden
>   ones.
> - **The limits I must admit:** the mock's answers are fake and the scenario pins the category,
>   so the grade proves the wiring and the rules, not that a real model reads the claims well.

+++
## 5. A design review of the model solution

> **📌 Ask 3e · Final code, a change table, limits and practice questions.** You can review a
> finished design against the rubric, with evidence for each line, and name its limits.
>
> **Why this section:** in an interview, the follow-up question is "what would you change?". A
> review that names its own gaps is the strongest answer.

We read the facts of the workflow file with the reader of notebook 23, and count the calls per
claim of the graded run (we run it again, because Experiment 25.3 ran last):

```python cell
here.sandbox_check(project, "expense_check", expect=0 if model_only else None, rows="none")
agac("usage", "-w", "expense_check", "--sandbox", cwd=project, expect=0, head=10)
facts = here.design_facts(project, "expense_check")
calls = store.usage(project, workflow="expense_check")["total"]["calls"]
table([[k, v] for k, v in facts.items()], headers=["fact", "value"], title="The workflow file of the solution",
      read="These facts are the evidence for R3, R4 and R5 below.")
print(f"{calls} model calls for 14 claims: {calls / 14:.2f} per claim (repairs included)")
```

+++
```python cell
review = [["R1", "pass", "decide stored 14 records, each with a status and reasons"],
          ["R2", "pass", f"{facts['named actions']} actions, one intent each"],
          ["R3", "pass", f"tools {facts['tool actions']}: rates, totals, limits, items, status"],
          ["R4", "pass", f"source.* only in {facts['actions that observe source.*']}; writers never read the receipt"],
          ["R5", "pass", f"routers {facts['routers']}, joins {facts['joins']}, guards {facts['guards']}"],
          ["R6", "partly", "the category is checked against the employee's; the purpose is not checked"],
          ["R7", "pass", "decide (code) sets the status; no LLM action grades its own output"],
          ["R8", "pass", f"retry: set = {facts['retry: set']}; chaos check exit {chaos.code}"],
          ["R9", "partly", "needs_person rows with reasons; no kind: hitl step, so nobody is asked during the run"],
          ["R10", "pass", f"{here.held_count(grade)}; {right} of 14 golden statuses"],
          ["R11", "pass", f"{calls / 14:.2f} calls per claim in the sandbox; prices: not set"]]
table(review, headers=["line", "verdict", "evidence"], title="The model solution against the rubric",
      read="Two lines are 'partly': they are the limits to name in an interview.")
```

+++
**What it means:** the solution meets most lines, with evidence from this notebook. Its limits:

* **R6, partly.** Nothing checks the `purpose` sentence. A model can add a fact that the claim
  does not hold, and the approval message repeats it. A repair: a rule `no_forbidden_phrases` or
  an `llm_judge` with `severity: warn` (notebooks 07 and 08), or a tool that checks that each
  noun of the purpose is in the description.
* **R9, partly.** The person's work is a queue of `needs_person` rows, which a later run or
  another tool reads. A `kind: hitl` action (notebook 19) would ask a person during the run; for
  a team that answers days later, the queue is the better fit.
* **The rules block from the first run.** Both length rules have the default `severity: error`,
  with no calibration (anti-pattern 6). After the last repair round, the record is kept with
  `failed_checks`, so nothing is lost, but the repair calls cost money.
* **The pins hide the model.** The scenario pins the category of each claim, so the grade tests
  the wiring and the tools, not whether a real model reads the category right. **Not tested
  here:** a real model on the 14 claims, labelled runs and `agac traces --diff --stats`
  (notebook 20).

> **🎤 Say it in the interview**
> - **The problem:** expense claims need a decision that follows fixed rules, a reading of free
>   text, and a message, and a wrong approval costs money.
> - **Why it happened:** one prompt that reads, decides and writes cannot be checked, and it
>   applies the rules differently each time.
> - **How agac solves it:** the model reads the category and the purpose and writes messages;
>   tools convert the currency, apply every rule of the policy and set the status; a router and a
>   join keep every claim; `retry:` and repair survive the chaos preset; `sandbox check` pins the
>   counts and a value check pins the statuses.
> - **The limits I must admit:** the purpose sentence is not checked, nobody is asked during the
>   run, the rules are not calibrated, and the pins mean the grade says nothing about a real
>   model's accuracy.

<details><summary>❓ Check: which rubric line would a <code>kind: hitl</code> step after <code>decide</code> improve, and what would it cost? (click)</summary>

**R9**: a person would approve or reject each `needs_person` claim during the run, and the
decision would be stored as data. The cost: the run waits for the person (at most the step's
`timeout`), and a sandbox run approves every record by itself, so the test no longer shows a
person's real choice. For a team that answers days later, the queue of `needs_person` rows fits
better (D19).
</details>

+++
## Key points

1. Start from the brief with the nine steps: one record is one claim; code does the rules
   (currency, totals, limits, items, status); a model reads the category and the purpose and
   writes the message; a router and a join keep every claim.
2. A rubric lists what a good design has before anyone answers. Each line here ties to a decision
   (D2–D19) and often to an anti-pattern of notebook 23.
3. Build it, then grade it offline: `agac sandbox check` pins the counts (21 expectations here),
   a chaos check proves recovery, and a value check compares the statuses with the golden ones.
   A policy edit broke both tests at once.
4. The model solution meets most lines; it falls short on checking the purpose, on asking a
   person during the run, and on calibrated rules, and its pins say nothing about a real model.

+++
## 🧠 Test yourself

1. Why is one record one claim, and not one employee's month?
2. Which jobs of the brief are code, and which need a model? Why?
3. Why does the model solution use a router and a join, and not two guards?
4. What does `passthrough: [check_claim.lane]` on `write_approval` do?
5. Where do the 14 errors and the 5 broken rules of the graded run come from?
6. Why does `chaos_expected.yml` pin only completion?
7. The lodging limit changed from 180 to 300. Which test failed, and why is that good?
8. Name two limits of the model solution and a repair for one of them.

<details><summary>Answers</summary>

1. The status and the message are per claim. A month of claims would mix many decisions in one
   record, and one bad claim would block the others.
2. Code: currency conversion, receipt totals, limits, forbidden items, the status (fixed rules,
   the same answer each time, for free). Model: the category from what was bought, the purpose,
   the messages (language).
3. A filtered record is in no later action, so `decide` would never see the filtered claims. A
   router sends each claim to exactly one writer, and the join brings both lanes back.
4. It names a field of `check_claim`, so the dependency has its anchor, and it carries the field
   on without sending it to the model (the check accepts an anchor in `passthrough`).
5. The scenario gives every first call of `claim_facts` a rate limit (14 claims), healed by
   `retry:`, and breaks the length rule of each first message of `write_query` (5 claims), healed
   by repair.
6. A preset keeps only the stub entries of `sandbox.yml`, not its `records:` pins, so the categories and the lanes
   change; completion is what chaos tests.
7. Both: `sandbox check` (the router's counts moved) and the value check (`C-07` became `approve`).
   A policy change must be seen and reviewed, not slip in silently.
8. Any two: the purpose is not checked (a rule or a judge with `severity: warn`); no human step
   during the run (`kind: hitl`); rules not calibrated (start with `severity: warn`); pins hide
   the model (labelled real runs and `--stats`).
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
