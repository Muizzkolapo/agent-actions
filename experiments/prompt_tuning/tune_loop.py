"""Prototype of a prompt tuning loop on top of the agac CLI (a spike, not product code).

For one LLM action: score the current prompt on a small sample with the action's own
expect rules (and gold labels if given), let a tuner rewrite the prompt from the failures,
repeat, check the best prompt on held-back records, then measure it on every record with
repair on. Each evaluation runs `agac run --fresh` in its own copy of the project, so runs
never share a store.

    python tune_loop.py --project simproj --workflow csv_classify --action classify_message \
        --prompt-name Classify_Message --gold gold.json --sample 3 --holdout 5 --rounds 5 \
        --tuner compact --out runs/exp1
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import random
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from template_guard import references

AGAC = "agac"
SKIP = shutil.ignore_patterns(
    "store", "sandbox", ".agac", "logs", "artefact", "output", "__pycache__"
)


# --------------------------------------------------------------------------- project i/o
@dataclass
class Project:
    root: Path
    workflow: str
    action: str
    prompt_name: str

    @property
    def wf_dir(self) -> Path:
        return self.root / "agent_workflow" / self.workflow

    @property
    def config_path(self) -> Path:
        return self.wf_dir / "agent_config" / f"{self.workflow}.yml"

    @property
    def staging(self) -> Path:
        return next((self.wf_dir / "agent_io" / "staging").glob("*.csv"))

    def store_file(self) -> Path:
        for path in (self.root / "prompt_store").rglob("*.md"):
            if f"{{prompt {self.prompt_name}}}" in path.read_text():
                return path
        raise SystemExit(f"no prompt block {self.prompt_name}")

    def template(self) -> str:
        text = self.store_file().read_text()
        m = re.search(
            r"\{prompt %s\}\n(.*?)\{end_prompt\}" % re.escape(self.prompt_name), text, re.S
        )
        return m.group(1)

    def set_template(self, template: str) -> None:
        path = self.store_file()
        text = path.read_text()
        pattern = r"(\{prompt %s\}\n)(.*?)(\{end_prompt\})" % re.escape(self.prompt_name)
        path.write_text(
            re.sub(
                pattern,
                lambda m: m.group(1) + template.rstrip("\n") + "\n" + m.group(3),
                text,
                flags=re.S,
            )
        )

    def action_config(self) -> dict[str, Any]:
        config = yaml.safe_load(self.config_path.read_text())
        return next(a for a in config["actions"] if a.get("name") == self.action)

    def set_repair(self, on: bool) -> None:
        config = yaml.safe_load(self.config_path.read_text())
        for a in config["actions"]:
            if a.get("name") == self.action:
                expect = a.setdefault("expect", {})
                if on:
                    expect.update(repair="auto", max_iterations=3, on_exhausted="return_last")
                else:
                    expect["repair"] = "none"
                    expect.pop("max_iterations", None)
                    expect.pop("on_exhausted", None)
        self.config_path.write_text(yaml.safe_dump(config, sort_keys=False))

    def rows(self) -> list[dict[str, str]]:
        return list(csv.DictReader(self.staging.open()))

    def stage(self, rows: list[dict[str, str]]) -> None:
        with self.staging.open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def copy(self, dest: Path) -> Project:
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(self.root, dest, ignore=SKIP)
        return Project(dest, self.workflow, self.action, self.prompt_name)

    def agac(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "AA_SKIP_ENV_VALIDATION": "1"}
        return subprocess.run(
            [AGAC, *args], cwd=self.root, env=env, capture_output=True, text=True
        )

    def json_out(self, *args: str) -> Any:
        out = self.agac(*args).stdout
        start = min(
            [i for i in (out.find("\n["), 0 if out.startswith("[") else -1) if i >= 0] or [-1]
        )
        return json.loads(out[start:]) if start >= 0 else []


# --------------------------------------------------------------------------- evaluation
@dataclass
class RecordResult:
    id: str
    message: str
    answer: dict[str, Any]
    failed: list[tuple[str, str]]  # (rule id, detail)
    rules_passed: int
    rules_total: int
    gold_misses: dict[str, tuple[str, str]]  # field -> (got, want)


@dataclass
class Evaluation:
    template: str
    records: list[RecordResult]
    calls: int
    exit_code: int
    label: str = ""

    @property
    def rule_rate(self) -> float:
        total = sum(r.rules_total for r in self.records)
        return sum(r.rules_passed for r in self.records) / total if total else 0.0

    @property
    def gold_rate(self) -> float:
        fields = [f for r in self.records for f in GOLD_FIELDS]
        misses = sum(len(r.gold_misses) for r in self.records)
        return 1 - misses / len(fields) if fields else 1.0

    @property
    def record_pass_rate(self) -> float:
        ok = sum(1 for r in self.records if not r.failed and not r.gold_misses)
        return ok / len(self.records) if self.records else 0.0

    @property
    def score(self) -> float:
        return (self.rule_rate + self.gold_rate) / 2 if GOLD else self.rule_rate

    def summary(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 3),
            "rules": round(self.rule_rate, 3),
            "gold": round(self.gold_rate, 3),
            "records_clean": round(self.record_pass_rate, 3),
            "calls": self.calls,
            "calls_per_record": round(self.calls / max(1, len(self.records)), 2),
            "n": len(self.records),
        }


GOLD: dict[str, dict[str, str]] = {}
GOLD_FIELDS: list[str] = []


def evaluate(
    base: Project,
    template: str,
    rows: list[dict[str, str]],
    work: Path,
    label: str,
    repair: bool,
    id_field: str,
) -> Evaluation:
    proj = base.copy(work)
    proj.set_template(template)
    proj.set_repair(repair)
    proj.stage(rows)
    run = proj.agac("run", "-w", proj.workflow, "--fresh", "--label", label)
    if run.returncode not in (0, 3):
        raise RuntimeError(
            f"agac run failed ({run.returncode}):\n{run.stdout[-2000:]}\n{run.stderr[-2000:]}"
        )
    records = proj.json_out("records", "-w", proj.workflow, "-A", proj.action)
    traces = proj.json_out(
        "traces", "-w", proj.workflow, "-A", proj.action, "--run", "current", "--json"
    )
    results = []
    for rec in records:
        content = rec.get("content") or {}
        src = content.get("source") or {}
        answer = dict(content.get(proj.action) or {})
        verdict = answer.pop("expect", {}) or {}
        outcomes = [o for o in verdict.get("outcomes") or [] if not o.get("skipped")]
        failed = [(o["id"], o.get("detail") or "") for o in outcomes if not o.get("passed")]
        rid = str(src.get(id_field, ""))
        misses = {}
        for f in GOLD_FIELDS:
            want = (GOLD.get(rid) or {}).get(f)
            if want is not None and answer.get(f) != want:
                misses[f] = (str(answer.get(f)), want)
        results.append(
            RecordResult(
                rid,
                str(src.get("message", "")),
                answer,
                failed,
                len(outcomes) - len(failed),
                len(outcomes),
                misses,
            )
        )
    # A staged row with no answer (an API error, a failed record) counts as failing every rule.
    answered = {r.id for r in results}
    rule_count = max(1, len((proj.action_config().get("expect") or {}).get("expectations", [])))
    for row in rows:
        rid = str(row.get(id_field, ""))
        if rid in answered:
            continue
        want = {f: (GOLD.get(rid) or {}).get(f) for f in GOLD_FIELDS}
        results.append(
            RecordResult(
                rid,
                str(row.get("message", "")),
                {},
                [("no_answer", "the run produced no answer for this record")],
                0,
                rule_count,
                {f: ("None", w) for f, w in want.items() if w is not None},
            )
        )
    results.sort(key=lambda r: r.id)
    return Evaluation(template, results, len(traces), run.returncode, label)


# --------------------------------------------------------------------------- tuners
@dataclass
class TunerState:
    rules: dict[str, str] = field(default_factory=dict)  # key -> rule line (insertion ordered)
    examples: dict[str, str] = field(default_factory=dict)  # record id -> example line
    reasons: dict[str, list[str]] = field(default_factory=dict)  # judge rule id -> reasons seen


MAX_LINES = 0


def render_budget(base_template: str, state: TunerState) -> str:
    hints = [r for k, r in state.rules.items() if not k.startswith("judge:")]
    judges = [r for k, r in state.rules.items() if k.startswith("judge:")]
    rules = []
    if hints:
        rules.append(" ".join(h.rstrip(".") + "." for h in hints))
    rules += judges
    examples = list(state.examples.values())[-2:]

    def text(rs, ex):
        parts = [base_template.rstrip("\n")]
        if rs:
            parts.append("Rules:\n" + "\n".join(f"- {r}" for r in rs))
        if ex:
            parts.append("Examples:\n" + "\n".join(f"- {e}" for e in ex))
        return "\n\n".join(parts) + "\n"

    while (
        MAX_LINES
        and len([l for l in text(rules, examples).splitlines() if l.strip()]) > MAX_LINES
        and (examples or len(rules) > 1)
    ):
        if examples:
            examples.pop(0)
        else:
            rules.pop()
    return text(rules, examples)


def render(base_template: str, state: TunerState) -> str:
    parts = [base_template.rstrip("\n")]
    if state.rules:
        parts.append(
            "Rules learned from review:\n" + "\n".join(f"- {r}" for r in state.rules.values())
        )
    if state.examples:
        parts.append("Examples:\n" + "\n".join(f"- {e}" for e in state.examples.values()))
    return "\n\n".join(parts) + "\n"


def tune_rules(
    ev: Evaluation, state: TunerState, rules_cfg: dict[str, dict], mode: str, max_examples: int
) -> TunerState:
    """A generic rule-based tuner: it knows the rule config and the failures, not the model.

    mode "append": one line per distinct failure text (grows fast, like naive feedback);
    mode "compact": one line per rule id, the latest reason wins;
    mode "examples": only gold examples, no rule lines.
    """
    new = TunerState(
        dict(state.rules), dict(state.examples), {k: list(v) for k, v in state.reasons.items()}
    )
    for r in ev.records:
        for rule_id, detail in r.failed:
            cfg = rules_cfg.get(rule_id, {})
            if mode == "examples":
                continue
            if cfg.get("hint"):
                line = cfg["hint"]
            elif cfg.get("type") == "llm_judge":
                rule_text = (cfg.get("params") or {}).get("rule", "")
                line = f"{cfg.get('field', 'the answer')}: {rule_text} A reviewer rejected an answer because: {detail}"
            else:
                line = f"{rule_id}: {detail}"
            if mode == "budget":
                if cfg.get("type") == "llm_judge":
                    rule_text = (cfg.get("params") or {}).get("rule", "")
                    key = f"judge:{rule_id}"
                    if key not in new.rules:
                        new.rules[key] = (
                            f"{cfg.get('field', 'the answer')}: {rule_text} Avoid: {detail}"
                        )
                else:
                    new.rules[rule_id] = line
                continue
            if mode == "accumulate" and cfg.get("type") == "llm_judge":
                reasons = new.reasons.setdefault(rule_id, [])
                if detail and detail not in reasons:
                    reasons.append(detail)
                rule_text = (cfg.get("params") or {}).get("rule", "")
                line = (
                    f"{cfg.get('field', 'the answer')}: {rule_text} Reviewers rejected answers because: "
                    + " / ".join(reasons[-3:])
                )
                key = rule_id
            else:
                key = rule_id if mode in ("compact", "accumulate") else f"{rule_id}:{line}"
            new.rules[key] = line
        if r.gold_misses and mode in ("compact", "append", "examples", "accumulate", "budget"):
            want = {f: (GOLD.get(r.id) or {}).get(f) for f in GOLD_FIELDS}
            labels = ", ".join(f"{f}: {v}" for f, v in want.items() if v)
            new.examples[r.id] = f'Example: "{r.message}" -> {labels}'
    if len(new.examples) > max_examples:
        keep = list(new.examples)[-max_examples:]
        new.examples = {k: new.examples[k] for k in keep}
    return new


# --------------------------------------------------------------------------- agac tuner
TUNER_PROJECT = Path(os.environ.get("TUNER_PROJECT", Path(__file__).parent / "tunerproj"))


def template_variables(template: str) -> list[str]:
    """Dotted names the template reads, as the tuner's keeps_variables rule counts them."""
    return sorted(r for r in references(template) if "." in r)


def tune_with_agac(
    ev: Evaluation,
    template: str,
    rules_cfg: dict[str, dict],
    work: Path,
    target_action: str,
    must_keep: list[str],
) -> tuple[str, int]:
    """Run the tuner workflow (an agac LLM action) on the failure report; return (template, tuner calls)."""
    fail, gold = [], []
    for r in ev.records:
        for rid, detail in r.failed:
            hint = rules_cfg.get(rid, {}).get("hint")
            fail.append(f"- {rid}: {detail}" + (f" (hint: {hint})" if hint else ""))
        if r.gold_misses:
            g = GOLD[r.id]
            gold.append(
                f'- Example: "{r.message}" -> '
                + ", ".join(f"{f}: {g[f]}" for f in GOLD_FIELDS if f in g)
            )
    if not fail and not gold:
        return template, 0
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(TUNER_PROJECT, work, ignore=SKIP)
    tuner_config = work / "agent_workflow/tuner/agent_config/tuner.yml"
    config = yaml.safe_load(tuner_config.read_text())
    for action in config["actions"]:
        for rule in (action.get("expect") or {}).get("expectations", []):
            if rule.get("type") == "keeps_variables":
                rule.setdefault("params", {})["must_keep"] = must_keep
    tuner_config.write_text(yaml.safe_dump(config, sort_keys=False, width=200))
    record = {
        "target_action": target_action,
        "template": template,
        "failures": "\n".join(dict.fromkeys(fail)),
        "gold": "\n".join(gold),
        "must_keep": ", ".join(must_keep),
    }
    (work / "agent_workflow/tuner/agent_io/staging/round1.json").write_text(json.dumps([record]))
    env = {**os.environ, "AA_SKIP_ENV_VALIDATION": "1"}
    run = subprocess.run(
        [AGAC, "run", "-w", "tuner", "-u", "tools", "--fresh"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )
    tuner = Project(work, "tuner", "rewrite_prompt", "Rewrite")
    traces = tuner.json_out(
        "traces", "-w", "tuner", "-A", "rewrite_prompt", "--run", "current", "--json"
    )
    recs = tuner.json_out("records", "-w", "tuner", "-A", "rewrite_prompt")
    answer = ((recs[0].get("content") or {}).get("rewrite_prompt") or {}) if recs else {}
    if (
        run.returncode not in (0, 3)
        or not answer.get("prompt")
        or not (answer.get("expect") or {}).get("overall_pass", False)
    ):
        return template, len(
            traces
        )  # the tuner's rewrite failed its checks: keep the current template
    return answer["prompt"], len(traces)


# --------------------------------------------------------------------------- the loop
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--workflow", required=True)
    ap.add_argument("--action", required=True)
    ap.add_argument("--prompt-name", required=True)
    ap.add_argument("--id-field", default="id")
    ap.add_argument("--gold")
    ap.add_argument("--gold-fields", default="category,urgency")
    ap.add_argument("--sample", type=int, default=3)
    ap.add_argument("--holdout", type=int, default=5)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--target", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--tuner",
        default="compact",
        choices=["compact", "append", "examples", "accumulate", "budget", "agac"],
    )
    ap.add_argument("--max-examples", type=int, default=4)
    ap.add_argument("--select", default="random", choices=["random", "failures"])
    ap.add_argument("--max-lines", type=int, default=0)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if args.sample < 1 or args.holdout < 1:
        ap.error("--sample and --holdout must be at least 1")

    global GOLD, GOLD_FIELDS, MAX_LINES
    if args.gold:
        GOLD = json.loads(Path(args.gold).read_text())
        GOLD_FIELDS = [f for f in args.gold_fields.split(",") if f]

    MAX_LINES = args.max_lines
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    (out / "work").mkdir(parents=True)
    base = Project(Path(args.project).resolve(), args.workflow, args.action, args.prompt_name)
    rows = base.rows()
    rng = random.Random(args.seed)
    order = rows[:]
    rng.shuffle(order)
    holdout = order[: args.holdout]
    pool = order[args.holdout :]
    if args.select == "failures":
        probe = evaluate(
            base, base.template(), pool, out / "work" / "probe", "probe", False, args.id_field
        )
        by_id = {r[args.id_field]: r for r in pool}
        chosen, seen = [], set()
        # Greedy: take the record that adds the most failure kinds not seen yet.
        candidates = {
            p.id: {k for k, _ in p.failed} | {f"gold:{f}" for f in p.gold_misses}
            for p in probe.records
        }
        while len(chosen) < args.sample and candidates:
            rid = max(candidates, key=lambda k: (len(candidates[k] - seen), len(candidates[k]), k))
            seen |= candidates.pop(rid)
            chosen.append(by_id[rid])
        sample = chosen
        log_probe_calls = probe.calls
    else:
        sample = pool[: args.sample]
        log_probe_calls = 0
    rules_cfg = {
        e["id"]: e for e in (base.action_config().get("expect") or {}).get("expectations", [])
    }
    base_template = base.template()
    log: dict[str, Any] = {
        "args": vars(args),
        "probe_calls": log_probe_calls,
        "sample": [r[args.id_field] for r in sample],
        "holdout": [r[args.id_field] for r in holdout],
        "rounds": [],
    }

    def ev(template: str, rset: list, tag: str, repair: bool = False) -> Evaluation:
        return evaluate(base, template, rset, out / "work" / tag, tag, repair, args.id_field)

    state = TunerState()
    tuner_calls = 0
    current = base_template
    best = ev(current, sample, "r0")
    log["rounds"].append({"round": 0, **best.summary(), "lines": len(current.splitlines())})
    print(f"round 0  {best.summary()}", flush=True)
    last = best
    for n in range(1, args.rounds + 1):
        if best.score >= args.target:
            break
        if args.tuner == "agac":
            current, tcalls = tune_with_agac(
                last,
                current,
                rules_cfg,
                out / "work" / f"tuner{n}",
                args.action,
                template_variables(base_template),
            )
            tuner_calls += tcalls
        else:
            state = tune_rules(last, state, rules_cfg, args.tuner, args.max_examples)
            current = (render_budget if args.tuner == "budget" else render)(base_template, state)
        e = ev(current, sample, f"r{n}")
        log["rounds"].append({"round": n, **e.summary(), "lines": len(current.splitlines())})
        print(f"round {n}  {e.summary()}  lines={len(current.splitlines())}", flush=True)
        last = e
        if e.score > best.score:
            best = e
    # Held-back check and the full measurement, with and without repair.
    checks = {}
    changed = best.template != base_template
    for name, template in (("current", base_template), ("tuned", best.template)):
        if name == "tuned" and not changed:
            checks["tuned"] = checks["current"]  # no round beat round 0: nothing to compare
            continue
        h = ev(template, holdout, f"holdout-{name}")
        full_raw = ev(template, rows, f"all-raw-{name}")
        full_rep = ev(template, rows, f"all-repair-{name}", repair=True)
        checks[name] = {
            "holdout": h.summary(),
            "all_no_repair": full_raw.summary(),
            "all_with_repair": full_rep.summary(),
        }
    log["checks"] = checks
    log["tuner_calls"] = tuner_calls
    accept = (
        changed and checks["tuned"]["holdout"]["score"] > checks["current"]["holdout"]["score"]
    )
    log["accept"] = accept
    (out / "tuned_prompt.txt").write_text(best.template)
    (out / "diff.txt").write_text(
        "".join(
            difflib.unified_diff(
                base_template.splitlines(True), best.template.splitlines(True), "current", "tuned"
            )
        )
    )
    (out / "log.json").write_text(json.dumps(log, indent=1))
    print(json.dumps(checks, indent=1))
    if accept:
        print("ACCEPT")
    elif not changed:
        print("KEEP CURRENT (no round beat the current prompt on the sample)")
    else:
        print("KEEP CURRENT (the tuned prompt is not better on the held-back records)")


if __name__ == "__main__":
    sys.exit(main())
