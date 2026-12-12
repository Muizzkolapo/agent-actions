# The review_analyzer data

This folder tells where the reviews of `review_analyzer` come from, and tells how the
golden record of each review was set.

## The source

[Amazon Reviews Polarity](https://huggingface.co/datasets/fancyzhx/amazon_polarity)
(Apache-2.0), revision `9d9c45c18f8c3cf1b23a3c27917b60cbf28f3289`, file
`amazon_polarity/test-00000-of-00001.parquet`. It is the benchmark of Zhang, Zhao and
LeCun (2015), built from the Amazon reviews of McAuley and Leskovec (2013). Each of its
400,000 test rows has a title, a text and a label: 0 for a review of 1 or 2 stars, 1 for
4 or 5 stars.

`build_reviews.py` builds every file again from the source, and checks the source by its
sha256. Its docstring gives the commands.

## The reviews

`agent_workflow/review_analyzer/agent_io/staging/reviews.json` holds 14 reviews. A person
picked them from the reviews of home electronics and appliances: 9 negative, 3 positive
with a problem, and 2 positive with no problem. The review id holds the row of the
source, so `R-315708` is row 315708. Each review keeps its title and text; the workflow
never sees the label.

## The golden records

`seed_data/golden_reviews.json` gives each review the answer that the workflow should
reach:

| Field | Meaning | Set by |
|---|---|---|
| `sentiment` | `negative` (label 0) or `positive` (label 1) | the source |
| `problems` | The problem categories that the review states, names of `review_policy.json` | a person |
| `needs_reply` | The review is negative and states a problem | the policy |

The problem labels are judgment. Some are open to debate, for example R-378226 (a vacuum
that "does not even turn on" after less than a month): it is labelled
`build_or_durability`, not `arrived_damaged`, because it worked at first. R-054061 is
labelled negative by the source, but its text is mild: "It still makes pretty good
coffee!" The last action of the workflow, `golden_check`, compares each result with its
golden record. It is a tool, and it is the only action that reads the file: no prompt
sees it.
