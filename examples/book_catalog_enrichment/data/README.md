# The book_catalog_enrichment data

This folder tells where the books of `book_catalog_enrichment` come from, and where their
golden records come from.

## The source

The [Open Library](https://openlibrary.org/developers/dumps) data (CC0 1.0), as a Parquet
copy of the official dumps: [open-index/open-library](https://huggingface.co/datasets/open-index/open-library),
revision `099e7bd96f132dc57d4c94a7d7ba416868e7d4d9`, file `data/works/works-00000.parquet`.
A work record can have a description, subjects and the Library of Congress
Classification (LCC) number that a library gave the book.

`build_books.py` builds every file again from the source, and checks the source by its
sha256. Its docstring gives the commands.

## The books

`agent_workflow/book_catalog_enrichment/agent_io/staging/books.json` holds 12 works. A
person picked works with an English description of 250 to 1,500 characters, from 12
different LCC classes. Each book keeps its title (with the subtitle) and its description
as the source gives them.

## The catalog

`seed_data/catalog.json` holds 46 other works of the same file, with their title, their
LCC class and up to 8 subjects. For each of the 12 books, `build_books.py` takes the 4
works that share the most subject words with it.

## The golden records

`seed_data/golden_books.json` gives each book the main class of its first LCC number: the
letter that the library gave. `lcc_number` keeps the full number, as a guide for a
person. The last tool, `golden_check`, compares each result with its golden record. It
is the only action that reads the file: no prompt sees it.
