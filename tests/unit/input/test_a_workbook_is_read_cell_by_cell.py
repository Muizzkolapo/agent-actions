"""Formulas, durations and column names of an Excel sheet."""

import datetime
import re
import zipfile
from pathlib import Path

import openpyxl
import pytest

from agent_actions.input.loaders.workbook import read_workbook


def _workbook(path: Path, *edits: tuple[str, str]) -> Path:
    book = openpyxl.Workbook()
    for line in (["id", "note"], [1, "x"], [2, '=IF(A3=2,"","x")']):
        book.active.append(line)
    whole = path / "whole.xlsx"
    book.save(whole)
    edited = path / "edited.xlsx"
    with zipfile.ZipFile(whole) as read, zipfile.ZipFile(edited, "w") as write:
        for name in read.namelist():
            text = read.read(name)
            if name.endswith("sheet1.xml"):
                for old, new in edits:
                    text, count = re.subn(old.encode(), new.encode(), text)
                    assert count == 1, old
            write.writestr(name, text)
    return edited


def test_a_formula_whose_result_is_an_empty_text_is_read(tmp_path):
    path = _workbook(tmp_path, ('<c r="B3"', '<c r="B3" t="str"'))
    assert [row["id"] for row in read_workbook(path)] == [1, 2]


@pytest.mark.parametrize("size", ["A1:B3", "A1:B2"])
def test_a_formula_without_a_result_is_refused_whatever_size_the_file_states(tmp_path, size):
    path = _workbook(tmp_path, ('ref="A1:B3"', f'ref="{size}"'))
    with pytest.raises(ValueError, match="line 3 has a formula"):
        read_workbook(path)


def _read(path: Path, *lines: list) -> list[dict]:
    book = openpyxl.Workbook()
    for line in lines:
        book.active.append(line)
    book.save(path / "sheet.xlsx")
    return read_workbook(path / "sheet.xlsx")


def test_a_negative_duration_keeps_its_value(tmp_path):
    minutes = [-90, -30, 90, 0]
    lines = [[n, datetime.timedelta(minutes=m)] for n, m in enumerate(minutes)]
    read = _read(tmp_path, ["id", "took"], *lines)
    assert [row["took"] for row in read] == ["-1:30:00", "-0:30:00", "1:30:00", "0:00:00"]


def test_each_column_that_holds_something_has_a_name_of_its_own(tmp_path):
    header = ["id", "note", "note", "note.1", None, None]
    read = _read(tmp_path, header, [1, "a", "b", "c", None, "d", "beside"])
    assert read == [
        {
            "id": 1,
            "note": "a",
            "note.2": "b",
            "note.1": "c",
            "Unnamed: 5": "d",
            "Unnamed: 6": "beside",
        }
    ]
