"""Build the review_analyzer reviews and their golden records from a public dataset.

The source is Amazon Reviews Polarity (Apache-2.0), the benchmark of Zhang, Zhao and
LeCun (2015), built from the Amazon reviews of McAuley and Leskovec (2013). Each review
has a title, a text and a label: 0 for 1 or 2 stars, 1 for 4 or 5 stars.
https://huggingface.co/datasets/fancyzhx/amazon_polarity

A person picked the 14 rows in PICKS (reviews of home electronics and appliances) and
labelled the problems that each one names, with the categories of
seed_data/review_policy.json. The sentiment comes from the label of the source.

Download the source at the pinned revision, convert it to JSON, then run this script
from the project root:

    curl -L -o test.parquet \
      https://huggingface.co/datasets/fancyzhx/amazon_polarity/resolve/9d9c45c18f8c3cf1b23a3c27917b60cbf28f3289/amazon_polarity/test-00000-of-00001.parquet
    uv run --no-project --with pyarrow python -c "import json, pyarrow.parquet as pq; \
      json.dump(pq.read_table('test.parquet').to_pylist(), open('test.json', 'w'))"
    python data/build_reviews.py test.parquet test.json

It writes agent_workflow/review_analyzer/agent_io/staging/reviews.json and
seed_data/golden_reviews.json.
"""

import hashlib
import json
import sys
from pathlib import Path

SOURCE_SHA256 = "65613cc6ec1ab30e19c4dcb8d8fa5612159d77bfa493704b4a9a9c167424992e"

# (row of the test split, the problems that the review names)
PICKS = [
    (315708, ["arrived_damaged", "build_or_durability"]),  # arrived broken, one died fast
    (378226, ["build_or_durability"]),  # a vacuum that stopped within a month
    (54061, ["arrived_damaged"]),  # a dented coffee maker that still works
    (188979, ["poor_performance"]),  # a toaster that toasts one side
    (344703, ["build_or_durability"]),  # a milk frother whose motor died
    (125337, ["not_as_described"]),  # a 450 mAh battery listed as 550 mAh
    (271451, ["comfort_or_ease_of_use"]),  # earbuds that hurt
    (386718, ["compatibility", "customer_support"]),  # a printer with no Vista driver
    (360575, ["poor_performance", "comfort_or_ease_of_use"]),  # clogs; filters need cleaning
    (378628, ["build_or_durability"]),  # positive: the stand is flimsy
    (290210, ["build_or_durability"]),  # positive: the ear tips come off
    (171756, ["comfort_or_ease_of_use"]),  # positive: the hose is cumbersome
    (355798, []),  # positive, no problem
    (297367, []),  # positive, no problem
]


def main(parquet: str, rows_json: str) -> None:
    if hashlib.sha256(Path(parquet).read_bytes()).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{parquet}: not the pinned revision of the source (sha256 differs)")
    rows = json.loads(Path(rows_json).read_text(encoding="utf-8"))

    reviews, golden = [], []
    for row, problems in PICKS:
        review_id = f"R-{row:06d}"
        source = rows[row]
        reviews.append(
            {"review_id": review_id, "title": source["title"], "text": source["content"]}
        )
        sentiment = "positive" if source["label"] == 1 else "negative"
        golden.append(
            {
                "review_id": review_id,
                "source_row": row,
                "sentiment": sentiment,
                "problems": problems,
                "needs_reply": sentiment == "negative" and bool(problems),
            }
        )

    Path("agent_workflow/review_analyzer/agent_io/staging/reviews.json").write_text(
        _rows(reviews), encoding="utf-8"
    )
    Path("seed_data/golden_reviews.json").write_text(_rows(golden), encoding="utf-8")
    print(f"wrote {len(reviews)} reviews and their golden records")  # noqa: T201


def _rows(items: list[dict]) -> str:
    # One record on each line, so a diff shows the record that changed.
    return (
        "[\n" + ",\n".join("  " + json.dumps(item, ensure_ascii=False) for item in items) + "\n]\n"
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python data/build_reviews.py <test.parquet> <test.json>")
    main(sys.argv[1], sys.argv[2])
