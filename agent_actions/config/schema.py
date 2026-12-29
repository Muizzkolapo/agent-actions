"""Schema definitions for the new workflow format."""

import difflib
import re
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from agent_actions.config.types import Granularity, RunMode
from agent_actions.connections.base import WriteMode
from agent_actions.errors import ConfigurationError
from agent_actions.guards import GuardParser, parse_guard_config
from agent_actions.input.context.normalizer import (
    OPTIONAL_DIRECTIVE,
    hand_written_optional_error,
    split_optional_observe,
)
from agent_actions.traces.metric_names import metric_name

# Measured: a transposition or a dropped letter scores 0.667 and above, a
# spelling belonging to no field 0.600 and below. Distinct names still collide,
# so a suggestion is a guess offered beside the full list, not a diagnosis.
NEAR_MISS_CUTOFF = 0.65
_SQLITE_MAX_INT = 2**63 - 1

# Directives that belong under `context_scope:`, mapped to the spelling each is
# read under — nothing has ever read one under `drops`.
_CONTEXT_SCOPE_LIST_DIRECTIVES = {
    "observe": "observe",
    "passthrough": "passthrough",
    "drop": "drop",
    "drops": "drop",
}


def refuse_context_scope_siblings(data: Any, surface: str) -> Any:
    """Refuse a list directive written as a key of *surface* rather than under context_scope.

    Called by every block that carries agent settings, including the ones whose
    models allow extras and so refuse nothing by leaving a field undeclared.
    """
    if not isinstance(data, dict):
        return data
    stray = sorted(str(key) for key in data if str(key) in _CONTEXT_SCOPE_LIST_DIRECTIVES)
    if not stray:
        return data

    article = "an" if surface[0] in "aeiou" else "a"
    named = data.get("name") or data.get("agent_type")
    where = f"{surface} '{named}': " if isinstance(named, str) and named else ""
    raise ValueError(
        where
        + "; ".join(
            f"'{key}' is a context_scope directive, not {article} {surface} key" for key in stray
        )
        + "; indent under context_scope:\n"
        "  context_scope:\n"
        f"    {_CONTEXT_SCOPE_LIST_DIRECTIVES[stray[0]]}:\n"
        "      - source.*"
    )


def _plain_observe_references(context_scope: Any) -> Any:
    """Read both optional observe forms into the one shape the run reads.

    Only the normaliser writes ``optional``, and it never hands its output back here.
    """
    try:
        if isinstance(context_scope, dict) and OPTIONAL_DIRECTIVE in context_scope:
            raise hand_written_optional_error()
        return split_optional_observe(context_scope)
    except ConfigurationError as e:
        raise ValueError(str(e)) from e


def refuse_blank_output_field(data: Any, surface: str) -> Any:
    """Refuse `output_field:` written with no value.

    A blank key counts as set and is dumped as None, which beats the default
    `raw_response` and reaches pre-flight as a name that cannot be sorted.
    """
    if isinstance(data, dict) and "output_field" in data and data["output_field"] is None:
        raise ValueError(
            f"{surface} key 'output_field' is present with no value — omit it to take "
            f"the default 'raw_response', or give it a field name"
        )
    return data


def refuse_undeclared_keys(data: Any, model: type[BaseModel], surface: str) -> Any:
    """Name every undeclared key, what each resembles, and the keys *surface* takes.

    The list is unconditional: a guess is a string-distance match, so it lands on
    a real field often enough that a reader given only the guess is left with
    nothing when it is wrong.
    """
    if not isinstance(data, dict):
        return data
    accepted = sorted(model.model_fields)
    stray = sorted(str(key) for key in data if str(key) not in accepted)
    if not stray:
        return data

    problems = []
    for key in stray:
        near = difflib.get_close_matches(key, accepted, n=1, cutoff=NEAR_MISS_CUTOFF)
        problems.append(
            f"unknown {surface} key '{key}' — did you mean '{near[0]}'?"
            if near
            else f"unknown {surface} key '{key}'"
        )
    problems.append(f"valid {surface} keys are " + ", ".join(accepted))
    raise ValueError("; ".join(problems))


def _reasoning_word(value: Any) -> Any:
    """*value* as the word it was written as: YAML reads a bare ``off`` as false."""
    if value is False:
        return "off"
    if value is True:
        raise ValueError(
            "true is not a level; YAML reads a bare on, yes or true as true. Use off, low, "
            "medium, high or max"
        )
    if value in (0, "0"):
        raise ValueError(
            '0 is not a level; a bare off in the range of versions is read as 0. Write "off" '
            "in quotes there"
        )
    return value


ReasoningLevel = Annotated[
    Literal["off", "low", "medium", "high", "max"], BeforeValidator(_reasoning_word)
]


def _validate_bool_or_mapping(v: Any, field_name: str, usage_hint: str) -> Any:
    if v is False or v is None:
        return None
    if v is True:
        raise ValueError(f"{field_name}: true is not valid; {usage_hint}")
    return v


class ActionKind(str, Enum):
    """Types of actions in the workflow."""

    LLM = "llm"
    TOOL = "tool"
    HITL = "hitl"
    SOURCE = "source"  # Special: workflow input data
    SEED = "seed"  # Special: static seed data

    @classmethod
    def _missing_(cls, value):
        if isinstance(value, str):
            lower = value.lower()
            for member in cls:
                if member.value == lower:
                    return member
        return None


class VersionConfig(BaseModel):
    """Configuration for version-based actions.

    Validated by the render step rather than by the workflow model: the block is
    stripped from the action as it expands, so nothing downstream ever sees it.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        return refuse_undeclared_keys(data, cls, "versions")

    param: str = Field(default="i", description="Parameter name for version variable")
    range: list[int | str] = Field(  # noqa: A003 — shadows builtin; rename breaks YAML compat
        default=[1, 1],
        description="Two ints for an inclusive range, or the values to expand over",
    )

    @field_validator("range")
    @classmethod
    def _a_range_expands_to_something(cls, value: list[int | str]) -> list[int | str]:
        """Reject a range that expands to no versions, or a pair that cannot count.

        Two elements are a start and an end; three or more are the values
        themselves, which may be names. Either way an empty expansion deletes the
        action from the workflow, and the only report is a dangling-dependency
        error against whatever depended on it.
        """
        if not value:
            raise ValueError(
                "an empty range expands to no versions, which removes the action; "
                "give the range at least one value"
            )
        if len(value) == 2:
            bounds = [v for v in value if isinstance(v, int)]
            if len(bounds) != 2:
                raise ValueError(
                    f"a two-element range is always read as an inclusive [start, end] of "
                    f"integers; got {value!r} — a pair of non-numeric values has no "
                    f"spelling here, so use integers, or list three or more values"
                )
            if bounds[0] > bounds[1]:
                raise ValueError(
                    f"an inclusive [start, end] range counts upwards, so it expands to "
                    f"no versions and removes the action; got {value!r}"
                )
        return value


def version_values(action_name: str, version_config: Any) -> list[int | str]:
    """The values a versions block expands to, in order.

    Shared so the expander and any reader of raw YAML agree on the rule. A two-element range
    is a start and an end, inclusive; any other length is a literal list.
    """
    validated = validate_version_block(version_config, action_name)
    if len(validated.range) == 2:
        start, end = int(validated.range[0]), int(validated.range[1])
        return list(range(start, end + 1))
    return list(validated.range)


def version_variant_names(action_name: str, version_config: Any) -> list[str]:
    """The agent names a versions block expands to, in order."""
    return [f"{action_name}_{value}" for value in version_values(action_name, version_config)]


def branch_origins(origins: dict[str, dict[str, Any]]) -> str:
    """A sentence per branch naming the actions of *origins* it defines; empty for none.

    *origins* maps an action name to its ``_include`` metadata.
    """
    by_branch: dict[tuple[str, str], list[str]] = {}
    for name, origin in origins.items():
        by_branch.setdefault((origin["branch"], origin["branch_file"]), []).append(name)
    return " ".join(
        f"{', '.join(repr(n) for n in members)} "
        f"{'comes' if len(members) == 1 else 'come'} from branch '{branch}' ({file})."
        for (branch, file), members in by_branch.items()
    )


def validate_version_block(version_config: Any, action_name: str) -> VersionConfig:
    """Validate a `versions:` block and return it, for the expansion to read.

    The last point on the load path that holds the block: the expansion below drops
    it, so an undeclared key would otherwise be replaced by a default and
    never reported. Returned rather than discarded so the expansion reads the same
    coerced values that were validated.
    """
    try:
        return VersionConfig.model_validate(version_config)
    except ValidationError as e:
        # Raised without a cause because the user-facing message is taken from the
        # root of the chain: chaining the pydantic error would print its dump and
        # drop the action name, which is the only way to find the block.
        raise ConfigurationError(
            "; ".join(_version_reason(action_name, err) for err in e.errors()),
            context={"action_name": action_name, "operation": "expand_versioned_action"},
        ) from None


def _version_reason(action_name: str, error: Any) -> str:
    """One pydantic error as a sentence naming the action and the key at fault."""
    message = str(error["msg"]).removeprefix("Value error, ")
    where = ".".join(str(part) for part in error["loc"])
    return f"action '{action_name}': " + (f"versions.{where}: {message}" if where else message)


class ChunkConfig(BaseModel):
    """The chunking settings, under the names the chunker reads them by.

    Typed because an undeclared key here is silently replaced by the hardcoded
    default at split time: `overlap` was read for `chunk_overlap` for long
    enough that both spellings are written in the wild.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        return refuse_undeclared_keys(data, cls, "chunk_config")

    chunk_size: int | None = Field(
        default=None, gt=0, description="Characters or tokens per chunk"
    )
    chunk_overlap: int | None = Field(
        default=None, ge=0, description="Overlap between consecutive chunks"
    )
    tokenizer_model: str | None = Field(default=None, description="Tokenizer used to measure size")
    split_method: str | None = Field(default=None, description="How text is split into chunks")
    field: str | None = Field(
        default=None,
        description="The field of each staged record to split into parts, as source.<name>",
    )

    @field_validator("field")
    @classmethod
    def _one_top_level_field(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name = split_field_name(value)
        if not name or "." in name:
            raise ValueError(
                f"field '{value}' must name one top-level field of the staged record, "
                "as source.<name> or <name>"
            )
        return value


# The characters the store keys an action by. It strips a name, so ' a' and 'a' would meet.
_ACTION_NAME = re.compile(r"[A-Za-z0-9_\-./](?:[A-Za-z0-9_\-./ ]*[A-Za-z0-9_\-./])?")


def split_field_name(field: str) -> str:
    """The staged record's key that ``chunk_config.field`` names."""
    return field.removeprefix("source.")


class MergePattern(str, Enum):
    """Patterns for version output consumption."""

    MERGE = "merge"
    MATCH = "match"


class VersionConsumptionConfig(BaseModel):
    """Configuration for consuming version outputs."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., description="Base name of the version action to consume")
    pattern: MergePattern = Field(
        default=MergePattern.MERGE, description="Pattern for merging version outputs"
    )


class RetryConfig(BaseModel):
    """Configuration for retry behavior on transport-layer failures."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Whether retry is enabled")
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Attempts per record in all, the first call or batch included (1-10)",
    )
    on_exhausted: Literal["return_last", "raise"] = Field(
        default="return_last",
        description="Behavior when max_attempts exhausted: return_last or raise",
    )
    base_delay: float = Field(
        default=1.0,
        gt=0,
        le=300,
        description="Backoff limit in seconds after the first failed attempt; doubles "
        "each attempt",
    )
    max_delay: float = Field(
        default=60.0,
        gt=0,
        le=3600,
        description="Longest wait in seconds, a provider's Retry-After included",
    )

    @model_validator(mode="after")
    def validate_max_delay_covers_base_delay(self) -> "RetryConfig":
        if self.max_delay < self.base_delay:
            raise ValueError(
                f"max_delay ({self.max_delay:g}) must be at least base_delay ({self.base_delay:g})"
            )
        return self


class HitlConfig(BaseModel):
    """Configuration for Human-in-the-Loop actions."""

    model_config = ConfigDict(extra="forbid")

    port: int = Field(
        default=3001,
        ge=1024,
        le=65535,
        description="Port for approval UI server",
    )
    instructions: str = Field(
        ...,
        min_length=1,
        description="Instructions displayed to user in review UI",
    )
    timeout: int = Field(
        default=300,
        ge=5,
        le=3600,
        description="Timeout in seconds (default 5 min, max 1 hour, min 5s)",
    )
    require_comment_on_reject: bool = Field(
        default=True,
        description="Require comment when rejecting",
    )
    rejection_reasons: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Optional list of rejection reason labels shown in the review UI",
    )
    render_fields: dict[str, Literal["markdown", "html", "code", "text"]] = Field(
        default_factory=dict,
        description="How the review UI shows each named field: markdown (the default), html "
        "(in a sandboxed frame that runs no script), code or text",
    )
    preview_mode: Literal["rendered", "raw"] = Field(
        default="rendered",
        description="The view the review UI opens in; the reviewer can switch it",
    )

    @field_validator("rejection_reasons")
    @classmethod
    def _validate_rejection_reasons(cls, v: list[str]) -> list[str]:
        return [r.strip() for r in v if r and r.strip()]


class _RetryValidators(BaseModel):
    """Shared before-mode coercion for the retry shorthand field."""

    @field_validator("retry", mode="before", check_fields=False)
    @classmethod
    def validate_retry(cls, v):
        return _validate_bool_or_mapping(v, "retry", "use retry: {max_attempts: N} or omit")


class ExpectConfig(BaseModel):
    """Binds an expectation suite to an action, with its enforcement policy."""

    model_config = ConfigDict(extra="forbid")

    suite: str | None = Field(
        default=None,
        description="Schema-path file whose rules — on its fields, in its own "
        "expectations: block, or both — supply this action's; "
        "omitted with no inline list, the action's own schema: file is read",
    )
    expectations: list[dict[str, Any]] | None = Field(
        default=None, description="Inline expectation list, in place of a named suite"
    )
    max_iterations: int = Field(
        default=3, ge=1, le=10, description="Maximum generate-validate-repair iterations (1-10)"
    )
    repair: str | dict[str, Any] = Field(
        default="auto",
        description="none (observe), retry (re-run prompt), or auto (composed feedback); "
        "the {prompt: $wf.X} mapping form is reserved and not implemented yet",
    )
    structural: str | dict[str, Any] = Field(
        default="retry",
        description="How a schema failure is regenerated: retry (re-send the original prompt), "
        "auto (send the schema feedback), or {prompt: $wf.X}; repair: governs rule failures",
    )
    on_exhausted: Literal["return_last", "fail", "raise"] = Field(
        default="return_last",
        description="Behavior when iterations exhaust: return_last, fail (tombstone), or raise",
    )
    judge_budget: int | None = Field(
        default=None,
        ge=1,
        description="Max real judge LLM calls this action's suite may make across the run; "
        "None is uncapped",
    )
    judge_mode: Literal["batch", "online"] | None = Field(
        default=None,
        description="How llm_judge calls are sent: batch (as batches of their own) or online; "
        "omitted, as the action runs. batch needs run_mode: batch",
    )

    @field_validator("repair", "structural")
    @classmethod
    def validate_repair(cls, v):
        if isinstance(v, str):
            if v not in ("none", "retry", "auto"):
                raise ValueError(f"repair must be one of: none, retry, auto. Got: {v!r}")
            return v
        if isinstance(v, dict):
            if set(v) != {"prompt"}:
                raise ValueError(
                    f"repair mapping takes exactly one key, 'prompt'. Got: {sorted(v)}"
                )
            return v
        raise ValueError(f"repair must be a string or a mapping, got {type(v).__name__}")

    @model_validator(mode="after")
    def validate_suite_source(self):
        if self.suite is not None and self.expectations is not None:
            raise ValueError(
                "expect takes at most one of:\n"
                "  suite: my_rules        # a schema-path file with an expectations: block\n"
                "  expectations: [...]    # an inline list\n"
                "Omit both to read the rules of the action's own schema."
            )
        if self.suite == "":
            raise ValueError(
                "suite: must not be empty; name a schema-path file, or omit the "
                "key to read the action's own schema"
            )
        if self.expectations == []:
            raise ValueError(
                "expectations: must not be an empty list; add entries, or omit "
                "the key to read the action's own schema"
            )
        return self

    @model_validator(mode="after")
    def validate_observe_mode_has_no_loop_keys(self):
        if self.repair == "none":
            offenders = sorted({"max_iterations", "on_exhausted"} & self.model_fields_set)
            if offenders:
                raise ValueError(
                    f"repair: none never loops, so {offenders} have no meaning. "
                    "Remove them, or choose repair: retry or repair: auto."
                )
        return self


class CompareMetricConfig(BaseModel):
    """How ``agac traces --stats`` reads one metric: a field, ``answer.*`` or ``rule.*``."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        description="The metric: a field of the action's answer (answer, or field.answer), "
        "answer.empty, answer.parse_error, answer.length, rule.all or rule.<id>",
    )
    direction: Literal["higher_is_better", "lower_is_better", "none"] | None = Field(
        default=None, description="Which way is good; none reports up or down and never fails"
    )
    margin: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="How far the metric may move the bad way: points of a rate (0.03 = 3 "
        "points), or the field's own unit for a number",
    )
    kind: Literal["boolean", "label", "number", "text"] | None = Field(
        default=None, description="The kind of a field, in place of the one its schema gives"
    )


class CompareConfig(BaseModel):
    """How ``agac traces --diff --stats`` compares two runs of the action.

    It changes no run: an edit of it runs nothing again.
    """

    model_config = ConfigDict(extra="forbid")

    exclude: list[str] = Field(
        default_factory=list, description="Fields (or metric names) to leave out of the table"
    )
    metrics: list[CompareMetricConfig] = Field(
        default_factory=list, description="A direction, margin or kind for named metrics"
    )
    margin: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="The margin of each rate with a direction, in points (0.03 = 3 points)",
    )
    fail_on: Literal["inferior", "worse"] | None = Field(
        default=None, description="Make --stats a gate; the --fail-on flag wins"
    )
    alpha: float | None = Field(
        default=None, gt=0, lt=1, description="The corrected p-value below which a change counts"
    )
    min_pairs: int | None = Field(
        default=None, ge=2, description="The fewest pairs a metric needs for a test (20)"
    )
    correction: Literal["benjamini-hochberg", "holm"] | None = Field(
        default=None, description="How the p-values are corrected for the number of metrics"
    )

    @model_validator(mode="after")
    def _each_metric_once(self) -> "CompareConfig":
        names = [metric_name(metric.name) for metric in self.metrics]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"compare.metrics names {', '.join(repeated)} more than once")
        return self


# The checked records an action's failure limit may count as bad.
FailureLimitCount = Literal["failed", "exhausted", "failed_checks", "passthrough"]
_DEFAULT_FAILURE_LIMIT_COUNT: tuple[FailureLimitCount, ...] = ("failed", "exhausted")


class FailureLimitConfig(BaseModel):
    """When too many checked records of one action are bad, stop the run before the next action.

    Checked records are all records but unprocessed, guard-skipped, filtered, skipped and
    deferred ones. An action's block merges over the workflow's ``defaults:`` block key by key.
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        return refuse_undeclared_keys(data, cls, "failure_limit")

    max_share: float = Field(
        default=0.2,
        strict=True,
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="The run stops when the share of bad records is above this (0-1)",
    )
    min_records: int = Field(
        default=20,
        strict=True,
        ge=1,
        description="The fewest checked records an action needs before the limit applies",
    )
    count: list[FailureLimitCount] = Field(
        default_factory=lambda: list(_DEFAULT_FAILURE_LIMIT_COUNT),
        min_length=1,
        description="The dispositions that count as bad: failed, exhausted, failed_checks, "
        "passthrough",
    )


class ActionConfig(_RetryValidators):
    """Configuration for a workflow action."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_context_scope_siblings(cls, data: Any) -> Any:
        return refuse_blank_output_field(
            refuse_context_scope_siblings(data, "action"),
            "action",
        )

    name: str = Field(..., description="Unique action name")
    intent: str = Field(..., description="Clear description of action purpose")
    kind: ActionKind = Field(default=ActionKind.LLM, description="Type of action")
    impl: str | None = Field(default=None, description="Implementation path for tool actions")
    args: dict[str, Any] | None = Field(
        default=None,
        description="Keyword arguments passed to the tool function as written (tool actions)",
    )
    terminal: bool = Field(
        default=False,
        description="A tool action whose side effect is its output: it needs no schema, its "
        "records pass through unchanged and no action may depend on it",
    )
    model_vendor: str | None = Field(
        default=None, description="Model vendor (openai, anthropic, etc.)"
    )
    model_name: str | None = Field(default=None, description="Model name")
    output_schema: str | dict[str, Any] | None = Field(
        default=None,
        description="Output schema",
        alias="schema",  # noqa: A003 — shadows builtin; rename breaks YAML compat
    )
    schema_options: list[str] | None = Field(
        default=None,
        description="Schema names a schema: dispatch_task(...) may choose from, one per record",
    )
    granularity: Granularity | None = Field(default=None, description="Execution granularity")
    guard: str | dict[str, Any] | None = Field(
        default=None, description="Condition for action execution"
    )
    versions: VersionConfig | None = Field(default=None, description="Version configuration")
    version_consumption: VersionConsumptionConfig | None = Field(
        default=None, description="Version output consumption configuration"
    )
    expect: ExpectConfig | None = Field(
        default=None, description="Output expectations and their enforcement policy"
    )
    compare: CompareConfig | None = Field(
        default=None,
        description="How agac traces --diff --stats compares two runs of this action",
    )
    retry: RetryConfig | None = Field(
        default=None, description="Retry configuration for transport-layer failures"
    )
    failure_limit: FailureLimitConfig | None = Field(
        default=None,
        description="Stop the run after this action when too many of its records are bad",
    )
    prompt: str | None = Field(default=None, description="Prompt template or reference")
    dependencies: list[str] = Field(
        default_factory=list, description="List of upstream dependencies"
    )
    hitl: HitlConfig | None = Field(
        default=None,
        description="HITL configuration (required when kind=hitl)",
    )
    on_empty: Literal["warn", "error", "skip"] = Field(
        default="warn",
        description="Behavior when action produces empty output: warn (log warning), "
        "error (fail workflow), skip (continue, emit event)",
    )
    defaults: dict[str, Any] | None = Field(
        default=None,
        description="Per-output-field default values a tool UDF is expected to "
        "synthesize when upstream input omits the field. The dag-fit preflight "
        "check takes a declared field as returned by the tool and does not "
        "report it. The framework does not apply these "
        "defaults automatically — the UDF must produce them.",
    )

    # --- Fields from SIMPLE_CONFIG_FIELDS (not already above) ---
    api_key: SecretStr | None = Field(default=None, description="API key")
    base_url: str | None = Field(default=None, description="Base URL for vendors like Ollama")
    run_mode: RunMode | None = Field(default=None, description="Execution run mode")
    is_operational: bool | None = Field(default=None, description="Whether action is enabled")
    json_mode: bool | None = Field(default=None, description="JSON mode setting")
    prompt_debug: bool | None = Field(default=None, description="Debug output for prompts")
    output_field: str | None = Field(default=None, description="Output field name")
    context_block: Literal["auto", "all", "none"] | None = Field(
        default=None,
        description="Observed fields sent in the context block: auto (those the prompt does "
        "not print), all, or none",
    )
    temperature: float | None = Field(
        default=None, ge=0.0, le=2.0, description="Generation temperature"
    )
    max_tokens: int | None = Field(default=None, description="Maximum tokens")
    request_timeout: float | None = Field(
        default=None,
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="Seconds one LLM request may take before it fails as a retriable error",
    )
    context_window: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        description="Tokens of prompt the model reads; outranks agac's table of models",
    )
    top_p: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Top-p sampling parameter"
    )
    top_k: int | None = Field(
        default=None, ge=1, description="Top-k sampling (every vendor except OpenAI and Groq)"
    )
    frequency_penalty: float | None = Field(
        default=None,
        ge=-2.0,
        le=2.0,
        description="Frequency penalty (OpenAI, Groq, Cohere, Ollama)",
    )
    presence_penalty: float | None = Field(
        default=None,
        ge=-2.0,
        le=2.0,
        description="Presence penalty (OpenAI, Groq, Cohere, Ollama)",
    )
    seed: int | None = Field(
        default=None, description="Sampling seed (OpenAI, Gemini, Groq, Cohere, Ollama)"
    )
    reasoning: ReasoningLevel | None = Field(
        default=None, description="How much the model reasons before it answers"
    )
    stop: str | list[str] | None = Field(default=None, description="Stop sequences")
    vendor_params: dict[str, Any] | None = Field(
        default=None,
        description="Request parameters passed to the vendor SDK as written, over the "
        "defaults' key by key",
    )

    # --- Runtime-consumed keys (from AgentConfig) ---
    enable_prompt_caching: bool | None = Field(
        default=None, description="Enable Anthropic prompt caching"
    )

    # --- Limit controls ---
    record_limit: int | None = Field(
        default=None, ge=1, description="Max records per file, at any action"
    )
    file_limit: int | None = Field(default=None, ge=1, description="Max files to walk per action")

    # --- Batch concurrency (Ollama only) ---
    batch_max_workers: int | None = Field(
        default=None, ge=1, le=32, description="Max concurrent workers for Ollama batch processing"
    )

    # --- Online record concurrency (LLM actions) ---
    record_concurrency: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=32,
        description="Records of an online LLM action in flight at once (1-32; default 1)",
    )

    # --- Expander-consumed keys ---
    chunk_config: ChunkConfig | None = Field(default=None, description="Chunking configuration")
    chunk_size: int | None = Field(default=None, gt=0, description="Chunk size")
    chunk_overlap: int | None = Field(default=None, ge=0, description="Chunk overlap")
    tokenizer_model: str | None = Field(default=None, description="Tokenizer used to measure size")
    split_method: str | None = Field(default=None, description="How text is split into chunks")
    context_scope: dict[str, Any] | None = Field(
        default=None, description="Context scope configuration"
    )

    # --- Internal (injected by render step) ---
    version_context: dict[str, Any] | None = Field(
        default=None, alias="_version_context", description="Version context injected by renderer"
    )
    include_context: dict[str, Any] | None = Field(
        default=None, alias="_include", description="Branch origin injected by renderer"
    )
    sends_elsewhere: bool | None = Field(
        default=None,
        alias="_sends_elsewhere",
        description="A record the guard filters went to another branch, injected by renderer",
    )
    gathers: bool | None = Field(
        default=None,
        alias="_gathers",
        description="Records sent elsewhere above come back here, injected by renderer",
    )
    builtin: dict[str, Any] | None = Field(
        default=None,
        alias="_builtin",
        description="A tool agac runs itself (route, pick) and its settings, injected by renderer",
    )

    @model_validator(mode="after")
    def validate_kind_requirements(self):
        """Ensure kind-specific fields are present."""
        if self.kind == ActionKind.HITL and self.hitl is None:
            raise ValueError(f"HITL action '{self.name}' requires 'hitl' configuration block")
        if self.kind == ActionKind.TOOL and not self.impl:
            raise ValueError(f"Tool action '{self.name}' requires 'impl' (implementation path)")
        if self.terminal and self.builtin is not None:
            raise ValueError(
                f"Action '{self.name}' sets 'terminal', which a built-in tool does not take. "
                "Remove 'terminal'."
            )
        if self.args is not None and self.builtin is not None:
            raise ValueError(
                f"Action '{self.name}' sets 'args', which a built-in tool does not take. "
                "Remove 'args'."
            )
        if self.builtin is not None:
            self._check_builtin()
        return self

    def _check_builtin(self) -> None:
        """Refuse a ``_builtin`` spec its tool cannot run, before the run starts."""
        from agent_actions.llm.providers.tools.builtin_spec import checked_builtin

        spec = checked_builtin(self.builtin)
        expected = f"agac.{spec['tool']}"
        if self.impl != expected:
            raise ValueError(
                f"Action '{self.name}' runs the built-in tool '{spec['tool']}', so its 'impl' "
                f"must be '{expected}', not {self.impl!r}"
            )
        missing = [name for name in spec.get("of", []) if name not in self.dependencies]
        if missing:
            raise ValueError(
                f"Action '{self.name}' picks from {', '.join(missing)}, which it does not "
                "depend on. List each action of 'of' under 'dependencies'."
            )
        if spec["tool"] == "retrieve":
            refs = [*spec["query"], *(r for r in spec["where"].values() if isinstance(r, str))]
            unread = sorted(
                {ref.split(".", 1)[0] for ref in refs} - {"source", *self.dependencies}
            )
            if unread:
                raise ValueError(
                    f"Action '{self.name}' retrieves with {', '.join(unread)}, which it does "
                    "not depend on."
                )

    @field_validator("context_scope")
    @classmethod
    def _plain_observe(cls, v: Any) -> Any:
        return _plain_observe_references(v)

    @field_validator("guard")
    @classmethod
    def validate_guard(cls, v):
        """Validate guard expressions for safety."""
        if v:
            if isinstance(v, str):
                GuardParser.parse(v)
            elif isinstance(v, dict):
                parse_guard_config(v)
            else:
                raise ValueError(f"Guard must be string or dict, got {type(v)}")
        return v


class DefaultsConfig(_RetryValidators):
    """Default configuration applied to all actions."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        return refuse_undeclared_keys(
            refuse_blank_output_field(
                refuse_context_scope_siblings(data, "defaults"),
                "defaults",
            ),
            cls,
            "defaults",
        )

    @field_validator("context_scope")
    @classmethod
    def _plain_observe(cls, v: Any) -> Any:
        return _plain_observe_references(v)

    model_vendor: str | None = Field(default=None, description="Default model vendor")
    model_name: str | None = Field(default=None, description="Default model name")
    json_mode: bool | None = Field(default=None, description="Default JSON mode setting")
    granularity: Granularity | None = Field(default=None, description="Default granularity")
    run_mode: RunMode | None = Field(default=None, description="Default run mode")
    data_source: str | dict[str, Any] | None = Field(
        default=None,
        description="Default data source for start-node input",
    )
    hitl_timeout: int | None = Field(
        default=None,
        ge=5,
        le=3600,
        description="Default HITL timeout in seconds for all hitl actions",
    )
    guard_timeout: float | None = Field(
        default=None,
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="Default seconds a condition guard may take on one record (default 5)",
    )

    # --- Fields from SIMPLE_CONFIG_FIELDS (not already above) ---
    api_key: SecretStr | None = Field(default=None, description="Default API key")
    base_url: str | None = Field(default=None, description="Default base URL")
    kind: ActionKind | None = Field(default=None, description="Default action kind")
    is_operational: bool | None = Field(default=None, description="Default operational flag")
    # Not nullable like its siblings: a blank `on_empty:` is refused here rather than
    # reaching the agent as None. Left unset, the "warn" is not dumped, so a project
    # default still applies.
    on_empty: Literal["warn", "error", "skip"] = Field(
        default="warn", description="Default behavior when an action produces empty output"
    )
    prompt_debug: bool | None = Field(default=None, description="Default prompt debug setting")
    output_field: str | None = Field(default=None, description="Default output field name")
    context_block: Literal["auto", "all", "none"] | None = Field(
        default=None, description="Default observed fields sent in the context block"
    )
    temperature: float | None = Field(
        default=None, ge=0.0, le=2.0, description="Default temperature"
    )
    max_tokens: int | None = Field(default=None, description="Default max tokens")
    request_timeout: float | None = Field(
        default=None,
        strict=True,
        gt=0,
        allow_inf_nan=False,
        description="Default seconds one LLM request may take before it fails",
    )
    context_window: int | None = Field(
        default=None,
        strict=True,
        gt=0,
        description="Default tokens of prompt the model reads; outranks agac's table of models",
    )
    top_p: float | None = Field(default=None, ge=0.0, le=1.0, description="Default top-p")
    top_k: int | None = Field(
        default=None, ge=1, description="Default top-k (every vendor except OpenAI and Groq)"
    )
    frequency_penalty: float | None = Field(
        default=None,
        ge=-2.0,
        le=2.0,
        description="Default frequency penalty (OpenAI, Groq, Cohere, Ollama)",
    )
    presence_penalty: float | None = Field(
        default=None,
        ge=-2.0,
        le=2.0,
        description="Default presence penalty (OpenAI, Groq, Cohere, Ollama)",
    )
    seed: int | None = Field(
        default=None, description="Default sampling seed (OpenAI, Gemini, Groq, Cohere, Ollama)"
    )
    reasoning: ReasoningLevel | None = Field(
        default=None, description="Default reasoning level of the model"
    )
    stop: str | list[str] | None = Field(default=None, description="Default stop seq")
    vendor_params: dict[str, Any] | None = Field(
        default=None, description="Default request parameters passed to the vendor SDK"
    )
    retry: RetryConfig | None = Field(default=None, description="Default retry configuration")
    expect: ExpectConfig | None = Field(
        default=None,
        description="Default output expectations and enforcement policy; an action's own "
        "expect: block merges over this key by key",
    )
    compare: CompareConfig | None = Field(
        default=None,
        description="Default comparison settings; an action's own compare: block merges over "
        "this key by key, and its metrics by name",
    )
    failure_limit: FailureLimitConfig | None = Field(
        default=None,
        description="Default failure limit; an action's own failure_limit: block merges over "
        "this key by key",
    )

    # --- Expander-consumed keys ---
    context_scope: dict[str, Any] | None = Field(default=None, description="Default ctx scope")
    chunk_config: ChunkConfig | None = Field(
        default=None, description="Default chunk configuration"
    )
    chunk_size: int | None = Field(default=None, gt=0, description="Default chunk size")
    chunk_overlap: int | None = Field(default=None, ge=0, description="Default chunk overlap")

    # --- Read out of defaults by field inheritance ---
    enable_prompt_caching: bool | None = Field(
        default=None, description="Default Anthropic prompt caching setting"
    )
    tokenizer_model: str | None = Field(default=None, description="Default tokenizer model")
    split_method: str | None = Field(default=None, description="Default chunk split method")

    # --- Limit controls ---
    record_limit: int | None = Field(default=None, ge=1, description="Default record limit")
    file_limit: int | None = Field(default=None, ge=1, description="Default file limit")

    # --- Batch concurrency (Ollama only) ---
    batch_max_workers: int | None = Field(
        default=None,
        ge=1,
        le=32,
        description="Default max concurrent workers for Ollama batch processing",
    )
    record_concurrency: int | None = Field(
        default=None,
        strict=True,
        ge=1,
        le=32,
        description="Default records of an online LLM action in flight at once (1-32)",
    )


def dump_defaults(defaults: DefaultsConfig | None) -> dict[str, Any]:
    """The keys a ``defaults:`` block sets, as the expander reads them."""
    if defaults is None:
        return {}
    return defaults.model_dump(mode="python", exclude_unset=True, by_alias=True)


class StorageConfig(BaseModel):
    """Storage maintenance knobs, read off the workflow's own top-level `storage:`."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        data = refuse_undeclared_keys(data, cls, "storage")
        if isinstance(data, dict):
            blank = sorted(str(key) for key, value in data.items() if value is None)
            if blank:
                # An empty key beats the default, because the consumer reads the
                # raw dict; for retention that None then reaches a `< 1`.
                raise ValueError(
                    "; ".join(
                        f"storage key '{key}' is present with no value — omit it to take "
                        f"the default, or give it a number"
                        for key in blank
                    )
                )
        return data

    # ge=0 because both enforcers open `if <value> < 1: return`; strict because the
    # consumer reads the raw dict, so a coerced "10" reaches it as the string; the
    # ceiling is SQLite's, past which OFFSET raises an OverflowError nothing catches.
    prompt_trace_retention_runs: int | None = Field(
        default=None,
        ge=0,
        le=_SQLITE_MAX_INT,
        strict=True,
        description="Calendar days of prompt traces to keep; 0 never prunes",
    )
    source_data_ttl_days: int | None = Field(
        default=None,
        ge=0,
        le=_SQLITE_MAX_INT,
        strict=True,
        description="Days of source data to keep; 0 never prunes",
    )


# Strict because the coordinator reads the raw dict, where a coerced "2" stays a string.
BatchPreparationConcurrency = Annotated[int, Field(ge=1, le=50, strict=True)]


def _agents_format_key(data: Any) -> str | None:
    """The top-level key that holds agent entries, when *data* is in the `agents:` format."""
    if not isinstance(data, dict) or "actions" in data:
        return None
    for key, value in data.items():
        if key == "agents":
            return str(key)
        if isinstance(value, dict) and isinstance(value.get("agents"), list):
            return str(key)
        if isinstance(value, list) and any(
            isinstance(entry, dict) and "agent_type" in entry for entry in value
        ):
            return str(key)
    return None


def refuse_agents_format(data: Any, workflow_file: str) -> None:
    """Refuse a workflow file in the `agents:` format: agac reads only the actions format."""
    key = _agents_format_key(data)
    if key is None:
        return
    raise ConfigurationError(
        f"Workflow file '{workflow_file}' uses the 'agents:' format (key '{key}'). "
        "agac reads only the actions format. Write the workflow as a 'name:' "
        "and an 'actions:' list.",
        context={"file_path": workflow_file, "key": key, "operation": "parse_workflow"},
    )


OUTPUT_IDENTITY_COLUMN = "source_guid"


class OutputConfig(BaseModel):
    """One entry of a workflow's ``outputs:`` block."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(..., description="The action whose records are written")
    connection: str = Field(..., description="Name of a project connection")
    table: str = Field(..., description="Table to write, created when absent")
    mode: WriteMode = Field(default=WriteMode.MERGE, description="append, replace or merge")
    key: list[str] = Field(
        default_factory=lambda: [OUTPUT_IDENTITY_COLUMN],
        min_length=1,
        description="Columns identifying a row (for mode=merge and mode=append)",
    )
    carry: list[str] = Field(
        default_factory=list, description="Source fields written beside the action's own"
    )

    @field_validator("carry")
    @classmethod
    def _carried_columns_are_distinct(cls, carry: list[str]) -> list[str]:
        repeated = sorted({name for name in carry if carry.count(name) > 1})
        if repeated:
            raise ValueError(f"'carry' names {', '.join(repeated)} more than once")
        if OUTPUT_IDENTITY_COLUMN in carry:
            raise ValueError(
                f"'{OUTPUT_IDENTITY_COLUMN}' is the record's identity and is always "
                "written; alias the source column in the query to carry it"
            )
        return carry


class WorkflowConfig(BaseModel):
    """Pydantic schema for user-facing workflow YAML files.

    Validates the complete workflow structure including all actions,
    defaults, and cross-cutting invariants (duplicate names, dangling
    dependencies, circular dependencies).
    """

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_undeclared_keys(cls, data: Any) -> Any:
        data = refuse_undeclared_keys(data, cls, "workflow")
        if isinstance(data, dict) and "storage" in data and data["storage"] is None:
            # `storage:` left empty is None, not {}, and the consumer reads the raw
            # dict — `get("storage", {})` returns that None and then `.get` on it.
            raise ValueError(
                "workflow key 'storage' is present with no value — remove the block, "
                "or give it a setting"
            )
        return data

    name: str = Field(..., description="Workflow name")
    description: str = Field(..., description="Workflow description")
    version: str | None = Field(default=None, description="Workflow version")
    defaults: DefaultsConfig | None = Field(default=None, description="Default settings")
    actions: list[ActionConfig] = Field(..., description="Workflow actions")
    tool_path: str | list[str] | None = Field(
        default=None,
        description="Where this workflow's UDFs live, ahead of the default and project config",
    )
    storage: StorageConfig | None = Field(
        default=None, description="Storage maintenance settings for this workflow"
    )
    batch_preparation_concurrency: BatchPreparationConcurrency | None = Field(
        default=None,
        description=(
            "The most batch actions of one step that prepare at the same time; online "
            "actions beside them are not counted. Unset: only --concurrency-limit applies"
        ),
    )
    outputs: list[OutputConfig] | None = Field(
        default=None, description="Database tables this workflow's results are written to"
    )

    @model_validator(mode="after")
    def validate_workflow_invariants(self):
        """Check for duplicate action names and dangling dependency references."""
        names = [action.name for action in self.actions]
        seen = set()
        duplicates = set()
        for name in names:
            if name in seen:
                duplicates.add(name)
            seen.add(name)
        if duplicates:
            raise ValueError(f"Duplicate action names: {sorted(duplicates)}")
        unstorable = [
            name for name in names if not _ACTION_NAME.fullmatch(name) or ".." in name.split("/")
        ]
        if unstorable:
            raise ValueError(
                f"Action names the store cannot hold: {unstorable}. Use letters from a to z, "
                "digits, '_', '-', '.', '/' and spaces between words"
            )

        # Version base names (e.g. "score_quality") are valid dependency targets
        # even though only their expanded variants exist as concrete actions.
        base_names: set[str] = set()
        all_deps: set[str] = set()
        for action in self.actions:
            all_deps.update(action.dependencies)
            if action.version_context and "base_name" in action.version_context:
                base_names.add(action.version_context["base_name"])
        dangling = all_deps - seen - base_names
        if dangling:
            hints = []
            for name in sorted(dangling):
                finals = sorted(final for final in seen if final.endswith(f"__{name}"))
                if finals:
                    hints.append(
                        f"'{name}' is a short name inside an include with 'as:'; outside the "
                        f"include, write the final name: {', '.join(repr(f) for f in finals)}"
                    )
            hint = f". {'. '.join(hints)}." if hints else ""
            raise ValueError(
                "Dangling dependency references (not defined as actions): "
                f"{sorted(dangling)}{hint}"
            )

        terminal = {action.name for action in self.actions if action.terminal}
        terminal |= {
            action.version_context["base_name"]
            for action in self.actions
            if action.terminal and action.version_context and "base_name" in action.version_context
        }
        for output in self.outputs or []:
            if output.action in terminal:
                raise ValueError(
                    f"outputs: action '{output.action}' is terminal, so it stores no output to "
                    "write. Export the records of the action it reads instead."
                )

        # Iterative DFS cycle detection (avoids RecursionError on deep chains)
        dep_graph = self.get_dependency_graph()
        white, gray, black = 0, 1, 2
        color = {name: white for name in dep_graph}

        for start_node in dep_graph:
            if color[start_node] != white:
                continue
            # stack entries: (node, iterator over its deps)
            stack = [(start_node, iter(dep_graph.get(start_node, [])))]
            color[start_node] = gray
            while stack:
                node, dep_iter = stack[-1]
                dep = next(dep_iter, None)
                if dep is None:
                    color[node] = black
                    stack.pop()
                elif dep not in color:
                    # Versioned base name (e.g. "score_quality") — already
                    # validated by the dangling-dep check above; skip in DFS.
                    continue
                elif color[dep] == gray:
                    # Reconstruct cycle path from stack
                    cycle = [n for n, _ in stack]
                    idx = cycle.index(dep)
                    cycle = cycle[idx:]
                    cycle.append(dep)
                    raise ValueError(
                        f"Circular dependency detected: {' -> '.join(cycle)}"
                        f"{self._branch_origins(cycle[:-1])}"
                    )
                elif color[dep] == white:
                    color[dep] = gray
                    stack.append((dep, iter(dep_graph.get(dep, []))))

        return self

    def _branch_origins(self, names: list[str]) -> str:
        """A sentence per branch naming which of *names* it defines; empty for none."""
        origins: dict[str, dict[str, Any]] = {}
        for name in dict.fromkeys(names):
            action = self.get_action(name)
            if action and action.include_context:
                origins[name] = action.include_context
        sentences = branch_origins(origins)
        return f". {sentences}" if sentences else ""

    def get_action(self, name: str) -> ActionConfig | None:
        """Get an action by name."""
        return next((action for action in self.actions if action.name == name), None)

    def get_dependency_graph(self) -> dict[str, list[str]]:
        """Extract dependency graph from action definitions."""
        dependencies = {}
        for action in self.actions:
            dependencies[action.name] = action.dependencies
        return dependencies


__all__ = [
    "ActionKind",
    "ChunkConfig",
    "refuse_context_scope_siblings",
    "refuse_undeclared_keys",
    "Granularity",
    "HitlConfig",
    "VersionConfig",
    "RetryConfig",
    "ReasoningLevel",
    "FailureLimitConfig",
    "ActionConfig",
    "StorageConfig",
    "DefaultsConfig",
    "WorkflowConfig",
    "branch_origins",
    "refuse_agents_format",
    "dump_defaults",
]
