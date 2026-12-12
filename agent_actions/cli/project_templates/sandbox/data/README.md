# The support_desk data

This folder tells where the tickets and the help articles of `support_desk` come from, and
tells how the golden record of each ticket was set.

## The tickets

`agent_workflow/support_desk/agent_io/staging/tickets.json` holds 14 tickets:

1. 12 tickets come word for word from
   [Support-Ticket-Router-12K-Cleaned](https://huggingface.co/datasets/cngchis/Support-Ticket-Router-12K-Cleaned)
   (Apache-2.0), revision `9ead84d6777385b987b5a78c83f62333857eb7b0`. That set holds 11,693
   SaaS support messages that a model wrote, each with one of six labels: `billing`,
   `technical`, `api`, `upgrade`, `cancellation` and `complaint`. They are not messages from
   real customers.
2. 2 spam tickets are invented, because the source has no spam.

A person picked two tickets for each label. The ticket id holds the row of the source, so
`T-00888` is row 888. `build_tickets.py` builds the file again from the source and checks
the source by its sha256.

## The golden records

`seed_data/golden_tickets.json` gives each ticket the answer that the workflow should
reach:

| Field | Meaning | Set by |
|---|---|---|
| `category` | The label of the source row | the source |
| `team` | The team that handles the category: billing and cancellation go to `billing`, technical and api go to `engineering`, the others go to `support` | a rule in `build_tickets.py` |
| `spam` | The ticket is spam | a person |
| `answered_by` | The help article that answers the ticket, or `null` when no article does | a person |

The last action of the workflow, `golden_check`, compares the result of each ticket with
its golden record. It is a tool, and it is the only action that reads the file: no prompt
sees it, so the golden records cannot leak into an answer. Its rows go to the table
`golden` in `output/support_desk.db`, and `report.py` writes them to `output/eval.md`.

Two tickets have no article on purpose: `T-02393` (calendar sync) and `T-09447` (a complaint
with no question). A good reply to them says that it does not know, and cites nothing.

## The help articles

The articles in `knowledge/help_center/` are invented for a made-up SaaS product. They do
not describe a real service. Each `##` section is one search result, with the id
`knowledge/help_center/<file>.md#<n>`.

The keyword search finds the labelled article in its top 2 for each of the 10 tickets that
have one, and finds nothing for the 2 tickets that have none. The search reads words, not
meaning: two articles use the words of their tickets ("stop the charge for next month",
"no one addressed your concerns") so that the search finds them.
