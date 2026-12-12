# output

What a run of incident_triage writes here:

| File | Written by | Contents |
|---|---|---|
| `incident_triage.db` | the `outputs:` block of the workflow | the table `triage` (one row per incident, from `format_triage_output`) and the table `golden` (from `golden_check`) |
| `triage.csv` | `agent_workflow/incident_triage/report.py` | one row per incident: severity, teams, status, reasons, first steps, approval, and three empty columns for the person who decides |
| `eval.md` | `report.py` | each incident against its golden record, with the wrong pages and the missed pages |

This folder ships with the project, because SQLite does not create the folder of its
database file.
