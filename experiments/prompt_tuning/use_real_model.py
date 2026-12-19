"""Copy simproj/ and tunerproj/ to real/, pointed at a real OpenAI model instead of sim_llm.py.

    python use_real_model.py gpt-model-name
    export OPENAI_API_KEY=...     # or a network secret for api.openai.com and any dummy value
    TUNER_PROJECT=real/tunerproj python tune_loop.py --project real/simproj ...

The classifier, the judge and the tuner all use the model you name.
"""

import shutil
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent
OUT = HERE / "real"
SKIP = shutil.ignore_patterns("store", "logs", "artefact", "templates", "output", "__pycache__")


def point_at(config_path: Path, model: str) -> None:
    config = yaml.safe_load(config_path.read_text())
    defaults = config["defaults"]
    defaults.pop("base_url", None)
    defaults.update(model_vendor="openai", model_name=model, api_key="OPENAI_API_KEY")
    for action in config["actions"]:
        for rule in (action.get("expect") or {}).get("expectations", []):
            (rule.get("params") or {}).pop("model", None)  # the judge uses the action's model
    config_path.write_text(yaml.safe_dump(config, sort_keys=False, width=200))


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    model = sys.argv[1]
    for name in ("simproj", "tunerproj"):
        target = OUT / name
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(HERE / name, target, ignore=SKIP)
        for config_path in target.glob("agent_workflow/*/agent_config/*.yml"):
            point_at(config_path, model)
    print(f"real/simproj and real/tunerproj now use {model} on OpenAI")


if __name__ == "__main__":
    main()
