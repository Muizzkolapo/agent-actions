"""Build the book_catalog_enrichment books, their catalog and their golden records.

The source is the Open Library data (CC0 1.0), as a Parquet copy of the official dumps:
https://huggingface.co/datasets/open-index/open-library
Each work record can have a description, subjects and the Library of Congress
classification (LCC) that a library gave the book.

A person picked the 12 works in PICKS from the first file of the works table: English
descriptions of 12 different LCC classes. The golden record of a book is the main class
of its first LCC number: the letter that the library gave. The catalog that the
workflow searches holds, for each pick, the 4 other works of the same file that share the
most subject words with it.

Download the first file at the pinned revision, then run this script from the project
root:

    curl -L -o works0.parquet \
      https://huggingface.co/datasets/open-index/open-library/resolve/099e7bd96f132dc57d4c94a7d7ba416868e7d4d9/data/works/works-00000.parquet
    uv run --no-project --with pyarrow python data/build_books.py works0.parquet

It writes agent_workflow/book_catalog_enrichment/agent_io/staging/books.json,
seed_data/catalog.json and seed_data/golden_books.json.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

import pyarrow.parquet as pq

SOURCE_SHA256 = "f10cb079993f741d79e68999419239f2b1390f35435c930c70944d9d773f0cdd"

PICKS = [
    "OL14854768W",  # a novel
    "OL1882892W",  # poems
    "OL3517692W",  # astronomy
    "OL13855891W",  # pollution and health
    "OL2646004W",  # a singer
    "OL2010717W",  # the Civil War on the Gulf coast
    "OL13770215W",  # a judge
    "OL3263527W",  # an etcher
    "OL12350361W",  # two photographers
    "OL1422794W",  # a ship
    "OL23686W",  # book design
    "OL3285299W",  # the history of underwear
]
CATALOG_PER_BOOK = 4
ENGLISH = re.compile(r"\b(the|and|with|of|this|his|her|is|a)\b", re.IGNORECASE)


def _list(value: str | None) -> list[str]:
    return json.loads(value) if value else []


def _words(subjects: list[str]) -> set[str]:
    return {w for s in subjects for w in re.findall(r"[a-z]{4,}", s.lower())}


def _usable(row: dict) -> bool:
    text = row["description"] or ""
    return (
        250 < len(text) < 1500
        and sum(c.isascii() for c in text) / len(text) >= 0.98
        and len(ENGLISH.findall(text)) >= 12
        and "http" not in text
        and bool(_list(row["subjects"]))
        and bool(_list(row["lc_classifications"]))
    )


def main(parquet: str) -> None:
    if hashlib.sha256(Path(parquet).read_bytes()).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{parquet}: not the pinned revision of the source (sha256 differs)")
    columns = ["key", "title", "subtitle", "description", "subjects", "lc_classifications"]
    rows = [r for r in pq.read_table(parquet, columns=columns).to_pylist() if _usable(r)]
    by_id = {r["key"].rsplit("/", 1)[-1]: r for r in rows}

    books, golden, catalog_ids = [], [], []
    for work_id in PICKS:
        row = by_id[work_id]
        title = row["title"] + (f": {row['subtitle']}" if row["subtitle"] else "")
        books.append(
            {"book_id": work_id, "title": title, "description": row["description"].strip()}
        )
        lcc = _list(row["lc_classifications"])[0].strip()
        golden.append({"book_id": work_id, "lcc_class": lcc[0], "lcc_number": lcc})

        words = _words(_list(row["subjects"]))
        near = sorted(
            (r for key, r in by_id.items() if key not in PICKS),
            key=lambda r: (-len(words & _words(_list(r["subjects"]))), r["key"]),
        )
        for other in near[:CATALOG_PER_BOOK]:
            other_id = other["key"].rsplit("/", 1)[-1]
            if other_id not in catalog_ids:
                catalog_ids.append(other_id)

    catalog = [
        {
            "work_id": work_id,
            "title": by_id[work_id]["title"],
            "lcc_class": _list(by_id[work_id]["lc_classifications"])[0].strip()[0],
            "subjects": _list(by_id[work_id]["subjects"])[:8],
        }
        for work_id in sorted(catalog_ids)
    ]

    def write(path: str, data: list) -> None:
        Path(path).write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    write("agent_workflow/book_catalog_enrichment/agent_io/staging/books.json", books)
    write("seed_data/golden_books.json", golden)
    write("seed_data/catalog.json", catalog)
    print(f"wrote {len(books)} books, {len(catalog)} catalog works and the golden records")  # noqa: T201


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python data/build_books.py <works0.parquet>")
    main(sys.argv[1])
