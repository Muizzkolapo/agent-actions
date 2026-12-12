"""Build the incident_triage incidents, past incidents and golden records from a public dataset.

The source is IT-incidents (MIT): 4,040 IT tickets, each with a log line and the diagnosis
and resolution that an engineer wrote. https://huggingface.co/datasets/Loukh1/IT-incidents

A person picked the 12 rows in PICKS and labelled each one by hand: the component, the
three impact facts and the severity that the policy gives them (seed_data/oncall_policy.json).
The past incidents are other rows of the same source: for each pick, the 3 rows most like
it, and 3 more rows of each service. A past incident never repeats the ticket of a pick.

Download the source at the pinned revision, then run this script from the project root:

    curl -L -o combined_incidents.json \
      https://huggingface.co/datasets/Loukh1/IT-incidents/resolve/b96c81af56999fd2b771fb776141e0fe98f1e6a2/combined_incidents.json
    python data/build_incidents.py combined_incidents.json

It writes agent_workflow/incident_triage/agent_io/staging/incidents.json,
knowledge/past_incidents.jsonl and seed_data/golden_incidents.json.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

SOURCE_SHA256 = "53c8d350a5fcfcaa963442dd6207db23d84e76f4b7ad88439dbed9a197c37f15"

# (row of the source, component, outage, customer_facing, security). The severity and the
# team come from these facts and the policy, so a label and the workflow use one rule.
# Each incident is in production, except the rows in TEST_SYSTEMS.
PICKS = [
    (2540, "certificates", "down", True, "none"),  # every HTTPS connection fails
    (1845, "web_proxy", "down", True, "none"),  # no live upstreams: GET / fails
    (1198, "certificates", "none", False, "compromise"),  # a private key may be leaked
    (3140, "web_proxy", "degraded", True, "none"),  # some requests get 502
    (1401, "web_proxy", "degraded", True, "none"),  # POST /checkout times out
    (2577, "dns", "down", False, "none"),  # cluster DNS is down
    (3470, "database", "degraded", False, "none"),  # binary logs cannot rotate
    (2840, "queue", "degraded", False, "none"),  # the broker refuses new queues
    (1527, "web_proxy", "none", False, "weakness"),  # a header shows the backend
    (619, "containers", "degraded", False, "none"),  # new pods cannot be scheduled
    (770, "search", "none", False, "none"),  # a dev cluster, no production impact
    (380, "queue", "none", False, "none"),  # a monitoring gap during the backup
]

TEST_SYSTEMS = {770}

# Responses that a template wrote, with no real diagnosis. No past incident uses one.
TEMPLATED = re.compile(
    r"The issue is related to|Inspect HAProxy logs in ELK|Likely root causes: "
    r"|Performance bottleneck from high query load|Configuration mismatch in nodes"
    r"|Affected pod `",
    re.IGNORECASE,
)
SIMILAR_PER_PICK = 3
OTHERS_PER_SERVICE = 3


def main(source: str) -> None:
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{source}: not the pinned revision of the source (sha256 differs)")
    rows = json.loads(raw.decode("utf-8"))
    policy = json.loads(Path("seed_data/oncall_policy.json").read_text(encoding="utf-8"))

    incidents, golden = [], []
    for row, component, outage, customer_facing, security in PICKS:
        ticket, log = _split_input(rows[row]["input"])
        incident_id = f"INC-{row:05d}"
        incidents.append({"incident_id": incident_id, "ticket": ticket, "log": log})
        environment = "test" if row in TEST_SYSTEMS else "production"
        facts = {
            "environment": environment,
            "outage": outage,
            "customer_facing": customer_facing,
            "security": security,
        }
        severity = severity_of(facts, policy)
        golden.append(
            {
                "incident_id": incident_id,
                "source_row": row,
                "source_service": rows[row]["service"],
                "component": component,
                **facts,
                "severity": severity,
                "team": team_of(component, security, policy),
            }
        )

    past = _past_incidents(rows)
    Path("agent_workflow/incident_triage/agent_io/staging/incidents.json").write_text(
        _rows(incidents), encoding="utf-8"
    )
    Path("knowledge/past_incidents.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in past), encoding="utf-8"
    )
    Path("seed_data/golden_incidents.json").write_text(_rows(golden), encoding="utf-8")
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {len(incidents)} incidents, {len(past)} past incidents and "
        f"{len(golden)} golden records"
    )


def severity_of(facts: dict, policy: dict) -> str:
    """The first rule of the policy whose conditions all match the facts gives the severity."""
    for rule in policy["severity_rules"]:
        if all(facts.get(key) == value for key, value in rule["when"].items()):
            return rule["severity"]
    return policy["default_severity"]


def team_of(component: str, security: str, policy: dict) -> str:
    if security == "compromise":
        return policy["security_team"]
    return policy["components"][component]["team"]


def _fix(text: str) -> str:
    # Some rows were saved as UTF-8 and read back as cp1252: "â€”" is an em dash.
    if "â" in text or "Ã" in text:
        try:
            return text.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return text
    return text


def _split_input(text: str) -> tuple[str, str]:
    ticket, _, log = _fix(text).partition("Log:")
    if not log:
        ticket, _, log = ticket.partition("Logs:")
    return ticket.removeprefix("Ticket:").strip(), log.strip()


def _split_response(text: str) -> tuple[str, str]:
    diagnosis, _, resolution = _fix(text).partition("Resolution:")
    return diagnosis.removeprefix("Diagnosis:").strip(), resolution.strip()


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]{3,}", text.lower()))


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _past_incidents(rows: list[dict]) -> list[dict]:
    picked = {row for row, *_ in PICKS}
    picked_tickets = {_split_input(rows[row]["input"])[0] for row in picked}
    clean, seen = [], set()
    for index, row in enumerate(rows):
        ticket, log = _split_input(row["input"])
        if index in picked or ticket in picked_tickets or ticket in seen:
            continue
        if TEMPLATED.search(row["response"]) or TEMPLATED.search(row["input"]):
            continue
        if "Resolution:" not in row["response"]:
            continue
        seen.add(ticket)
        clean.append((index, row, ticket, log))

    chosen: dict[int, tuple] = {}
    for row, *_ in PICKS:
        words = _words(rows[row]["input"])
        ranked = sorted(
            clean,
            key=lambda c: (-_overlap(words, _words(c[1]["input"])), c[0]),
        )
        for item in ranked[:SIMILAR_PER_PICK]:
            chosen[item[0]] = item
        service = rows[row]["service"]
        for item in [c for c in clean if c[1]["service"] == service][:OTHERS_PER_SERVICE]:
            chosen[item[0]] = item

    past = []
    for index, row, ticket, log in sorted(chosen.values(), key=lambda c: c[0]):
        diagnosis, resolution = _split_response(row["response"])
        past.append(
            {
                "incident_id": f"PI-{index:05d}",
                "service": row["service"],
                "ticket": ticket,
                "log": log,
                "diagnosis": diagnosis,
                "resolution": resolution,
            }
        )
    return past


def _rows(items: list[dict]) -> str:
    # One record on each line, so a diff shows the record that changed.
    return (
        "[\n" + ",\n".join("  " + json.dumps(item, ensure_ascii=False) for item in items) + "\n]\n"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python data/build_incidents.py <combined_incidents.json>")
    main(sys.argv[1])
