---
title: Custom Tools
description: Add Python tools to your workflows
sidebar_position: 3
---

# Custom Tools

A tool adds custom code to your workflow. Use tools for validation, transformation, API calls or any other deterministic logic.

:::note
Tools support Python only.
:::

## Quick Start

**`tools/validators.py`**:
```python
from typing import Any
from agent_actions import udf_tool

@udf_tool()
def validate_product_price(data: dict[str, Any]) -> dict[str, Any]:
    """Ensure product price is positive and reasonable."""
    price = data["source"]["price"]
    if price <= 0:
        raise ValueError(f"Price must be positive, got {price}")
    return data
```

**Reference in the workflow**:
```yaml
actions:
  - name: price_validator
    kind: tool
    impl: validate_product_price
    intent: Check that the product price is positive
    schema: { source: object }
    context_scope:
      observe:
        - source.*
```

Agent Actions discovers tools automatically. You do not need module paths. A tool action must declare an `intent` and a `schema` for the fields that it returns. A sink tool is the exception (see [Sink Actions](#terminal)). This tool returns `data` unchanged. Thus its schema is `{ source: object }`.

## Tool Signature

```python
from typing import Any
from agent_actions import udf_tool

@udf_tool()
def my_tool(data: dict[str, Any]) -> dict[str, Any]:
    """
    Args:
        data: Dict of namespaced fields from upstream actions.
              Each upstream action's output is nested under its
              action name: data["action_name"]["field"].
              Source data is under data["source"]["field"].

    Returns:
        Modified data dict

    Raises:
        ValueError: Triggers validation failure
    """
    return data
```

## Settings from the Workflow (`args`) {/* #args */}

A tool can take settings from the workflow file. Write them under `args:` in the tool action. Each entry reaches the tool function as a keyword argument:

```yaml
- name: export_items
  kind: tool
  impl: export_items
  granularity: File
  dependencies: [approve_items]
  intent: "Write the items to an export file"
  args:
    output_dir: agent_io/exports/{{ env('EXPORT_SET', 'default') }}
    batch_size: 50
  schema: { item_id: string }
  context_scope:
    observe: [approve_items.item_id]
```

```python
@udf_tool(granularity=Granularity.FILE)
def export_items(data: list[dict[str, Any]], output_dir: str, batch_size: int = 100) -> list[dict[str, Any]]:
    ...
    return data
```

Thus one tool can serve several workflows, each with its own settings. You do not need a path in the code, an environment variable read in the tool or an extra action that puts the setting on the records.

- The first parameter of the function takes the record (or, at `File` granularity, the records of the file). Each other parameter can take an `args` entry.
- `args` values are written as is. They render with the workflow file, so `{{ env(...) }}` works (see [Templates](../reference/configuration/templates.md)).
- A path in `args` reaches the tool as written. A relative path is relative to the folder that you run `agac` in, not to the workflow folder. Thus `agent_io/exports` run from the project root writes to `<project>/agent_io/exports`. To write to the same place from any folder, give an absolute path, or build the path in the tool from `Path(__file__)`.
- Record data does not go in `args`. The tool reads record data from `data`, as `context_scope` gives it.
- Before the run, preflight compares `args` with the function's parameters. It refuses a name that the function does not take, and a parameter without a default that `args` does not give. A function with `**kwargs` takes any name.
- Only a tool action takes `args`. Agac refuses `args` on any other action, and on a built-in tool, when the workflow loads.
- A change to `args` is an edit of the action, as a prompt change is. The next run names it, and `agac run --rerun <action>` answers the records again with the new `args`.

## Sink Actions (`terminal`) {/* #terminal */}

Some tools exist for their side effect: they write a file, call another system or send a message. Mark such a tool action `terminal: true`:

```yaml
- name: export_items
  kind: tool
  impl: export_items
  granularity: File
  terminal: true
  dependencies: [approve_items]
  intent: "Write the approved items to the import file"
  args: { output_dir: agent_io/exports }
  context_scope:
    observe: [approve_items.item_id, approve_items.title]
```

```python
@udf_tool(granularity=Granularity.FILE)
def export_items(data: list[dict[str, Any]], output_dir: str) -> None:
    ...  # write the file; there is nothing to return
```

A terminal action:

- Declares no `schema`, no `expect:` block and no `context_scope.passthrough`. Agac refuses each one on it, and a workflow-wide `expect:` block in `defaults:` does not apply to it.
- Passes each input record on unchanged, whatever the tool returns. The run reports no empty answer and no records that the tool did not return.
- Has no readers. Preflight refuses an action that depends on a terminal action, because a terminal action passes on no output of its own. For the same reason, an `outputs:` entry cannot name it.
- Can be stubbed in a sandbox run, at either granularity. The stub runs nothing.
- Can run at `Record` granularity (one call per record, for example one message each) or at `File` granularity (one call for all the records, for example one export file).

Only a tool action takes `terminal`. Turning it on or off is an edit of the action.

## Examples

### Validation

```python
@udf_tool()
def validate_email(data: dict[str, Any]) -> dict[str, Any]:
    import re
    email = data["source"]["email"]
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
        raise ValueError(f"Invalid email: {email}")
    return data
```

### Transformation

```python
@udf_tool()
def enrich_customer_data(data: dict[str, Any]) -> dict[str, Any]:
    customer = data["classify_customer"]
    ltv = customer["lifetime_value"]
    if ltv > 10000:
        data['tier'] = 'platinum'
    elif ltv > 5000:
        data['tier'] = 'gold'
    else:
        data['tier'] = 'silver'
    return data
```

### External API

```python
@udf_tool()
def fetch_product_details(data: dict[str, Any]) -> dict[str, Any]:
    import requests
    product_id = data["extract_data"]["product_id"]
    response = requests.get(f"https://api.example.com/products/{product_id}")
    if response.ok:
        data['external_details'] = response.json()
    return data
```

### Aggregation

```python
@udf_tool()
def calculate_order_totals(data: dict[str, Any]) -> dict[str, Any]:
    items = data["source"]["items"]
    subtotal = sum(item['price'] * item['quantity'] for item in items)
    data['subtotal'] = subtotal
    data['tax'] = subtotal * 0.08
    data['total'] = subtotal + data['tax']
    return data
```

## File-Level Tools

Some operations need access to all records at once, for example deduplication, aggregation and cross-record analysis. For these operations, use `Granularity.FILE`. A FILE tool receives a list with one item for each record. Each item holds the fields that the action observes, as flat keys.

```python
from agent_actions import udf_tool
from agent_actions.config.schema import Granularity

@udf_tool(granularity=Granularity.FILE)
def deduplicate_questions(data: list[dict]) -> list[dict]:
    """Dedup by question text — return the items received to preserve lineage."""
    seen = set()
    result = []
    for record in data:
        question = record["question_text"]
        if question not in seen:
            seen.add(question)
            result.append(record)  # pass through the item as received
    return result
```

**Key differences between file-level tools and record-level tools:**

| | Record-level | File-level |
|---|---|---|
| Input | One `dict` with namespaced upstream data | `list[dict]`. Each item holds the observed fields as flat keys |
| Read fields | `data["action_name"]["field"]` | `record["field"]`. A named field is always bare. Only a real collision gives a key `record["action_name.field"]` |
| Passthrough | Return the modified dict | Return the item that you received |
| New records | N/A | Return `FileUDFResult` with `source_index: None` |

:::note[Lineage tracking]
The framework tracks the identity of each item that it gives to the tool. When you return an item that you received, the lineage extends automatically. When you return a `FileUDFResult` output that declares `source_index: None` (aggregation), the framework creates new lineage. You never manage `node_id` directly.
:::

## CLI Commands

```bash
# List discovered tools
agac list-udfs -u tools/

# Validate tool references in workflow
agac validate-udfs -w my_workflow -u tools/
```

## Learn More

- **[Tool Actions Reference](../reference/tools/index.md)**
- **[Tool CLI Commands](../reference/cli/tools)**
