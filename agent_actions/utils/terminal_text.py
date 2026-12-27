"""Text of a record as a terminal may show it."""

_LINE_AND_TAB = "\n\t"
_PICTURES = {
    **{code: 0x2400 + code for code in range(0x20) if chr(code) not in _LINE_AND_TAB},
    0x7F: 0x2421,
    **dict.fromkeys(range(0x80, 0xA0), 0xFFFD),
}


def printable(text: str) -> str:
    """*text* with each control character as a symbol, so it moves no cursor and sends no code."""
    return text.translate(_PICTURES)


def printable_json(document: str) -> str:
    """*document*, a JSON text, with the control characters that JSON lets stand written as
    escapes: a parser reads the same values."""
    return document.translate({code: f"\\u{code:04x}" for code in range(0x7F, 0xA0)})
