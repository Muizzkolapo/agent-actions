"""The incident_triage example formats every incident, whatever its severity (1519).

Its executive summary is guarded to SEV1/SEV2. With `on_false: filter` an incident the
guard turned away never reached `format_triage_output`, so a run with no SEV1 or SEV2
incident produced no triage output. The guard skips instead: each incident is
formatted, and only a SEV1 or SEV2 incident has a summary. The sandbox run uses the
example's own scenario (sandbox.yml), which gives the incidents each severity.
"""

from __future__ import annotations

import json
import shutil

from tests._support.agac_cli import REPO, run_agac

_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", ".agac", "*.db", "*.csv", "eval.md"
)


def test_every_incident_reaches_the_triage_output(tmp_path):
    root = tmp_path / "incident_triage"
    shutil.copytree(REPO / "examples" / "incident_triage", root, ignore=_RUN_OUTPUT)
    staging = root / "agent_workflow" / "incident_triage" / "agent_io" / "staging"
    incidents = json.loads((staging / "incidents.json").read_text(encoding="utf-8"))

    result = run_agac(root, "run", "-w", "incident_triage", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "incident_triage", "-A", "format_triage_output", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    formatted = [row["content"]["format_triage_output"] for row in rows]
    assert len(formatted) == len(incidents) > 1
    paged = {"SEV1", "SEV2"}
    assert {t["severity"] in paged for t in formatted} == {True, False}
    for triage in formatted:
        assert triage["triage_id"] == f"triage-{triage['incident_id']}"
        assert bool(triage["executive_summary"]) == (triage["severity"] in paged)


def test_the_review_page_shows_the_golden_values_next_to_the_result(tmp_path):
    root = tmp_path / "incident_triage"
    shutil.copytree(REPO / "examples" / "incident_triage", root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", "incident_triage", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(root, "records", "-w", "incident_triage", "-A", "approve_page", "--sandbox")
    assert shown.returncode == 0, shown.stdout + shown.stderr

    seed = root / "seed_data" / "golden_incidents.json"
    golden = {g["incident_id"]: g for g in json.loads(seed.read_text(encoding="utf-8"))}
    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    assert rows
    for row in rows:
        check = row["content"]["golden_check"]
        g = golden[check["incident_id"]]
        want = {"component": g["component"], "severity": g["severity"], "team": g["team"]}
        assert {k: check["golden_" + k] for k in want} == want
