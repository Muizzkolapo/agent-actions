"""Rewrite a prompt template from the failures of a scoring run.

The tuner model sees the template, the action's output fields, and for each failed
record its input, its answer and the rules it broke (with their hints). It never sees
the rules' definitions to change them, only their verdicts. Its rewrite must keep every
template variable; a refused rewrite is sent back once with the reason. In a sandbox
run the mock cannot write prompts, so a rule-based rewrite stands in for the model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from agent_actions.llm.providers.anthropic import DEFAULT_MAX_TOKENS
from agent_actions.tune.evaluate import Evaluation
from agent_actions.tune.guard import rewrite_problems, template_variables
from agent_actions.tune.scoring import NO_ANSWER_RULE, RecordScore

TUNER_KIND = "tuner"
ATTEMPTS = 2
# The tuner answers with structured output, which every vendor and declared endpoint takes.
REWRITE_SCHEMA = {
    "name": "prompt_rewrite",
    "fields": [
        {
            "id": "prompt",
            "type": "string",
            "required": True,
            "description": "The whole new template",
        },
        {"id": "changes", "type": "string", "required": True, "description": "One sentence"},
    ],
}
_JSON_SCHEMA = {
    "type": "object",
    "properties": {"prompt": {"type": "string"}, "changes": {"type": "string"}},
    "required": ["prompt", "changes"],
    "additionalProperties": False,
}
# Output caps a provider reads from vendor_params (Ollama: options.num_predict).
_OUTPUT_LIMIT_KEYS = frozenset(
    {"max_tokens", "max_completion_tokens", "max_output_tokens", "num_predict", "stop"}
)
_INPUT_LIMIT = 800
_ANSWER_LIMIT = 600
_RULES_HEADING = "Rules learned from review:"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass(frozen=True)
class Rewrite:
    template: str
    changes: str
    calls: int
    refused: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        return not self.refused


def rule_hints(rules: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Each rule's hint, by the id its outcomes carry."""
    return {str(rule["id"]): str(rule["hint"]) for rule in rules if rule.get("hint")}


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " ..."


def failure_report(
    evaluation: Evaluation, hints: Mapping[str, str], gold_fields: bool
) -> list[str]:
    """One block per record that failed, as the tuner reads it."""
    blocks = []
    for record in evaluation.score.records:
        if record.clean:
            continue
        lines = [f"Record {record.key}"]
        context = evaluation.contexts.get(record.record_id)
        if context:
            lines.append(f"  Input: {_clip(context, _INPUT_LIMIT)}")
        if record.answer is not None:
            answer = json.dumps(record.answer, ensure_ascii=False, default=str)
            lines.append(f"  Answer: {_clip(answer, _ANSWER_LIMIT)}")
        for rule_id, detail in record.failed:
            hint = hints.get(rule_id)
            line = f"  Failed {rule_id}: {detail}" if detail else f"  Failed {rule_id}"
            lines.append(line + (f" (hint: {hint})" if hint else ""))
        if gold_fields and record.gold_misses:
            wanted = ", ".join(f"{name}: {want}" for name, (_, want) in record.gold_misses.items())
            lines.append(f"  Expected: {wanted}")
        blocks.append("\n".join(lines))
    return blocks


def tuner_prompt(
    template: str,
    output_fields: Sequence[str],
    failures: Sequence[str],
    refused: Sequence[str] = (),
) -> str:
    variables = ", ".join(sorted(template_variables(template))) or "(none)"
    parts = [
        "You improve the prompt template of one step of an LLM workflow. The template was "
        "run on a few records, and automatic checks found the failures listed below. "
        "Rewrite the template so that these failures do not happen on any record, not "
        "only on these.",
        "Rules for the rewrite:\n"
        f"- Keep every template variable exactly as written: {variables}. Add no other "
        "variable and no other {{ }} or {% %} block.\n"
        "- Keep the purpose and the output fields of the template. Merge rules into short "
        "lines; do not make the template much longer.\n"
        "- Do not copy one record's answer into the template unless it is listed as "
        "Expected.\n"
        '- Reply with JSON only: {"prompt": "<the whole new template>", '
        '"changes": "<one sentence>"}.',
        f"=== TEMPLATE ===\n{template}",
    ]
    if output_fields:
        parts.append("=== OUTPUT FIELDS ===\n" + ", ".join(output_fields))
    parts.append("=== FAILURES ===\n" + "\n\n".join(failures))
    if refused:
        parts.append(
            "=== YOUR LAST REWRITE WAS REFUSED ===\n"
            + "; ".join(refused)
            + ". Return the whole template again and keep every variable."
        )
    return "\n\n".join(parts)


def parse_reply(reply: Any) -> tuple[str, str]:
    """The template and the change note a tuner reply holds; ("", "") when it holds none."""
    data = reply
    if isinstance(reply, str):
        text = _FENCE.sub("", reply.strip())
        try:
            data = json.loads(text)
        except ValueError:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            try:
                data = json.loads(match.group(0)) if match else None
            except ValueError:
                data = None
    if not isinstance(data, dict) or not isinstance(data.get("prompt"), str):
        return "", ""
    return data["prompt"].strip("\n"), str(data.get("changes") or "")


def rewrite_with_model(
    template: str,
    evaluation: Evaluation,
    *,
    ask: Callable[[str], Any],
    hints: Mapping[str, str],
    output_fields: Sequence[str],
    gold_fields: bool,
) -> Rewrite:
    """Ask the tuner model, once more with the reason when its rewrite is refused."""
    failures = failure_report(evaluation, hints, gold_fields)
    refused: list[str] = []
    calls = 0
    for _ in range(ATTEMPTS):
        calls += 1
        new, changes = parse_reply(ask(tuner_prompt(template, output_fields, failures, refused)))
        refused = (
            ["the reply is not JSON with a 'prompt' field"]
            if not new
            else rewrite_problems(template, new)
        )
        if not refused:
            return Rewrite(new, changes, calls)
    return Rewrite(template, "", calls, tuple(refused))


def rewrite_by_rules(
    template: str, evaluation: Evaluation, hints: Mapping[str, str], gold_fields: bool
) -> Rewrite:
    """The sandbox tuner: add a line per failed rule (its hint, else its id and reason).

    The lines replace the section an earlier round added, so the template does not grow
    round after round.
    """
    lines: dict[str, str] = {}
    examples: list[str] = []
    for record in evaluation.score.records:
        for rule_id, detail in record.failed:
            if rule_id == NO_ANSWER_RULE:
                continue
            lines.setdefault(rule_id, hints.get(rule_id) or f"{rule_id}: {detail}".strip(": "))
        if gold_fields and record.gold_misses and len(examples) < 2:
            examples.append(_example(record))
    base = template.split(f"\n\n{_RULES_HEADING}", 1)[0].rstrip("\n")
    if not lines and not examples:
        return Rewrite(template, "", 0, ("no failure to write a rule for",))
    added = [f"- {line}" for line in lines.values()] + [f"- {line}" for line in examples]
    new = f"{base}\n\n{_RULES_HEADING}\n" + "\n".join(added)
    note = f"added {len(lines)} rule line(s)" + (
        f" and {len(examples)} example(s)" if examples else ""
    )
    problems = rewrite_problems(template, new)
    if problems:
        return Rewrite(template, "", 0, tuple(problems))
    return Rewrite(new, note, 0)


def tuner_config(action_config: Mapping[str, Any], tuner_model: str | None) -> dict[str, Any]:
    """The action's config as the tuner call is sent under: its vendor, the rewrite schema."""
    from agent_actions.llm.side_calls import without_seed
    from agent_actions.prompt.cache_scope import REQUEST_VARIES_PER_RECORD_KEY

    config = {
        # A round with no gain asks the same prompt again, for another rewrite.
        **without_seed(action_config),
        "json_mode": True,
        "schema": REWRITE_SCHEMA,
        "output_schema": REWRITE_SCHEMA,
        "json_output_schema": _JSON_SCHEMA,
        "schema_name": "",
        REQUEST_VARIES_PER_RECORD_KEY: True,
        # The action's own limits fit its answer, not a whole prompt: the provider default.
        "max_tokens": _claude_limit(action_config),
        "stop": None,
    }
    vendor_params = config.get("vendor_params")
    if isinstance(vendor_params, dict):
        config["vendor_params"] = _without_output_limits(vendor_params)
    if tuner_model:
        # The level was checked for the action's model.
        config |= {"model_name": tuner_model, "reasoning": None}
    return config


def _claude_limit(action_config: Mapping[str, Any]) -> int | None:
    """The action's own ``max_tokens`` where a Claude action has more room than with none.

    Claude has no default: agac sends one, and the thinking of the tuner counts against it.
    """
    vendor_params = action_config.get("vendor_params")
    settings = {**action_config, **(vendor_params if isinstance(vendor_params, dict) else {})}
    limit = settings.get("max_tokens")
    if str(action_config.get("model_vendor") or "").lower() != "anthropic":
        return None
    return limit if isinstance(limit, int) and limit > DEFAULT_MAX_TOKENS else None


def _without_output_limits(vendor_params: Mapping[str, Any]) -> dict[str, Any]:
    """*vendor_params* without the keys that cap the length of an answer."""
    kept = {k: v for k, v in vendor_params.items() if k not in _OUTPUT_LIMIT_KEYS}
    options = kept.get("options")
    if isinstance(options, dict):
        kept["options"] = {k: v for k, v in options.items() if k not in _OUTPUT_LIMIT_KEYS}
    return kept


def model_asker(
    action_config: Mapping[str, Any], action_name: str, tuner_model: str | None
) -> Callable[[str], Any]:
    """Send one tuner prompt with the action's vendor, to the tuner model when one is set."""
    # Deferred: the client stack is heavy and a sandbox tuning never needs it.
    from agent_actions.llm.providers.usage_tracker import counted_as
    from agent_actions.llm.realtime.services.invocation import ClientInvocationService
    from agent_actions.output.response.response_builder import ResponseBuilder
    from agent_actions.output.response.schema import ResponseSchemaCompiler

    config = tuner_config(action_config, tuner_model)
    vendor = str(config.get("model_vendor") or "")
    schema, _ = ResponseSchemaCompiler().compile(config, vendor, "")

    def ask(prompt: str) -> Any:
        with counted_as(TUNER_KIND):
            result = ClientInvocationService.invoke_client(
                model_vendor=vendor,
                agent_config=config,
                prompt_config=prompt,
                context_data="",
                schema=schema,  # type: ignore[arg-type]
                granularity="record",
                action_name=f"{action_name}_{TUNER_KIND}",
            )
        return ResponseBuilder.unwrap(result, config) if result else None

    return ask


def _example(record: RecordScore) -> str:
    wanted = ", ".join(f"{name}: {want}" for name, (_, want) in record.gold_misses.items())
    return f"Record {record.key} should give {wanted}"
