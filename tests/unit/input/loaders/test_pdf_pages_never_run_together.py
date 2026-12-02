"""The text of a PDF keeps a break between its pages on every supported pypdf."""

from __future__ import annotations

import pytest

from agent_actions.input.loaders.file_reader import FileReader
from agent_actions.knowledge.chunks import _text


def _page_stream(lines: list[str], move_after_last: bool) -> str:
    shows = [f"({line}) Tj" for line in lines]
    body = " 0 -16 Td ".join(shows) + (" 0 -16 Td" if move_after_last else "")
    return f"BT /F1 12 Tf 72 720 Td {body} ET"


def _pdf(pages: list[str]) -> bytes:
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, stream in enumerate(pages):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R"
            " /Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return out


@pytest.fixture(params=[True, False], ids=["page_ends_with_a_line_move", "page_ends_on_text"])
def invoice(request, tmp_path):
    path = tmp_path / "invoice.pdf"
    path.write_bytes(
        _pdf(
            [
                _page_stream(["Invoice total 42 GBP", "Due 2026-12-31"], request.param),
                _page_stream([], False),
                _page_stream(["Page two refund policy"], False),
            ]
        )
    )
    return path


def test_a_staged_pdf_keeps_one_line_break_between_pages(invoice):
    assert FileReader(str(invoice)).read() == (
        "Invoice total 42 GBP\nDue 2026-12-31\nPage two refund policy"
    )


def test_a_knowledge_base_pdf_keeps_a_blank_line_between_pages(invoice):
    text = _text(invoice.read_bytes(), ".pdf", "kb", "invoice.pdf")

    assert text == "Invoice total 42 GBP\nDue 2026-12-31\n\nPage two refund policy"
