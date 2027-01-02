"""Preflight validation — standalone so runtime and inspect can both
call it without spinning up storage or execution services."""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from agent_actions.config.includes import instance_names
from agent_actions.config.path_config import load_project_config, unread_project_keys
from agent_actions.config.schema import branch_origins
from agent_actions.errors import (
    AgentActionsError,
    ConfigValidationError,
    FunctionNotFoundError,
    PromptValidationError,
    enrich_exception_context,
)
from agent_actions.errors.preflight import PreFlightValidationError
from agent_actions.expectations.service import create_expectation_service_from_config
from agent_actions.input.context.normalizer import observe_entry_reference
from agent_actions.llm.providers.tools.builtin import ROUTE, builtin_tool, runs_udf
from agent_actions.models.action_schema import FieldSource
from agent_actions.output.response.dispatch_injection import schema_dispatch_function
from agent_actions.output.response.expander_validation import is_file_granularity
from agent_actions.prompt.aliases import header_names
from agent_actions.prompt.formatter import PromptFormatter
from agent_actions.traces.metric_names import metric_name
from agent_actions.traces.user_metrics import defined_under, tool_folders
from agent_actions.utils.constants import NON_PROMPT_ACTION_KINDS, VERDICT_KEY
from agent_actions.utils.module_loader import _resolve_module_file, load_module_from_directory
from agent_actions.utils.tools_resolver import parse_udf_call, resolve_tools_path
from agent_actions.utils.udf_management.checks import CHECK_TOOLS, args_problem, unobserved_field
from agent_actions.utils.udf_management.registry import UDF_REGISTRY, get_udf_metadata
from agent_actions.validation.bus_namespace_validator import (
    bus_namespace_warnings,
    promoted_version_names,
)
from agent_actions.validation.dag_schema_fit_validator import (
    DAG_FIT_REMEDY,
    find_dag_schema_compatibility_gaps,
)
from agent_actions.validation.dep_observe_validator import (
    find_missing_observe_deps,
    reads_not_upstream,
)
from agent_actions.validation.expectations_validator import (
    EXPECTATIONS_REMEDY,
    find_expectation_defects,
)
from agent_actions.validation.preflight.guard_validation import validate_guard_conditions
from agent_actions.validation.preflight.resolution_service import (
    WorkflowResolutionService,
)
from agent_actions.validation.prompt_required_field_validator import (
    find_unguarded_required_refs,
)
from agent_actions.validation.static_analyzer.errors import StaticTypeIssue, StaticTypeWarning
from agent_actions.validation.static_analyzer.workflow_static_analyzer import (
    apply_guard_nullable_schema_fixes,
)
from agent_actions.validation.udf_passthrough_validator import find_passthrough_schema_risks
from agent_actions.validation.udf_required_field_validator import (
    find_conditional_required_field_risks,
    unconditional_output_keys,
)
from agent_actions.workflow.schema_service import WorkflowSchemaService

logger = logging.getLogger(__name__)


def _dispatch_lookup_problem(call: str, tools_path: str | None) -> str | None:
    """Why the run could not call this schema dispatch function, or None when it can.

    Looks it up as the run does: the call's first argument, a file named for its module
    under the tools path, else a standard import, then the function by name.
    """
    module_name, function_name, _ = parse_udf_call(call)
    if not tools_path:
        return "but no tools path is set, so dispatch_task cannot import it."
    module_file = _resolve_module_file(module_name, tools_path)
    if module_file is None and "." not in module_name:
        copies = [p for p in Path(tools_path).rglob(f"{module_name}.py") if p.is_file()]
        if len(copies) > 1:
            return f"but {module_name}.py is in more than one place under {tools_path}."
    module = load_module_from_directory(module_name, tools_path)
    if module is None:
        if module_file is not None:
            return f"but {module_file} could not be imported; see the warning above."
        return (
            f"and no tool file defines it: dispatch_task looks for {module_name}.py with a "
            f"function {function_name} under {tools_path}."
        )
    if not callable(getattr(module, function_name, None)):
        return f"but {module_file or module_name} defines no function {function_name}."
    return None


def static_warning_lines(warnings: list[StaticTypeWarning]) -> list[str]:
    """One line per distinct finding: a prompt and an observe entry often report the same one."""
    lines = (
        f"{w.location.agent_name}: {w.message}" + (f" {w.hint}" if w.hint else "")
        for w in warnings
    )
    return list(dict.fromkeys(lines))


def _issue_actions(issues: Iterable[StaticTypeIssue]) -> list[str]:
    """The action each issue is about and the action it refers to."""
    return [
        name for issue in issues for name in (issue.location.agent_name, issue.referenced_agent)
    ]


def _per_action(
    check: Callable[[dict[str, dict]], list[str]], inputs: dict[str, dict]
) -> tuple[list[str], list[str]]:
    """The findings of *check* run on each action alone, and the actions that have one."""
    findings: list[str] = []
    actions: list[str] = []
    for name, info in inputs.items():
        found = check({name: info})
        findings.extend(found)
        if found:
            actions.append(name)
    return findings, actions


def _observes(config: dict[str, Any], path: str) -> bool:
    """Whether the run gives *config* the field *path* (``<action>.<field>[.<field>...]``).

    An observe gives a tool the top field it names, or every field with ``*``; a bare
    action name or a deeper path gives it nothing it can read at *path*. An optional
    entry (``a.b?`` or a mapping) counts by the reference it names.
    """
    scope = config.get("context_scope")
    observed = scope.get("observe") if isinstance(scope, dict) else None
    if not isinstance(observed, list):
        return False
    root, _, rest = path.partition(".")
    top = rest.split(".", 1)[0]
    references = (observe_entry_reference(entry) for entry in observed)
    return any(ref in (f"{root}.{top}", f"{root}.*") for ref in references)


def _check_tool_problem(
    action: str, impl: str, args: dict[str, Any], config: dict[str, Any]
) -> str | None:
    """What is wrong with an action running a check tool agac ships, or ``None``."""
    tool = impl.lower()
    if tool not in CHECK_TOOLS:
        return None
    if str(config.get("granularity") or "").lower() != "file":
        return (
            f"Action '{action}': tool '{impl}' measures all the records of a file, so the "
            "action needs 'granularity: file'."
        )
    problem = args_problem(tool, args)
    if problem:
        return f"Action '{action}': {problem} (tool '{impl}')."
    scope = config.get("context_scope")
    observe = scope.get("observe") if isinstance(scope, dict) and "observe" in scope else None
    field = args.get("field")
    if isinstance(field, str) and unobserved_field(field, observe):
        return (
            f"Action '{action}': args names the field '{field}', which the action does not "
            f"observe, so tool '{impl}' would not be handed it. It observes: "
            f"{', '.join(map(str, observe or [])) or 'nothing'}."
        )
    return None


def _tool_args_problem(action: str, impl: str, args: dict[str, Any]) -> str | None:
    """What is wrong between *args* and the signature of tool *impl*, or ``None``.

    The tool's first parameter takes the record (or the file's records); every other
    parameter is a keyword argument that ``args`` can give.
    """
    try:
        parameters = list(
            inspect.signature(get_udf_metadata(impl)["function"]).parameters.values()
        )
    except (FunctionNotFoundError, TypeError, ValueError):
        return None
    if not parameters or parameters[0].kind is inspect.Parameter.VAR_POSITIONAL:
        return None
    named = [
        p
        for p in parameters[1:]
        if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    ]
    required = [p for p in named if p.default is inspect.Parameter.empty]
    positional = [p.name for p in required if p.kind is inspect.Parameter.POSITIONAL_ONLY]
    if positional:
        return (
            f"Action '{action}': tool '{impl}' has the positional-only parameter"
            f"{'s' if len(positional) > 1 else ''} {', '.join(repr(n) for n in positional)}, "
            "which args cannot give: agac passes args by name. Make it a keyword parameter, "
            "or give it a default."
        )
    takes_any = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)
    takes = [p.name for p in named if p.kind is not inspect.Parameter.POSITIONAL_ONLY]
    unknown = sorted(name for name in args if name not in takes and not takes_any)
    if parameters[0].name in args and parameters[0].kind is not inspect.Parameter.POSITIONAL_ONLY:
        unknown = sorted({*unknown, parameters[0].name})
    if unknown:
        listed = ", ".join(takes) if takes else "no keyword arguments"
        return (
            f"Action '{action}': args names {', '.join(repr(n) for n in unknown)}, which tool "
            f"'{impl}' does not take. It takes: {listed}."
        )
    missing = [p.name for p in required if p.name not in args]
    if missing:
        return (
            f"Action '{action}': tool '{impl}' needs {', '.join(repr(n) for n in missing)}, "
            "which its args do not give. Add them under 'args:', or give the parameters a "
            "default."
        )
    return None


class PreflightService:
    """Validate a workflow config without executing it.

    Mutates ``action_configs`` for guard-nullable schema fixes. Raises
    ``PreFlightValidationError`` on the first failed check. After
    success ``self.schema_service`` is reusable downstream."""

    def __init__(
        self,
        agent_name: str,
        action_configs: dict[str, dict[str, Any]],
        project_root: Path | None,
        workflow_config_path: str,
        verify_keys: bool = True,
        *,
        sends_requests: bool = True,
    ):
        self.agent_name = agent_name
        self.action_configs = action_configs
        self.project_root = project_root
        self.workflow_config_path = workflow_config_path
        self.verify_keys = verify_keys
        self.sends_requests = sends_requests
        self.schema_service: WorkflowSchemaService | None = None

    def validate(self) -> None:
        """Run every check; a refusal carries the workflow name as ``agent``."""
        try:
            self._run_checks()
        except AgentActionsError as e:
            enrich_exception_context(e, agent=self.agent_name)
            if "origin" not in e.context:
                self._attach_origin(e, [e.context.get("action_name")])
            raise

    def _origin_of(self, actions: Iterable[Any]) -> str:
        """Where each included action among *actions* comes from; empty when none is included.

        An action is found by its name, or by the version base name its config holds.
        """
        wanted = {name for name in actions if isinstance(name, str)}
        origins: dict[str, dict[str, Any]] = {}
        for name, config in self.action_configs.items():
            origin = config.get("_include")
            if not isinstance(origin, dict):
                continue
            for key in (config.get("version_base_name"), name):
                if isinstance(key, str) and key in wanted:
                    origins.setdefault(key, origin)
        return branch_origins(origins)

    def _attach_origin(self, error: AgentActionsError, actions: Iterable[Any]) -> None:
        origin = self._origin_of(actions)
        if origin:
            enrich_exception_context(error, origin=origin)

    def _refusal(
        self, message: str, hint: str, actions: Iterable[Any]
    ) -> PreFlightValidationError:
        error = PreFlightValidationError(message, hint=hint)
        self._attach_origin(error, actions)
        return error

    def _run_checks(self) -> None:
        # 0. Every tool and UDF guard named was loaded. A missing one would fail only when
        # its action runs, after every action before it has run.
        self._check_udfs_are_loaded()
        self._check_tool_args()
        self._check_terminal_readers()
        self._check_compare_names()
        self._check_builtin_tools()
        self._check_schema_dispatches()

        # 1. Schema validation
        self.schema_service = WorkflowSchemaService.from_action_configs(
            self.agent_name,
            self.action_configs,
            project_root=self.project_root,
            with_udf_registry=True,
        )
        schema_result = self.schema_service.validate()
        if schema_result.errors:
            raise self._refusal(
                schema_result.format_report(),
                hint="Fix the static type errors above before running the workflow.",
                actions=_issue_actions([*schema_result.errors, *schema_result.warnings]),
            )
        # With an error they were in the report above; without one, nothing printed them.
        self._warn_findings(
            "static analysis",
            static_warning_lines(schema_result.warnings),
            actions=_issue_actions(schema_result.warnings),
        )

        # 2. Guard-nullable schema fixes (mutates action_configs)
        guard_fixes = apply_guard_nullable_schema_fixes(self.action_configs)
        if guard_fixes:
            logger.info(
                "Auto-fixed %d guard-nullable schema field(s): %s",
                len(guard_fixes),
                ", ".join(guard_fixes),
            )

        # 3. Guard syntax validation
        guard_errors = validate_guard_conditions(self.action_configs)
        if guard_errors:
            raise PreFlightValidationError(
                "\n".join(guard_errors),
                hint="Fix the guard condition errors above before running the workflow.",
            )

        # 4. Dependency/observe consistency — fatal at runtime, so fatal here
        observe_errors = find_missing_observe_deps(self.action_configs)
        if observe_errors:
            raise PreFlightValidationError(
                "\n".join(observe_errors),
                hint="Add an observe or passthrough field for each dependency, "
                "or drop the unused dependency.",
            )
        # A name not upstream of its reader is not sure to be on the records it reads.
        unreachable = reads_not_upstream(self.action_configs)
        if unreachable:
            raise self._refusal(
                "\n".join(text for text, _ in unreachable),
                hint="An action reads only the actions upstream of it through its dependencies: "
                "add each one it names to its dependencies, or depend on an action downstream "
                "of it.",
                actions=[name for _, names in unreachable for name in names],
            )

        # 5. Resolution checks (API keys, seed files, vendor batch)
        resolution_result = WorkflowResolutionService(
            action_configs=self.action_configs,
            workflow_config_path=self.workflow_config_path,
            project_root=self.project_root,
            verify_keys=self.verify_keys,
            sends_requests=self.sends_requests,
        ).resolve_all()
        try:
            resolution_result.raise_if_invalid()
        except PreFlightValidationError as e:
            self._attach_origin(
                e, _issue_actions([*resolution_result.errors, *resolution_result.warnings])
            )
            raise

        self._warn_findings(
            "resolution",
            [
                f"{warning.message}\n     Hint: {warning.hint}"
                if warning.hint
                else warning.message
                for warning in resolution_result.warnings
            ],
            actions=_issue_actions(resolution_result.warnings),
        )

        # 6. Cross-check prompt refs against each producer's required set
        self._warn_unguarded_prompt_refs()

        # 7. Cross-check kind:tool passthrough UDFs against strict output schemas
        self._warn_tool_passthrough_risks()

        # 8. Cross-check kind:tool UDFs against their required output-schema fields
        self._check_tool_conditional_required_field_risks()

        # 9. dag-fit: does each tool's UDF return every required root output field,
        # or declare it with `defaults:`? Upstream supplies nothing to a tool's
        # output. (warn-only.)
        self._warn_dag_schema_compatibility_gaps()

        # 10. Expect blocks: registered types, accepted parameters, and fields
        # the action actually produces.
        self._check_expectation_defects()

        # 11. A tool or guard UDF reading a bus key no action is named, such as its impl
        # name, reads an empty dict without a word. (warn-only, as validate-udfs.)
        self._warn_unknown_bus_namespace_reads()

        # 12. A project key that nothing reads leaves its setting at the default. (warn-only.)
        self._warn_unread_project_keys()

    def _warn_unknown_bus_namespace_reads(self) -> None:
        configs = list(self.action_configs.values())
        action_names = set(self.action_configs) | {
            c["version_base_name"] for c in configs if c.get("version_base_name")
        }
        # A tool of an `as:` include reads its instance's actions by their short names
        # only; a tool function that serves several actions must suit each of them.
        tool_namespaces: dict[str, set[str]] = {}
        for c in configs:
            impl = c.get("model_name")
            if c.get("kind") != "tool" or not isinstance(impl, str):
                continue
            names = instance_names(c)
            allowed = (action_names - set(names.values())) | set(names)
            tool_namespaces[impl] = tool_namespaces.get(impl, allowed) & allowed
        impl_refs = {
            c["model_name"]
            for c in configs
            if runs_udf(c) and isinstance(c.get("model_name"), str)
        }
        guard_refs = {
            c["conditional_clause"]
            for c in configs
            if isinstance(c.get("conditional_clause"), str)
        }
        self._warn_findings(
            "bus namespaces",
            bus_namespace_warnings(
                UDF_REGISTRY,
                impl_refs,
                guard_refs,
                action_names,
                promoted_version_names(self.action_configs),
                tool_namespaces,
            ),
        )

    def _warn_unread_project_keys(self) -> None:
        if self.project_root is None:
            return
        config = load_project_config(self.project_root)
        unread = unread_project_keys(config)
        self._warn_findings(
            "project keys",
            [
                f"the key '{key}' of agent_actions.yml configures nothing; {cure}"
                for key, cure in unread.items()
            ],
        )

    def _warn_unguarded_prompt_refs(self) -> None:
        self._warn_findings(
            "prompt-contract",
            find_unguarded_required_refs(
                self._collect_prompts(),
                self._collect_producing_schemas(),
                self._collect_optional_observes(),
                names={name: header_names(config) for name, config in self.action_configs.items()},
            ),
        )

    def _collect_prompts(self) -> dict[str, str]:
        """Resolved prompt text per prompt-bearing action, keyed by action name."""
        prompts: dict[str, str] = {}
        for name, config in self.action_configs.items():
            if config.get("kind") in NON_PROMPT_ACTION_KINDS:
                continue
            try:
                prompts[name] = PromptFormatter.get_raw_prompt(config)
            except (ConfigValidationError, PromptValidationError) as exc:
                logger.debug("Skipping prompt cross-check for %s: %s", name, exc)
        return prompts

    def _collect_optional_observes(self) -> dict[str, set[str]]:
        """The references each action observes as optional, a version also by its base name."""
        optional: dict[str, set[str]] = {}
        for name, config in self.action_configs.items():
            scope = config.get("context_scope")
            for ref in (scope.get("optional") or {}) if isinstance(scope, dict) else {}:
                namespace, _, field = ref.partition(".")
                base = self.action_configs.get(namespace, {}).get("version_base_name")
                optional.setdefault(name, set()).update(
                    {ref, f"{base}.{field}"} if base else {ref}
                )
        return optional

    def _collect_producing_schemas(self) -> dict[str, dict[str, Any]]:
        """Available (non-dropped) schema-source fields per producing action.

        Fan-out versions are additionally indexed under their shared base name,
        which is how downstream prompts reference them.
        """
        if self.schema_service is None:
            return {}
        schemas: dict[str, dict[str, Any]] = {}
        for name, action_schema in self.schema_service.get_all_schemas().items():
            fields = [
                {"id": f.name, "required": f.is_required}
                for f in action_schema.output_fields
                if f.source is FieldSource.SCHEMA and not f.is_dropped
            ]
            schemas[name] = {"fields": fields}
            base = self.action_configs.get(name, {}).get("version_base_name")
            if base and base not in schemas:
                schemas[base] = {"fields": fields}
        return schemas

    def _collect_tool_passthrough_inputs(self) -> dict[str, dict[str, Any]]:
        """UDF source + output-schema strictness per kind:tool action.

        Actions whose impl is unregistered or has no readable source are skipped:
        this is an advisory warning and must never break inspect."""
        inputs: dict[str, dict[str, Any]] = {}
        for name, config in self.action_configs.items():
            if not runs_udf(config):
                continue
            # Post-expansion, the UDF name lives in model_name (the expander maps
            # impl -> model_name); impl is the raw pre-expansion key.
            impl = config.get("model_name") or config.get("impl")
            if not impl:
                continue
            schema = config.get("json_output_schema")
            if not schema:
                # No compiled output schema → runtime does no output validation and
                # cannot reject, so there is nothing to warn about.
                continue
            try:
                source = inspect.getsource(get_udf_metadata(impl)["function"])
            except (FunctionNotFoundError, OSError, TypeError) as exc:
                logger.debug("Skipping passthrough check for '%s': %s", name, exc)
                continue
            inputs[name] = {
                "source": source,
                "additional_properties": bool(schema.get("additionalProperties", False)),
            }
        return inputs

    def _warn_tool_passthrough_risks(self) -> None:
        """Warn when a kind:tool UDF passes upstream dicts through a strict schema."""
        findings, actions = _per_action(
            find_passthrough_schema_risks, self._collect_tool_passthrough_inputs()
        )
        self._warn_findings("tool-passthrough", findings, actions=actions)

    def _collect_tool_required_field_inputs(self) -> dict[str, dict[str, Any]]:
        """UDF source + compiled required list per kind:tool action.

        Skipped when the UDF is unregistered, its source cannot be read, or
        the action has no compiled ``json_output_schema`` — the runtime does
        no output validation without one and cannot reject a missing field.
        """
        inputs: dict[str, dict[str, Any]] = {}
        for name, config in self.action_configs.items():
            if not runs_udf(config):
                continue
            impl = config.get("model_name") or config.get("impl")
            if not impl:
                continue
            schema = config.get("json_output_schema")
            if not isinstance(schema, dict):
                # Anthropic-tool compiled schemas are lists; not the tool path,
                # but be defensive so the check never crashes preflight.
                continue
            required = schema.get("required") or []
            if not required:
                continue
            source = self._tool_udf_source(name, impl)
            if source is None:
                continue
            inputs[name] = {
                "source": source,
                "required": list(required),
                "additional_properties": bool(schema.get("additionalProperties", False)),
                **self._tool_udf_location(impl),
            }
        return inputs

    def _check_udfs_are_loaded(self) -> None:
        for action, config in self.action_configs.items():
            names = [config.get("conditional_clause")]
            if runs_udf(config):
                names.append(config.get("model_name"))
            for name in filter(None, names):
                try:
                    get_udf_metadata(str(name))
                except FunctionNotFoundError as exc:
                    exc.context["action_name"] = action
                    raise

    def _check_tool_args(self) -> None:
        """Refuse an ``args`` name a tool function does not take, a parameter it needs that
        its ``args`` leave out, or a check tool's value it cannot use: the call would raise
        only when the action runs."""
        problems: list[str] = []
        actions: list[str] = []
        for action, config in self.action_configs.items():
            if not runs_udf(config):
                continue
            impl = config.get("model_name") or config.get("impl")
            if not impl:
                continue
            args = config.get("args") or {}
            problem = _tool_args_problem(action, str(impl), args) or _check_tool_problem(
                action, str(impl), args, config
            )
            if problem:
                problems.append(problem)
                actions.append(action)
        if problems:
            raise self._refusal(
                "\n".join(problems),
                hint="Make each action's args match the parameters of its tool function.",
                actions=actions,
            )

    def _check_terminal_readers(self) -> None:
        """Refuse an action that depends on a terminal action: a sink passes on no output of
        its own, so a reader would find nothing it could observe."""
        terminal: dict[str, str] = {}
        for name, config in self.action_configs.items():
            if config.get("terminal"):
                terminal[name] = name
                base = config.get("version_base_name")
                if base:
                    terminal[str(base)] = str(base)
        problems: list[str] = []
        readers: list[str] = []
        for name, config in self.action_configs.items():
            consumed = config.get("version_consumption_config") or {}
            sources = [*(config.get("dependencies") or []), consumed.get("source")]
            for dependency in dict.fromkeys(str(d) for d in sources if d):
                if dependency in terminal and dependency != name:
                    problems.append(
                        f"Action '{name}' depends on '{dependency}', which is terminal "
                        "(terminal: true): a terminal action passes on no output of its own. "
                        f"Depend on what '{dependency}' reads instead, or remove 'terminal'."
                    )
                    readers.append(name)
        if problems:
            raise self._refusal(
                "\n".join(problems),
                hint="Nothing may run after a terminal action.",
                actions=readers,
            )

    def _check_compare_names(self) -> None:
        """Refuse a compare: name that is a metric of no action carrying it.

        A name from ``defaults:`` reaches every action, so it need fit only one of them;
        a typo fits none. A field is known only from a schema that lists fields.
        """
        carriers: dict[tuple[str, str], list[str]] = {}
        known_by: dict[str, dict[str, set[str]]] = {}
        problems: list[str] = []
        offenders: list[str] = []
        for name, config in self.action_configs.items():
            block = config.get("compare")
            if not isinstance(block, dict):
                continue
            known_by[name] = self._compare_metric_names(name, config)
            entries = [e for e in block.get("metrics") or [] if isinstance(e, dict)]
            labels = self._label_fields(config)
            for entry in entries:
                carriers.setdefault(("metrics", str(entry.get("name", ""))), []).append(name)
                full = metric_name(str(entry.get("name", "")))
                is_label = entry.get("kind") == "label" or (
                    entry.get("kind") is None and full in labels
                )
                if is_label and entry.get("direction") not in (None, "none"):
                    problems.append(
                        f"Action '{name}': compare.metrics gives the label '{entry['name']}' a "
                        "direction, and a label's shares have no better or worse way to move"
                    )
                    offenders.append(name)
                if entry.get("kind") and not metric_name(str(entry["name"])).startswith("field."):
                    problems.append(
                        f"Action '{name}': compare.metrics gives '{entry['name']}' a kind, and "
                        "only a field takes one"
                    )
                    offenders.append(name)
            for item in block.get("exclude") or []:
                carriers.setdefault(("exclude", str(item)), []).append(name)
        for (where, written), actions in carriers.items():
            full = metric_name(written)
            prefix = full.split(".", 1)[0] + "."
            if any(prefix in known_by[a]["open"] or full in known_by[a]["names"] for a in actions):
                continue
            listed = ", ".join(sorted(known_by[actions[0]]["names"]))
            problems.append(
                f"compare.{where} names '{written}', which is no metric of "
                f"{', '.join(repr(a) for a in actions)}. The metrics of '{actions[0]}': {listed}"
            )
            offenders += actions
        if problems:
            raise self._refusal(
                "\n".join(problems),
                hint="Name a field of the action's schema, answer.empty, answer.parse_error, "
                "answer.length, rule.all, rule.<id>, or metric.<name> for a @compare_metric "
                "in the workflow's tools.",
                actions=offenders,
            )

    def _own_metrics(self, config: dict[str, Any]) -> dict[str, Any]:
        """The @compare_metric metrics of the action's own tools."""
        return defined_under(tool_folders(config.get("tool_path"), self.project_root))

    def _label_fields(self, config: dict[str, Any]) -> set[str]:
        """The labels of the action: fields with an enum, and label metrics of its tools."""
        schema = config.get("schema")
        fields = schema.get("fields") if isinstance(schema, dict) else None
        labels = {
            f"field.{entry.get('id') or entry.get('name')}"
            for entry in fields or []
            if isinstance(entry, dict) and "enum" in entry
        }
        own = self._own_metrics(config)
        return labels | {name for name, metric in own.items() if metric.kind == "label"}

    def _compare_metric_names(self, name: str, config: dict[str, Any]) -> dict[str, set[str]]:
        """The metrics ``agac traces --stats`` can give the action.

        ``open`` holds the prefixes it cannot list ahead of a run: fields with no schema,
        rules it cannot resolve.
        """
        # Loading the workflow imported the tools, so their @compare_metric are registered;
        # only those of the action's own tools are its metrics.
        own = self._own_metrics(config)
        names = {"answer.empty", "answer.parse_error", "answer.length", *own}
        open_prefixes: set[str] = set()
        schema = config.get("schema")
        fields = schema.get("fields") if isinstance(schema, dict) else None
        if isinstance(fields, list) and fields:
            names |= {
                f"field.{entry.get('id') or entry.get('name')}"
                for entry in fields
                if isinstance(entry, dict)
            }
        else:
            open_prefixes.add("field.")
        if config.get("expect"):
            try:
                service = create_expectation_service_from_config(
                    config.get("expect"),
                    action_name=name,
                    agent_config=config,
                    project_root=self.project_root,
                )
            except Exception:
                logger.debug("Rules of %s not resolved for compare:", name, exc_info=True)
                service = None
            if service is None:
                open_prefixes.add("rule.")
            else:
                names.add("rule.all")
                names |= {f"rule.{rule.resolved_id}" for rule in service.suite.expectations}
        return {"names": names, "open": open_prefixes}

    def _check_builtin_tools(self) -> None:
        """Refuse a built-in tool the run cannot run: one per file, or a router that does not
        observe the field it routes on."""
        problems: list[str] = []
        for action, config in self.action_configs.items():
            spec = builtin_tool(config)
            if spec is None:
                continue
            if is_file_granularity(config.get("granularity")):
                problems.append(
                    f"Action '{action}' runs the built-in tool '{spec['tool']}', which reads one "
                    "record at a time. Remove 'granularity: file' from the action."
                )
            if spec["tool"] == ROUTE and not _observes(config, spec["field"]):
                problems.append(
                    f"Action '{action}' routes on '{spec['field']}', which it does not observe. "
                    f"Add '{spec['field']}' to its context_scope.observe."
                )
        if problems:
            raise PreFlightValidationError(
                "\n".join(problems), hint="Fix each built-in tool above before running."
            )

    def _check_schema_dispatches(self) -> None:
        """Refuse a ``schema: dispatch_task(...)`` the run could not resolve.

        The function is looked up as the run looks it up, not in the UDF registry. The
        action declares every schema it can choose in ``schema_options``, so pre-flight
        knows each shape. A ``dispatch_task`` inside a schema's fields has no such list,
        so it is refused.
        """
        problems: list[str] = []
        for action, config in self.action_configs.items():
            schema = config.get("schema")
            options = config.get("schema_options")
            function = schema_dispatch_function(schema)
            if function is None:
                if options is not None:
                    problems.append(
                        f"Action '{action}' sets schema_options, but its schema is not a "
                        "dispatch_task(...) call. Remove schema_options, or set "
                        "schema: dispatch_task('<function>')."
                    )
                if isinstance(schema, (dict, list)) and "dispatch_task(" in json.dumps(
                    schema, default=str
                ):
                    problems.append(
                        f"Action '{action}' calls dispatch_task inside its schema fields. A "
                        "schema chosen per record must be chosen whole: set "
                        "schema: dispatch_task('<function>') and list the schemas it can "
                        "return under schema_options."
                    )
                continue
            if not options or not all(isinstance(name, str) for name in options):
                problems.append(
                    f"Action '{action}' takes its schema from dispatch_task('{function}') but "
                    "declares no schema_options. List every schema name the function can "
                    "return under schema_options."
                )
            problem = _dispatch_lookup_problem(function, resolve_tools_path(config))
            if problem:
                problems.append(
                    f"Action '{action}' dispatches its schema to '{function}', {problem}"
                )
        if problems:
            raise PreFlightValidationError(
                "\n".join(problems),
                hint="Fix each schema dispatch above before running the workflow.",
            )

    @staticmethod
    def _tool_udf_source(action: str, impl: str) -> str | None:
        """The registered UDF's source, or None when it is unregistered or unreadable."""
        try:
            return inspect.getsource(get_udf_metadata(impl)["function"])
        except (FunctionNotFoundError, OSError, TypeError) as exc:
            logger.debug("Cannot read the UDF source of '%s': %s", action, exc)
            return None

    @staticmethod
    def _tool_udf_location(impl: str) -> dict[str, Any]:
        """The UDF's file and first source line, for a finding to cite; empty when unknown."""
        try:
            function = get_udf_metadata(impl)["function"]
            return {
                "file": inspect.getsourcefile(function),
                "first_line": inspect.getsourcelines(function)[1],
            }
        except (FunctionNotFoundError, OSError, TypeError) as exc:
            logger.debug("Cannot locate the UDF source of '%s': %s", impl, exc)
            return {}

    def _check_tool_conditional_required_field_risks(self) -> None:
        """Refuse preflight when a kind:tool UDF only conditionally emits a required schema
        field."""
        findings, actions = _per_action(
            find_conditional_required_field_risks, self._collect_tool_required_field_inputs()
        )
        if findings:
            raise self._refusal(
                "\n".join(findings),
                hint="Make the field optional in the schema, or set it on every path in the tool.",
                actions=actions,
            )

    def _warn_dag_schema_compatibility_gaps(self) -> None:
        """Warn when a tool's required output field is one its UDF does not return and `defaults:`
        does not declare."""
        gaps = find_dag_schema_compatibility_gaps(
            self.action_configs, synthesized=self._collect_synthesized_output_fields()
        )
        if not gaps:
            return
        total = sum(len(fields) for fields in gaps.values())
        findings = []
        for action, fields in gaps.items():
            config = self.action_configs.get(action, {})
            impl = config.get("model_name") or config.get("impl") or action
            findings.append(f"{action}: {', '.join(fields)} — not returned by tool '{impl}'")
        self._warn_findings(
            "dag-fit",
            findings,
            header=(
                f"dag-fit — {total} required output field(s) a tool's code does not return, "
                f"across {len(gaps)} action(s)"
            ),
            remedy=DAG_FIT_REMEDY,
            actions=list(gaps),
        )

    def _collect_synthesized_output_fields(self) -> dict[str, set[str] | None]:
        """Output keys each kind:tool action's UDF provably emits on every path.

        None for a tool whose output keys cannot be read — an unregistered or
        unreadable UDF, or a shape the reader does not follow — so dag-fit
        makes no claim about it.
        """
        synthesized: dict[str, set[str] | None] = {}
        for name, config in self.action_configs.items():
            if not runs_udf(config):
                continue
            impl = config.get("model_name") or config.get("impl")
            source = self._tool_udf_source(name, impl) if impl else None
            synthesized[name] = unconditional_output_keys(source) if source else None
        return synthesized

    def _collect_action_output_fields(self) -> dict[str, set[str]]:
        """Every non-dropped output field name per action, regardless of source.

        An upstream verdict the action reads (`observe: [write.expect]`) is not a field
        named `expect` of its own output, so it is left out: the action's own verdict
        cannot collide with it.
        """
        if self.schema_service is None:
            return {}
        read_only = (FieldSource.OBSERVE, FieldSource.PASSTHROUGH)
        return {
            name: {
                f.name
                for f in action_schema.output_fields
                if not f.is_dropped and not (f.name == VERDICT_KEY and f.source in read_only)
            }
            for name, action_schema in self.schema_service.get_all_schemas().items()
        }

    def _check_expectation_defects(self) -> None:
        """Refuse when an expect block names an unknown type, parameter, or field."""
        defects = find_expectation_defects(
            self.action_configs,
            self._collect_action_output_fields(),
            project_root=self.project_root,
        )
        if defects:
            raise self._refusal(
                "\n".join(f"{action}: {msg}" for action, msgs in defects.items() for msg in msgs),
                hint=EXPECTATIONS_REMEDY,
                actions=list(defects),
            )

    def _warn_findings(
        self,
        label: str,
        findings: list[str],
        header: str | None = None,
        remedy: str | None = None,
        actions: Iterable[str] = (),
    ) -> None:
        """Log a check's findings as one tree, then ``Fix:``, then ``Origin:`` for *actions*."""
        if not findings:
            return
        items = list(findings)
        if remedy:
            items.append(f"Fix: {remedy}")
        origin = self._origin_of(actions)
        if origin:
            items.append(f"Origin: {origin}")
        body = "\n".join(
            f"  {'└─' if i == len(items) - 1 else '├─'} {item}" for i, item in enumerate(items)
        )
        head = header or f"{label} — {len(findings)} warning(s)"
        logger.warning("Pre-flight: %s\n%s", head, body)
