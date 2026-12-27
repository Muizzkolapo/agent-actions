"""The rows of an Excel workbook, each cell as the workbook holds it.

Text stays text (``00123``, ``NULL``, ``1E5``), a cell with nothing in it is None, a date is
its ISO form, and a row with nothing in it is no record. pandas guesses instead: it read the
text ``00123`` as 123 and ``NULL`` as NaN.
"""

import datetime
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.cell.read_only import EMPTY_CELL
from openpyxl.styles.numbers import is_datetime

from agent_actions.input.loaders.table_rows import records


def _value(cell: Any) -> Any:
    value = cell.value
    if isinstance(value, datetime.datetime) and is_datetime(cell.number_format) == "date":
        value = value.date()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        total = round(value.total_seconds())
        minutes, seconds = divmod(abs(total), 60)
        return f"{'-' if total < 0 else ''}{minutes // 60}:{minutes % 60:02}:{seconds:02}"
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**63:
        return int(value)
    return value


def _lines(sheet: Any, written_empty: set[int]) -> Iterator[tuple[int, list[Any]]]:
    """Each line of *sheet* that holds something, with its number.

    *written_empty* gets the lines with a cell that is written and holds nothing.
    """
    # The size that a file states can be wrong, and the rows past it would be lost.
    sheet.reset_dimensions()
    for number, cells in enumerate(sheet.iter_rows(), 1):
        if any(cell.value is None and cell is not EMPTY_CELL for cell in cells):
            written_empty.add(number)
        values = [_value(cell) for cell in cells]
        while values and values[-1] in (None, ""):
            values.pop()
        if values:
            yield number, values


def _column_names(header: list[Any], rows: list[tuple[int, list[Any]]]) -> list[str]:
    """A name for each column that holds something, as pandas gave: ``note``, ``note.1``, and
    ``Unnamed: 2`` for one that the header does not name, counted from 0."""
    width = max([len(header), *(len(cells) for _, cells in rows)])
    names = ["" if name is None else str(name) for name in header]
    names += [""] * (width - len(names))
    for i, name in enumerate(names):
        if not name and any(i < len(cells) and cells[i] not in (None, "") for _, cells in rows):
            names[i] = f"Unnamed: {i}"
    taken = set(names)
    seen: set[str] = set()
    for i, name in enumerate(names):
        if name and name in seen:
            number = 1
            while f"{name}.{number}" in taken:
                number += 1
            names[i] = f"{name}.{number}"
            taken.add(names[i])
        seen.add(name)
    return names


def _refuse_a_formula_without_a_result(path: str | Path, written_empty: set[int]) -> None:
    """A program that writes formulas and does not count them leaves empty cells."""
    book = openpyxl.load_workbook(path, read_only=True)
    results = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = [one.worksheets[0] for one in (book, results)]
        for sheet in sheets:
            sheet.reset_dimensions()
        lines = zip(*(sheet.iter_rows() for sheet in sheets), strict=False)
        for line, (written, held) in enumerate(lines, 1):
            if line in written_empty and any(
                # A result of the type `str` with no value is an empty text.
                cell.data_type == "f" and result.value is None and result.data_type != "str"
                for cell, result in zip(written, held, strict=False)
            ):
                raise ValueError(
                    f"line {line} has a formula and the file does not hold its result: "
                    "open the file in a spreadsheet program and save it"
                )
    finally:
        book.close()
        results.close()


def read_workbook(path: str | Path) -> list[dict[str, Any]]:
    """The records of the first sheet; its first line that holds something names the fields."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    written_empty: set[int] = set()
    try:
        lines = _lines(book.worksheets[0], written_empty) if book.worksheets else iter(())
        _, header = next(lines, (0, []))
        held = list(lines)
        rows = records(_column_names(header, held), held)
    finally:
        book.close()
    if written_empty:
        _refuse_a_formula_without_a_result(path, written_empty)
    return rows


def sheets_with_rows(path: str | Path) -> list[str]:
    """The sheets after the first that hold a line under their header."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return [
            str(sheet.title)
            for sheet in book.worksheets[1:]
            if len(list(islice(_lines(sheet, set()), 2))) == 2
        ]
    finally:
        book.close()
