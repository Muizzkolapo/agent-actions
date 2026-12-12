"""Build the product_listing_enrichment products and their golden records from a public dataset.

The source is the Shopify product catalogue of NVIDIA (Apache-2.0): 8,000 products from
Shopify shops, each with a title, a description, 8 or 9 candidate categories of the
Shopify product taxonomy, and the ground truth brand and category.
https://huggingface.co/datasets/nvidia/Shopify-product-catalogue-8k

A person picked the 12 rows in PICKS from the first file of the source: English products
whose brand label is in the title or the description, from 10 top-level categories, with
a golden category that fits the product. The golden record is the label of the source.

Download the first file at the pinned revision, convert it to JSON (with no images), then
run this script from the project root:

    curl -L -o train0.parquet \
      https://huggingface.co/datasets/nvidia/Shopify-product-catalogue-8k/resolve/2bc8c6c4b6ebd27b880b0cba519cb45d09867045/data/train-00000-of-00004.parquet
    uv run --no-project --with pyarrow python -c "import json, pyarrow.parquet as pq; \
      json.dump(pq.read_table('train0.parquet', columns=['product_title', \
      'product_description', 'potential_product_categories', 'ground_truth_brand', \
      'ground_truth_category']).to_pylist(), open('train0.json', 'w'))"
    python data/build_products.py train0.parquet train0.json

It writes agent_workflow/product_listing_enrichment/agent_io/staging/products.json and
seed_data/golden_products.json.
"""

import hashlib
import json
import sys
from pathlib import Path

SOURCE_SHA256 = "1276ce445d54bb80b4facfc0a9beefe93f35dd5dc6000232c397d7264a51c153"

# The rows of the first file of the source.
PICKS = [690, 1504, 1605, 1540, 1378, 874, 1158, 1229, 1410, 69, 254, 55]
# The name that the text gives, when the brand label of the source is longer.
BRAND_ALIASES = {1605: ["Delta"]}


def main(parquet: str, rows_json: str) -> None:
    if hashlib.sha256(Path(parquet).read_bytes()).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{parquet}: not the pinned revision of the source (sha256 differs)")
    rows = json.loads(Path(rows_json).read_text(encoding="utf-8"))

    products, golden = [], []
    for row in PICKS:
        source = rows[row]
        product_id = f"P-{row:04d}"
        products.append(
            {
                "product_id": product_id,
                "title": source["product_title"].strip(),
                "description": source["product_description"].strip(),
                "candidate_categories": source["potential_product_categories"],
            }
        )
        golden.append(
            {
                "product_id": product_id,
                "source_row": row,
                "brand": source["ground_truth_brand"],
                "category": source["ground_truth_category"],
                **({"brand_aliases": BRAND_ALIASES[row]} if row in BRAND_ALIASES else {}),
            }
        )

    Path("agent_workflow/product_listing_enrichment/agent_io/staging/products.json").write_text(
        json.dumps(products, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    Path("seed_data/golden_products.json").write_text(
        json.dumps(golden, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(products)} products and their golden records")  # noqa: T201


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python data/build_products.py <train0.parquet> <train0.json>")
    main(sys.argv[1], sys.argv[2])
