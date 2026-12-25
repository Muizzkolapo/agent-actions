# Mixed vendors — one model for each kind of work

Three models check expense claims. A small OpenAI model reads the facts, Claude decides by
the policy, and Gemma on your own Ollama writes the answer. A tool writes one CSV table.

Copy this example when your workflow uses more than one vendor.

## Run it

```bash
agac init example mixed_vendors && cd mixed_vendors
agac run -w mixed_vendors -u tools --sandbox --wait    # offline mock, no API key
agac run -w mixed_vendors -u tools --wait              # real run
```

The real run needs `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` in `.env`, and
[Ollama](https://ollama.com/download) with `ollama pull gemma4:e2b`. With one key only, see
[Change a model](#change-a-model).

The sandbox run writes `output/sandbox/claims.csv`. The real run writes `output/claims.csv`.
`agac sandbox check -w mixed_vendors` runs the sandbox and compares the result with
`sandbox_expected.yml`.

## The steps

| Action | Model | What it does |
|---|---|---|
| `read_claim` | `gpt-6-luna` on OpenAI, `reasoning: off` | Category, amount, receipt and details from the text of the claim. An `accepted_values` rule checks the category |
| `check_policy` | `claude-haiku-5-5` on Anthropic, `reasoning: high` | `approve`, `ask` or `reject`, with the rule of `seed_data/expense_policy.json` that decides |
| `write_answer` | `gemma4:e2b` on Ollama, `reasoning: off` | A short answer to the employee, 15 to 80 words |
| `write_table` | tool, one file | Writes one CSV row for each claim |

## Where each setting is

| Setting | Where | Why there |
|---|---|---|
| `retry`, `request_timeout`, `data_source` | `defaults:` of the workflow | Every action shares them |
| `store: false` of OpenAI; `num_ctx` of Ollama | `vendors:` in `agent_actions.yml` | Only that vendor takes them, so no action of another vendor gets them |
| `model_name`, `reasoning`, `seed`, `max_tokens`, `temperature`, `top_k`, `frequency_penalty`, `presence_penalty` | The action | They fit one task. The names and the words are the same for every vendor: Ollama gets `max_tokens` as `num_predict` and `reasoning: off` as `think: false` |
| The keys | Nowhere | An action with no `api_key` reads the usual variable of its vendor |

An `api_key` in `defaults:` would go to every vendor, so do not write one there. To use a
variable with another name, write `api_key: <its name>` under `vendors: openai:`. To send the
OpenAI actions to a gateway, write `base_url` there too: `agent_actions.yml` has both lines as
comments.

To see what an action sends, and where each value comes from:

```bash
agac inspect -w mixed_vendors action write_answer
```

```text
    model_vendor           ollama_local       action
    model_name             gemma4:e2b         action
    temperature            0.7                action
    max_tokens             1024               action
    top_k                  40                 action
    frequency_penalty      0.3                action
    presence_penalty       0.2                action
    reasoning              off                action
    vendor_params.options  {"num_ctx": 8192}  vendors.ollama_local
```

## Change a model

Change `model_vendor` and `model_name` of the action. The settings under `vendors:` follow
by themselves. Then run `agac inspect -w mixed_vendors`. It names each setting that the new
model does not take, before you pay. For example, with `write_answer` on `claude-haiku-5-5`:

```text
Action 'write_answer': model 'claude-haiku-5-5' takes only the default top_k: Claude 4.7 and later refuse top_k: 40 on every record.
Hint: Write top_k: null on this action.
```

To compare two models on the same claims, run
`agac run -w mixed_vendors -u tools --rerun write_answer --model write_answer=<model>` and
then `agac traces -w mixed_vendors -A write_answer --diff previous current`.

## The files

| File | What it holds |
|---|---|
| `agent_actions.yml` | The `vendors:` block |
| `agent_workflow/mixed_vendors/agent_config/mixed_vendors.yml` | The workflow |
| `agent_workflow/mixed_vendors/agent_io/staging/claims.json` | Six made-up claims |
| `seed_data/expense_policy.json` | The policy that `check_policy` reads |
| `prompt_store/mixed_vendors.md` | The three prompts |
| `schema/mixed_vendors/` | The output fields of the three LLM actions |
| `tools/mixed_vendors/write_claims_table.py` | The tool that writes the table |
| `sandbox.yml`, `sandbox_expected.yml` | The faults and labels of the sandbox run, and what `agac sandbox check` compares |
