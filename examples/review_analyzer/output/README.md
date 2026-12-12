# output

What a run of review_analyzer writes here:

| File | Written by | Contents |
|---|---|---|
| `review_analyzer.db` | the `outputs:` block of the workflow | the table `reviews` (one row per review, from `format_review_output`), the table `problems` (one row per problem category, from `count_problems`) and the table `golden` (from `golden_check`) |
| `reviews.csv` | `agent_workflow/review_analyzer/report.py` | one row per review: sentiment, problems, status, reasons, the reply, approval, and three empty columns for the person who decides |
| `eval.md` | `report.py` | each review against its golden record, with the replies that are ready while a field differs and the reviews that got no reply |

This folder ships with the project, because SQLite does not create the folder of its
database file.
