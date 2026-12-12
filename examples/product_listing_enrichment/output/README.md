# output

What a run of product_listing_enrichment writes here:

| File | Written by | Contents |
|---|---|---|
| `product_listing_enrichment.db` | the `outputs:` block of the workflow | the table `listings` (one row per product, from `format_listing`) and the table `golden` (from `golden_check`) |
| `listings.csv` | `agent_workflow/product_listing_enrichment/report.py` | one row per product: brand, category, title, bullets, status, reasons, approval, and three empty columns for the person who decides |
| `eval.md` | `report.py` | each product against the labels of the source, with the brand and category matches |

This folder ships with the project, because SQLite does not create the folder of its
database file.
