"""`agac tune`: tune one action's prompt on a few records of its last run.

The tuning answers records in a copy of the store under ``agent_io/tune/<action>/``,
loading only the action and what it reads. It writes a proposal there and changes
nothing in ``prompt_store/``; ``--accept`` writes the tuned prompt into its block.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click

from agent_actions.cli.cli_decorators import (
    handles_user_errors,
    requires_project,
    sandbox_option,
    workflow_option,
)
from agent_actions.config import sandbox

SANDBOX_HELP = (
    "Tune on what sandbox runs stored, with the mock and a rule-based tuner: tests the "
    "loop offline (the mock's answers do not depend on the prompt)"
)


def _read_gold(path: str | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise click.UsageError(f"--gold cannot read {path}: {error}") from error
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise click.UsageError(
            f"--gold {path} must be a JSON object that maps a record key to the field "
            'values it should get, e.g. {"M-01": {"category": "billing"}}'
        )
    return data


def _print_result(proposal: dict[str, Any], folder: Path, workflow: str, action: str) -> None:
    rounds = proposal["rounds"]
    best = next(r for r in rounds if r["round"] == proposal["best_round"])
    click.echo("")
    click.echo(
        f"Sample score: {rounds[0]['score']:.3f} -> {best['score']:.3f} "
        f"(best round {best['round']})"
    )
    check = proposal.get("holdout_check")
    if check:
        click.echo(
            f"Held-back score: current {check['current']['score']:.3f}, tuned "
            f"{check['tuned']['score']:.3f}"
        )
    calls = proposal["calls"]
    shown = ", ".join(f"{kind} {count}" for kind, count in calls.items() if kind != "total")
    # In a sandbox tuning the mock answers every call: no model is called.
    calls_of = "Mock calls" if proposal.get("sandbox") else "Model calls"
    click.echo(f"{calls_of}: {calls['total']} ({shown})")
    click.echo(f"Proposal: {folder / 'proposal.json'} (prompt.txt, diff.txt)")
    verdict = proposal["verdict"]
    if verdict == "better" and proposal.get("sandbox"):
        click.echo(
            "The tuned prompt scored better with the mock, whose answers do not depend on the "
            "prompt: --accept refuses a sandbox proposal. Tune without --sandbox to accept one."
        )
    elif verdict == "better" and not proposal.get("prompt_source"):
        click.echo(
            "The tuned prompt is better on the held-back records, but the prompt is not the "
            "text of one prompt_store block (an include builds it, or two blocks hold it): "
            f"--accept cannot write it. Read diff.txt, then copy {folder / 'prompt.txt'} into "
            "the prompt by hand."
        )
    elif verdict == "better":
        click.echo("The tuned prompt is better on the held-back records. Read diff.txt, then:")
        click.echo(f"  agac tune -w {workflow} -A {action} --accept")
    elif verdict == "not_better":
        click.echo(
            "The tuned prompt is not better on the held-back records: keep the current one."
        )
    else:
        click.echo("No rewrite beat the current prompt on the sample: keep the current one.")


@click.command("tune")
@workflow_option("agent")
@click.option("-A", "--action", required=True, help="The LLM action whose prompt to tune.")
@click.option(
    "-u",
    "--user-code",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="The tools folder (custom expect rules, tool functions), when neither "
    "agent_actions.yml nor the workflow sets tool_path.",
)
@click.option(
    "--sample",
    default=3,
    show_default=True,
    type=click.IntRange(min=1),
    help="Records the tuner rewrites the prompt on.",
)
@click.option(
    "--holdout",
    default=5,
    show_default=True,
    type=click.IntRange(min=1),
    help="Other records that check the result; the tuner never sees them.",
)
@click.option(
    "--rounds",
    default=3,
    show_default=True,
    type=click.IntRange(min=1, max=10),
    help="Rewrites, at most.",
)
@click.option(
    "--target",
    default=1.0,
    show_default=True,
    type=click.FloatRange(0, 1),
    help="The sample score that ends the loop.",
)
@click.option(
    "--seed",
    default=1,
    show_default=True,
    type=int,
    help="Seed of the record choice: the same seed picks the same records.",
)
@click.option(
    "--gold",
    "gold_path",
    default=None,
    help="JSON file mapping a record key to the field values it should get.",
)
@click.option(
    "--record-key",
    default="id",
    show_default=True,
    help="The source field that names each record, in the output and in --gold "
    "(a record without it is named by its id).",
)
@click.option(
    "--tuner-model",
    default=None,
    help="Model that rewrites the prompt, with the action's vendor. Default: tuner_model "
    "in agent_actions.yml, else the action's model.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Print the records and the most calls the tuning can make; call nothing.",
)
@click.option(
    "--accept",
    is_flag=True,
    help="Write the last proposal's tuned prompt into its prompt_store block.",
)
@sandbox_option(help=SANDBOX_HELP, note="tuning on the sandbox store, with the mock")
@requires_project
@handles_user_errors("tune")
def tune(
    agent: str,
    action: str,
    user_code: Path | None,
    sample: int,
    holdout: int,
    rounds: int,
    target: float,
    seed: int,
    gold_path: str | None,
    record_key: str,
    tuner_model: str | None,
    dry_run: bool,
    accept: bool,
    project_root: Path | None = None,
) -> None:
    """Tune one action's prompt on a few records of its last run.

    agac picks --sample records the last run got wrong, scores the current prompt on
    them with the action's expect: rules (and --gold), lets a tuner model rewrite it,
    and keeps the best rewrite. It then compares the current and the tuned prompt on
    --holdout other records. It writes a proposal under agent_io/tune/<action>/ and
    changes nothing in prompt_store/ until --accept.
    """
    from agent_actions.tune.errors import TuneError
    from agent_actions.tune.loop import TuneSettings, model_asker, most_calls, prepare
    from agent_actions.tune.loop import tune as run_tuning
    from agent_actions.tune.proposal import accept as accept_proposal
    from agent_actions.tune.proposal import write_proposal

    assert project_root is not None
    workflow = Path(agent).stem
    try:
        if accept:
            from agent_actions.config.project_paths import ProjectPathsFactory
            from agent_actions.tune.evaluate import TUNE_DIR

            paths = ProjectPathsFactory.create_project_paths(
                workflow, workflow, auto_create=False, project_root=project_root
            )
            folder = sandbox.run_dir(paths.io_dir) / TUNE_DIR / action
            source = accept_proposal(project_root, folder)
            click.echo(f"Wrote the tuned prompt into {{prompt {source.block}}} in {source.file}.")
            click.echo(
                f"Run agac run -w {workflow} --rerun {action}{sandbox.flag()} to answer "
                "every record with it."
            )
            return
        settings = TuneSettings(
            sample=sample,
            holdout=holdout,
            rounds=rounds,
            target=target,
            seed=seed,
            tuner_model=tuner_model,
            gold=_read_gold(gold_path),
            key_field=record_key,
            user_code=user_code.resolve() if user_code else None,
        )
        prepared = prepare(project_root, workflow, action, settings)
        keys = prepared.selection.keys
        click.echo(
            f"{action}: {prepared.selection.answered} answered record(s) in the last run, "
            f"{prepared.selection.failing} with a failure or a repair."
        )
        click.echo("Sample: " + ", ".join(keys[g] for g in prepared.selection.sample))
        click.echo("Held back: " + ", ".join(keys[g] for g in prepared.selection.holdout))
        if dry_run:
            calls = most_calls(prepared, settings)
            calls_of = "mock calls" if sandbox.is_active() else "model calls"
            click.echo(
                f"At most {calls['total']} {calls_of}: {calls['sample']} on the sample, "
                f"{calls['holdout']} on the held-back records, {calls['tuner']} by the tuner."
            )
            return
        ask = None if sandbox.is_active() else model_asker(prepared)
        proposal = run_tuning(prepared, settings, ask=ask, say=click.echo)
        write_proposal(prepared.workspace.folder, proposal)
    except TuneError as error:
        raise click.ClickException(str(error)) from None
    _print_result(proposal, prepared.workspace.folder, workflow, action)
