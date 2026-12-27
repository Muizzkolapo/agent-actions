"""Rows of a table file (CSV, TSV, Excel) as records, one field per named column.

What a record cannot hold is refused by line: two columns of one name, or a cell under no
column. Read by ``csv.DictReader``, the first of two such cells was lost. A workbook gives
each such column a name first (``workbook._column_names``).
"""

import csv
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any, TextIO

# The csv module stops at 128 KiB a cell; a document in one cell is longer.
csv.field_size_limit(2**31 - 1)


def _is_empty(cell: Any) -> bool:
    return cell is None or cell == ""


def records(header: Sequence[str], rows: Iterable[tuple[int, Sequence[Any]]]) -> list[dict]:
    """*rows*, each with the line it is on, as records under *header*.

    A column with no name and no text is no field: a spreadsheet writes such columns at the
    end of its lines. A row shorter than the header holds None in the columns it lacks.
    """
    twice = [name for name, times in Counter(header).items() if name and times > 1]
    if twice:
        raise ValueError(
            f"the header names {len([n for n in header if n == twice[0]])} columns "
            f"{twice[0]!r}: give each column a name of its own"
        )
    unnamed = [i for i, name in enumerate(header) if not name]
    kept = []
    used: dict[int, int] = {}
    for line, cells in rows:
        if any(not _is_empty(cell) for cell in cells[len(header) :]):
            raise ValueError(
                f"line {line} has {len(cells)} cells and the header names {len(header)} columns"
            )
        for i in unnamed:
            if i < len(cells) and not _is_empty(cells[i]):
                used.setdefault(i, line)
        kept.append(cells)
    if len(used) > 1:
        columns = " and ".join(str(i + 1) for i in sorted(used))
        raise ValueError(f"columns {columns} hold text and have no name in the header")
    fields = [(i, name) for i, name in enumerate(header) if name or i in used]
    return [{name: cells[i] if i < len(cells) else None for i, name in fields} for cells in kept]


def read_delimited(handle: TextIO, delimiter: str) -> list[dict[str, Any]]:
    """The records of a CSV or TSV file opened with ``newline=""``."""
    # strict: a quote that nothing closes would make one cell of all the rows after it.
    reader = csv.reader(handle, delimiter=delimiter, strict=True)
    rows: list[tuple[int, list[str]]] = []
    line = 1
    try:
        for cells in reader:
            if cells:
                rows.append((line, cells))
            line = reader.line_num + 1
    except csv.Error as error:
        if "unexpected end of data" in str(error):
            raise csv.Error(f"line {line}: a quote opens a cell and no quote closes it") from error
        if "expected after" in str(error):
            raise csv.Error(
                f"line {line}: text follows the closing quote of a cell; "
                "write a quote inside a quoted cell twice"
            ) from error
        raise csv.Error(f"line {line}: {error}") from error
    if not rows:
        return []
    return records(rows[0][1], rows[1:])
