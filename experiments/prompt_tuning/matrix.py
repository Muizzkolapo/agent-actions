"""Run tune_loop.py over a grid, 4 at a time, and write one JSON line per run."""

import itertools
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

T = Path(__file__).parent
name = sys.argv[1]
grid = json.loads(sys.argv[2])
extra = sys.argv[3:]
keys = list(grid)
combos = [dict(zip(keys, v)) for v in itertools.product(*grid.values())]
out = T / "matrix" / name
out.mkdir(parents=True, exist_ok=True)


def run(c):
    tag = "_".join(f"{k}{v}" for k, v in c.items())
    cmd = [
        sys.executable,
        str(T / "tune_loop.py"),
        "--project",
        str(T / os.environ.get("SIMPROJ", "simproj")),
        "--workflow",
        "csv_classify",
        "--action",
        "classify_message",
        "--prompt-name",
        "Classify_Message",
        "--gold",
        str(T / "gold.json"),
        "--out",
        str(out / tag),
        *extra,
    ]
    for k, v in c.items():
        cmd += [f"--{k}", str(v)]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=T)
    if p.returncode:
        return {**c, "error": p.stdout[-500:] + p.stderr[-1500:]}
    log = json.loads((out / tag / "log.json").read_text())
    return {
        **c,
        "sample": log["sample"],
        "probe_calls": log.get("probe_calls", 0),
        "accept": log["accept"],
        "rounds": [r["score"] for r in log["rounds"]],
        "lines": log["rounds"][-1]["lines"],
        **{
            f"{m}_{w}": log["checks"][m][w]["score"]
            for m in ("current", "tuned")
            for w in ("holdout", "all_no_repair", "all_with_repair")
        },
        "calls_current": log["checks"]["current"]["all_with_repair"]["calls"],
        "calls_tuned": log["checks"]["tuned"]["all_with_repair"]["calls"],
    }


with ThreadPoolExecutor(4) as pool, open(out / "results.jsonl", "w") as fh:
    for res in pool.map(run, combos):
        fh.write(json.dumps(res) + "\n")
        fh.flush()
print("done", len(combos))
