"""Prove a one-run prompt override in-process: no file edit, real agac run, then read what happened."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ["AA_SKIP_ENV_VALIDATION"] = "1"
proj = Path(sys.argv[1]).resolve()
NEW = Path(sys.argv[2]).read_text()
os.chdir(proj)
import agent_actions.workflow.config_pipeline as cp
from agent_actions.cli.args import RunCommandArgs
from agent_actions.cli.run import RunCommand

original = cp.apply_model_overrides


def swap(action_configs, overrides, workflow_name):
    result = original(action_configs, overrides, workflow_name)
    action_configs["classify_message"]["prompt"] = NEW  # the one-run prompt
    return result


cp.apply_model_overrides = swap
LABEL = os.environ.get("LABEL", "override-1")
RERUN = tuple(a for a in os.environ.get("RERUN", "").split(",") if a)
args = RunCommandArgs(
    agent="csv_classify",
    fresh=not RERUN,
    rerun=RERUN,
    label=LABEL,
    model_overrides=(("classify_message", "sim"),),
)
try:
    RunCommand(args).execute(project_root=proj)
except SystemExit as e:
    print("exit", e.code)
