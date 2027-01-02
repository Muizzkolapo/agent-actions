"""The tuning loop: score the current prompt, rewrite it, keep the best, check it held back.

The sample decides only which rewrite is best. The held-back records decide whether it
is better than the current prompt: a prompt tuned on three records can score perfectly
on them and worse on the rest. A tuned prompt that is the current prompt is never
called better.
"""

from __future__ import annotations

import contextlib
import io
import logging
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_actions.config import sandbox
from agent_actions.config.path_config import load_project_config
from agent_actions.config.project_paths import ProjectPathsFactory
from agent_actions.config.retrieve import written_prompt
from agent_actions.llm.providers.tools.builtin import BUILTIN_KEY, retrieve_steps_of
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.tune.errors import TuneError
from agent_actions.tune.evaluate import (
    HOLDOUT_DIR,
    RUNS_DIR,
    SAMPLE_DIR,
    TUNE_DIR,
    Evaluation,
    Workspace,
    evaluate,
)
from agent_actions.tune.guard import reads_field
from agent_actions.tune.override import JUDGE_TYPE
from agent_actions.tune.proposal import (
    BETTER,
    NOT_BETTER,
    PROPOSAL_FILES,
    UNCHANGED,
    PromptSource,
    find_prompt_source,
)
from agent_actions.tune.sample import Selection, choose_records
from agent_actions.tune.scoring import VERDICT_KEY, answered_rows, record_key, stored_rows
from agent_actions.tune.tuner import (
    TUNER_KIND,
    Rewrite,
    rewrite_by_rules,
    rewrite_with_model,
    rule_hints,
)
from agent_actions.tune.tuner import model_asker as tuner_model_asker
from agent_actions.utils.constants import DEFAULT_ACTION_KIND

logger = logging.getLogger(__name__)

TUNER_MODEL_KEY = "tuner_model"
HOLDOUT_CURRENT = "holdout-current"
HOLDOUT_TUNED = "holdout-tuned"
# Rounds without a better sample score before the loop stops.
_PATIENCE = 2


@dataclass(frozen=True)
class TuneSettings:
    sample: int = 3
    holdout: int = 5
    rounds: int = 3
    target: float = 1.0
    seed: int = 1
    holdout_votes: int = 3
    tuner_model: str | None = None
    gold: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    key_field: str = "id"
    user_code: Path | None = None


@dataclass(frozen=True)
class Prepared:
    workspace: Workspace
    template: str
    action_config: Mapping[str, Any]
    selection: Selection
    hints: Mapping[str, str]
    output_fields: tuple[str, ...]
    judge_rules: int
    tuner_model: str | None
    prompt_source: PromptSource | None
    # The retrieve steps the proposal's prompts write as ``retrieve.<entry>``, so that they
    # read as the block does; none when the block names the steps itself.
    written_steps: Mapping[str, str] = field(default_factory=dict)


def ancestors(action: str, configs: Mapping[str, Mapping[str, Any]]) -> frozenset[str]:
    """*action* and every action it reads from, directly or through others.

    A dependency on a versioned action means each of its versions. The result also holds the
    base name of each version, since a sandbox scenario can name the group.
    """
    versions: dict[str, list[str]] = {}
    for name, config in configs.items():
        if base := config.get("version_base_name"):
            versions.setdefault(str(base), []).append(name)
    seen: set[str] = set()
    todo = [action]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(versions.get(name, []))
        todo.extend(str(dep) for dep in configs.get(name, {}).get("dependencies") or [])
    keep = seen & configs.keys()
    return frozenset(keep | {base for base, names in versions.items() if keep & set(names)})


def retrieve_entries(action: str, configs: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """The context_scope.retrieve entries of *action*, each with its step's name."""
    return {
        str(configs[step][BUILTIN_KEY]["entry"]): step
        for step in retrieve_steps_of(configs, action)
    }


def prompt_block(
    project_root: Path, template: str, steps: Mapping[str, str]
) -> tuple[PromptSource | None, Mapping[str, str]]:
    """The block that holds the loaded *template*, and the steps to write back as aliases.

    The load writes ``retrieve.<entry>`` as the step's name, which a block may also name
    itself, so the loaded text is matched first.
    """
    found = find_prompt_source(project_root, template)
    if found is not None or not steps:
        return found, {}
    return find_prompt_source(project_root, written_prompt(template, steps)), steps


def resolved_rules(
    expect: Mapping[str, Any], config: Mapping[str, Any], action: str
) -> tuple[dict[str, Any], ...]:
    """The rules a run checks *action* against, from its inline list, suite or schema.

    Each carries the id its outcomes are recorded under.
    """
    from agent_actions.expectations.service import create_expectation_service_from_config

    try:
        service = create_expectation_service_from_config(
            dict(expect), action_name=action, agent_config=dict(config)
        )
    except Exception as error:
        raise TuneError(f"'{action}': its expect: rules do not load: {error}") from error
    if service is None:
        return ()
    return tuple(
        {**rule.model_dump(exclude_none=True), "id": rule.resolved_id}
        for rule in service.suite.expectations
    )


def _action_configs(
    workflow: str, paths: Any, project_root: Path, user_code: Path | None
) -> dict[str, dict[str, Any]]:
    """The workflow's loaded action configs; the load leaves the last run's files as they are.

    Even a read-only load writes a new manifest where runs keep it, so it loads in a
    scratch folder.
    """
    from agent_actions.cli.workflow_loader import load_workflow

    printed = io.StringIO()
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch,
        sandbox.isolated_output(Path(scratch)),
        contextlib.redirect_stdout(printed),
    ):
        loaded = load_workflow(
            workflow,
            paths,
            project_root,
            sends_requests=False,
            read_only=True,
            user_code_path=str(user_code) if user_code else None,
        )
        if loaded.storage_backend is not None:
            loaded.storage_backend.close()
        return dict(loaded.action_configs)


def prepare(project_root: Path, workflow: str, action: str, settings: TuneSettings) -> Prepared:
    """Check that *action* can be tuned and choose its records; makes no model call."""
    paths = ProjectPathsFactory.create_project_paths(
        workflow, workflow, auto_create=False, project_root=project_root
    )
    store = sandbox.store_file(paths.io_dir, workflow).resolve()
    if not store.exists():
        raise TuneError(
            f"No store for workflow '{workflow}' at {store}: agac tune uses the records "
            f"of the last run. Run agac run -w {workflow}{sandbox.flag()} first."
        )
    configs = _action_configs(workflow, paths, project_root, settings.user_code)
    llm_actions = [
        name for name, cfg in configs.items() if cfg.get("kind", DEFAULT_ACTION_KIND) == "llm"
    ]
    if action not in configs:
        raise TuneError(
            f"'{action}' is not an action of '{workflow}'. Its LLM actions: "
            + (", ".join(llm_actions) or "none")
        )
    config = configs[action]
    if action not in llm_actions:
        raise TuneError(
            f"'{action}' is a {config.get('kind')} action: only an LLM action has a prompt "
            "to tune."
        )
    template = config.get("prompt")
    if not isinstance(template, str) or not template.strip():
        raise TuneError(f"'{action}' has no prompt to tune.")
    expect = config.get("expect")
    if not isinstance(expect, dict):
        raise TuneError(
            f"'{action}' has no expect: rules, so nothing can score a prompt. Add at least "
            "one rule (an llm_judge rule for a free-text field), then tune."
        )

    backend = SQLiteBackend.create_readonly(store)
    try:
        answered = answered_rows(stored_rows(backend, action), action)
        if not answered:
            raise TuneError(
                f"'{action}' has no answers in the last run. Run agac run -w {workflow}"
                f"{sandbox.flag()} first."
            )
        _refuse_gold_that_checks_nothing(
            settings, _gold_fields(config, answered, action), answered, action
        )
        rules = resolved_rules(expect, config, action)
        rule_count = sum(1 for rule in rules if rule.get("severity", "error") == "error")
        if rule_count == 0:
            raise TuneError(
                f"'{action}' has no error-level expect: rule. Only error rules decide a "
                "record, so tuning toward warn or info rules is refused."
            )
        selection = choose_records(
            backend,
            action,
            settings.sample,
            settings.holdout,
            seed=settings.seed,
            gold=settings.gold,
            key_field=settings.key_field,
            key_is_input=reads_field(template, settings.key_field),
        )
    finally:
        backend.close()

    fields = next(iter(answered.values()))["content"][action]
    output_fields = tuple(name for name in fields if name != VERDICT_KEY)
    judge_rules = sum(1 for rule in rules if rule.get("type") == JUDGE_TYPE)
    tuner_model = settings.tuner_model or load_project_config(project_root).get(TUNER_MODEL_KEY)
    keep = ancestors(action, configs)
    prompt_source, written_steps = prompt_block(
        project_root, template, retrieve_entries(action, configs)
    )
    folder = sandbox.run_dir(paths.io_dir) / TUNE_DIR / action
    workspace = Workspace(
        project_root=project_root,
        workflow=workflow,
        action=action,
        source_store=store,
        source_status=sandbox.status_file(paths.io_dir),
        folder=folder,
        keep=keep,
        rule_count=rule_count,
        gold=settings.gold,
        key_field=settings.key_field,
        user_code=settings.user_code,
        rules=rules,
    )
    return Prepared(
        workspace=workspace,
        template=template.strip("\n"),
        action_config=dict(config),
        selection=selection,
        hints=rule_hints(rules),
        output_fields=output_fields,
        judge_rules=judge_rules,
        tuner_model=str(tuner_model) if tuner_model else None,
        prompt_source=prompt_source,
        written_steps=written_steps,
    )


def _declared_fields(config: Mapping[str, Any]) -> frozenset[str] | None:
    """The output fields of an action from its schema; None for an action with no schema."""
    schema = config.get("schema")
    fields = schema.get("fields") if isinstance(schema, dict) else None
    if isinstance(fields, list):
        named = (f.get("id") or f.get("name") for f in fields if isinstance(f, dict))
        return frozenset(str(name) for name in named if name) or None
    output = config.get("json_output_schema")
    properties = output.get("properties") if isinstance(output, dict) else None
    return frozenset(properties) if isinstance(properties, dict) else None


def _gold_fields(
    config: Mapping[str, Any], answered: Mapping[str, Mapping[str, Any]], action: str
) -> frozenset[str] | None:
    """The fields a gold label can name; None when they are not known.

    The schema of a list tells the fields of one item, and an answer can hold the whole list
    under the name of the schema. Thus the stored answers tell the fields there.
    """
    schema = config.get("schema")
    if isinstance(schema, dict) and schema.get("type") == "array" and not schema.get("fields"):
        stored = {name for row in answered.values() for name in row["content"][action]}
        return frozenset(stored - {VERDICT_KEY})
    return _declared_fields(config)


def _refuse_gold_that_checks_nothing(
    settings: TuneSettings,
    known: frozenset[str] | None,
    answered: Mapping[str, Mapping[str, Any]],
    action: str,
) -> None:
    """A field the action does not have is a miss with every prompt, and a record that the run
    did not answer is scored without its labels."""
    fields = {name for labels in settings.gold.values() for name in labels}
    if known is not None and (unknown := sorted(fields - known)):
        raise TuneError(
            f"--gold gives a value for {', '.join(unknown)}, which '{action}' does not have. "
            f"Its fields: {', '.join(sorted(known))}."
        )
    names = {record_key(row, guid, settings.key_field) for guid, row in answered.items()}
    unread = sorted(settings.gold.keys() - names - answered.keys())
    if not unread:
        return
    first = ", ".join(unread[:5]) + (f" and {len(unread) - 5} more" if len(unread) > 5 else "")
    if len(unread) == len(settings.gold):
        raise TuneError(
            f"--gold names no record that '{action}' answered in the last run ({first}). A record "
            f"is named by its source field '{settings.key_field}' (--record-key), else by its id."
        )
    logger.warning(
        "--gold: '%s' answered no record named %s in the last run; its labels are not used",
        action,
        first,
    )


def most_calls(prepared: Prepared, settings: TuneSettings) -> dict[str, int]:
    """The most model calls the tuning can make, before it makes any."""
    per_record = 1 + prepared.judge_rules
    sample = settings.sample * per_record * (1 + settings.rounds)
    holdout = 2 * settings.holdout * (1 + prepared.judge_rules * settings.holdout_votes)
    tuner = 0 if sandbox.is_active() else settings.rounds * 2
    return {
        "sample": sample,
        "holdout": holdout,
        "tuner": tuner,
        "total": sample + holdout + tuner,
    }


def model_asker(prepared: Prepared) -> Callable[[str], Any]:
    """The tuner model, reached with the action's vendor and credentials."""
    return tuner_model_asker(
        prepared.action_config, prepared.workspace.action, prepared.tuner_model
    )


def _round_entry(n: int, evaluation: Evaluation, rewrite: Rewrite | None) -> dict[str, Any]:
    return {
        "round": n,
        **evaluation.score.summary(),
        "calls": dict(evaluation.calls),
        "changes": rewrite.changes if rewrite else "",
        "lines": len([line for line in evaluation.template.splitlines() if line.strip()]),
        "run": f"{RUNS_DIR}/{SAMPLE_DIR}",
        "label": evaluation.label,
    }


def tune(
    prepared: Prepared,
    settings: TuneSettings,
    *,
    ask: Callable[[str], Any] | None,
    say: Callable[[str], None],
) -> dict[str, Any]:
    """Run the loop and return the proposal; *ask* None uses the rule-based tuner."""
    workspace = prepared.workspace
    selection = prepared.selection
    # A tuning that stops half way must not leave an earlier proposal for --accept.
    shutil.rmtree(workspace.folder / RUNS_DIR, ignore_errors=True)
    for name in PROPOSAL_FILES:
        (workspace.folder / name).unlink(missing_ok=True)
    gold_fields = bool(settings.gold)

    best = evaluate(
        workspace, prepared.template, selection.sample, "round-0", folder_name=SAMPLE_DIR
    )
    rounds = [_round_entry(0, best, None)]
    say(f"round 0 (current prompt): sample score {best.score.value:.3f}")
    tuner_calls = 0
    stop = "rounds"
    without_gain = 0
    for n in range(1, settings.rounds + 1):
        if best.score.value >= settings.target:
            stop = "target"
            break
        if ask is None:
            rewrite = rewrite_by_rules(best.template, best, prepared.hints, gold_fields)
        else:
            rewrite = rewrite_with_model(
                best.template,
                best,
                ask=ask,
                hints=prepared.hints,
                output_fields=prepared.output_fields,
                gold_fields=gold_fields,
            )
        tuner_calls += rewrite.calls
        if not rewrite.usable:
            say(f"round {n}: the rewrite was refused ({'; '.join(rewrite.refused)}); stopping")
            stop = "refused"
            break
        candidate = evaluate(
            workspace,
            rewrite.template,
            selection.sample,
            f"round-{n}",
            folder_name=SAMPLE_DIR,
            fresh=False,
        )
        rounds.append(_round_entry(n, candidate, rewrite))
        note = rewrite.changes or "rewritten"
        say(f"round {n}: sample score {candidate.score.value:.3f} ({note})")
        if candidate.score.value > best.score.value:
            best, without_gain = candidate, 0
        else:
            without_gain += 1
            if without_gain >= _PATIENCE:
                stop = "no_gain"
                break

    holdout_check = None
    if best.template == prepared.template:
        verdict = UNCHANGED
        say("no round beat the current prompt on the sample: keeping it")
    else:
        current = evaluate(
            workspace,
            prepared.template,
            selection.holdout,
            HOLDOUT_CURRENT,
            judge_votes=settings.holdout_votes,
            folder_name=HOLDOUT_DIR,
        )
        tuned = evaluate(
            workspace,
            best.template,
            selection.holdout,
            HOLDOUT_TUNED,
            judge_votes=settings.holdout_votes,
            folder_name=HOLDOUT_DIR,
            fresh=False,
        )
        verdict = BETTER if tuned.score.value > current.score.value else NOT_BETTER
        holdout_check = {
            "judge_votes": settings.holdout_votes,
            "run": f"{RUNS_DIR}/{HOLDOUT_DIR}",
            "a": HOLDOUT_CURRENT,
            "b": HOLDOUT_TUNED,
            "current": {**current.score.summary(), "calls": dict(current.calls)},
            "tuned": {**tuned.score.summary(), "calls": dict(tuned.calls)},
        }
        say(
            f"held-back records: current {current.score.value:.3f}, tuned "
            f"{tuned.score.value:.3f} -> {'better' if verdict == BETTER else 'not better'}"
        )

    calls: dict[str, int] = {}
    runs = [*rounds, *(holdout_check or {}).values()]
    for entry in runs:
        if isinstance(entry, dict):
            for kind, count in (entry.get("calls") or {}).items():
                calls[kind] = calls.get(kind, 0) + count
    if tuner_calls:
        calls[TUNER_KIND] = tuner_calls
    calls["total"] = sum(calls.values())
    keys = selection.keys
    return {
        "workflow": workspace.workflow,
        "action": workspace.action,
        "sandbox": sandbox.is_active(),
        "verdict": verdict,
        "stopped": stop,
        # In the form that matched the block: --accept compares it with the block.
        "current_prompt": written_prompt(prepared.template, prepared.written_steps),
        "tuned_prompt": written_prompt(best.template, prepared.written_steps),
        "best_round": next(r["round"] for r in rounds if r["label"] == best.label),
        "prompt_source": vars(prepared.prompt_source) if prepared.prompt_source else None,
        "sample": [keys.get(g, g) for g in selection.sample],
        "holdout": [keys.get(g, g) for g in selection.holdout],
        "rounds": rounds,
        "holdout_check": holdout_check,
        "calls": calls,
        "model": prepared.action_config.get("model_name"),
        "tuner_model": None
        if ask is None
        else (prepared.tuner_model or prepared.action_config.get("model_name")),
        "settings": {
            "sample": settings.sample,
            "holdout": settings.holdout,
            "rounds": settings.rounds,
            "target": settings.target,
            "seed": settings.seed,
            "gold": gold_fields,
        },
    }
