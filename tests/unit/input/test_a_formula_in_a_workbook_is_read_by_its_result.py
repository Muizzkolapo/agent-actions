"""An empty text is a result of a formula. No result is refused, wherever the cell stands."""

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
