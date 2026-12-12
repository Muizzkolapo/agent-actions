# The incident_triage data

This folder tells where the incidents and the past incidents of `incident_triage` come
from, and tells how the golden record of each incident was set.

## The source

[IT-incidents](https://huggingface.co/datasets/Loukh1/IT-incidents) (MIT), revision
`b96c81af56999fd2b771fb776141e0fe98f1e6a2`, file `combined_incidents.json`. It holds
4,040 IT tickets for 26 services (Nginx, MySQL, Kubernetes, RabbitMQ and others). Each
ticket has a log line, and the diagnosis and resolution that an engineer wrote. Some
rows of the file were saved with broken characters ("â€”" for "—"):
`build_incidents.py` repairs them.

`build_incidents.py` builds every file again from the source, and checks the source by
its sha256.

## The incidents

`agent_workflow/incident_triage/agent_io/staging/incidents.json` holds 12 incidents. A
person picked them from the services that a web shop runs. The incident id holds the
row of the source, so `INC-02540` is row 2540. Each incident keeps the ticket and the
log of its row; the workflow never sees the diagnosis or the resolution of its own row.

## The golden records

`seed_data/golden_incidents.json` gives each incident the answer that the workflow
should reach:

| Field | Meaning | Set by |
|---|---|---|
| `component` | The part that fails, a name of `oncall_policy.json` | a person |
| `environment` | `production`, or `test` for a dev, test or staging system | a person |
| `outage` | `down`, `degraded` or `none` | a person |
| `customer_facing` | Shoppers or outside users see the fault | a person |
| `security` | `compromise`, `weakness` or `none` | a person |
| `severity` | The first severity rule of `oncall_policy.json` that matches the facts | the policy |
| `team` | The team of the component; the security team for a compromise | the policy |

The labels are judgment. Some are open to debate, for example INC-02577 ("CoreDNS pods
scheduled on tainted nodes; DNS unavailable"): it is labelled `dns`, down for internal
systems, so SEV2. The last action of the workflow, `golden_check`, compares each result
with its golden record. It is a tool, and it is the only action that reads the file: no
prompt sees it.

## The past incidents

`knowledge/past_incidents.jsonl` holds 60 other rows of the source: for each incident, the
3 rows most like it by their words, and 3 more rows of each service. Rows that a template
wrote (for example "The issue is related to ...") are left out, and so is any row with
the same ticket as an incident. Two incidents have a near copy in the past incidents
(INC-01198 and INC-00619); the others have only partial matches, so a good plan step
often says that no past incident fits.
