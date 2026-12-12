# output

What a run of book_catalog_enrichment writes here:

| File | Written by | Contents |
|---|---|---|
| `book_catalog_enrichment.db` | the `outputs:` block of the workflow | the table `entries` (one row per book, from `assemble_entry`) and the table `golden` (from `golden_check`) |
| `entries.csv` | `agent_workflow/book_catalog_enrichment/report.py` | one row per book: class, quote, topics, note, similar books, status, reasons, approval, and three empty columns for the person who decides |
| `eval.md` | `report.py` | each book against the class that a library gave it |

This folder ships with the project, because SQLite does not create the folder of its
database file.
