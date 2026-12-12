# The support_resolution data

This folder tells where the tickets come from, and how the golden record of each ticket
was set.

## The tickets

`agent_workflow/support_resolution/agent_io/staging/tickets.json` holds 12 tickets from
[IT-helpdesk-synthetic-tickets](https://huggingface.co/datasets/Console-AI/IT-helpdesk-synthetic-tickets)
(MIT), revision `165693849d955c6da4c00bc8be8e541afec0514e`. That set holds 500 help-desk
tickets that a model wrote, each with a priority and a category. They are not messages
from real people, and the email addresses in them are invented.

A person picked three tickets for each priority (Urgent, High, Medium, Low). The ticket id
holds the row of the source, so `T-057` is row 57. `labels` is the category of the
source in lower case. The requester email of the source is left out.

`build_tickets.py` builds both files again from the source and checks the source by its
sha256. Run it from the example folder:

```bash
curl -L -o tickets.csv \
  https://huggingface.co/datasets/Console-AI/IT-helpdesk-synthetic-tickets/resolve/165693849d955c6da4c00bc8be8e541afec0514e/tickets.csv
python data/build_tickets.py tickets.csv
```

## The golden records

`agent_workflow/support_resolution/seed_data/golden_tickets.json` gives each ticket the
answer that the workflow should reach:

| Field | Set by |
|---|---|
| `severity` | the source: Urgent is critical, High is high, Medium is medium, Low is low |
| `issue_type` | a person, from the ticket text |
| `product_area` | a person, from the ticket text |
| `assigned_team` | the routing rules, applied to the three fields above (`route_team`) |

`golden_check` is the only action that reads the file. No prompt sees it, so the golden
records cannot leak into an answer.

The source priority is the priority that the ticket carries, and it is not always what the
severity rubric of `assess_severity` gives. For example, T-249 (a broken MFA token for one
person) is Urgent in the source. A difference on `severity` can be a weak answer or a
debatable label: read both.
