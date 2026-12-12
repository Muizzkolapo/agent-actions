# Output

A real run (`agac run -w support_resolution --wait`) writes `support_resolution.db` here,
with two tables:

1. `triage`: one row per ticket, from `format_output`: the type, the severity, the area,
   the team, the team of the routing rules, the status, the reasons, the summary and the
   reply.
2. `golden`: one row per ticket, from `golden_check`: the four golden values, the count of
   fields that match the golden record, and each difference.

`python agent_workflow/support_resolution/report.py` then writes:

1. `triage.csv`: one row per ticket, with the HITL verdict and three empty columns for the
   person who decides.
2. `eval.md`: each ticket against its golden record, and the match rate of each field.

A sandbox run writes no tables. Run `report.py --sandbox` to read it.
