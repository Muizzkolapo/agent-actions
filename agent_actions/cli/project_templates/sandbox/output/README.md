# output

What a run of support_desk writes here:

| File | Written by | Contents |
|---|---|---|
| `support_desk.db` | the `outputs:` block of the workflow | the table `decisions`: one row per ticket, from `decide` |
| `decisions.csv` | `agent_workflow/support_desk/report.py` | one row per ticket: status, reasons, team, reply, citation, approval, tags, and three empty columns for the person who decides |
| `summary.md` | `report.py` | the counts by status and team |
| `eval.md` | `report.py` | each ticket against its golden record |

This folder ships with the project, because SQLite does not create the folder of its
database file.
