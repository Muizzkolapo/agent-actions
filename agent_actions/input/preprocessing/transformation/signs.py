"""Signs that a reader sees as one and a text holds as several characters.

A family emoji is three emojis and two joiners, a flag is two letters, and `é` can be an
`e` and an accent.
"""

import re

_JOINER = "\u200d"
# Accents, the choice of a colour picture, the frame of a key, skin tones, letters of a flag.
_PARTS = "\u0300-\u036f\ufe00-\ufe0f\u20e3\U0001f3fb-\U0001f3ff\U000e0020-\U000e007f"
_FLAG_LETTER = "[\U0001f1e6-\U0001f1ff]"
JOINED = rf"{_FLAG_LETTER}{{2}}|[^\s{_JOINER}{_PARTS}](?:[{_PARTS}]|{_JOINER}\S?)+"
# After what is no joined sign: the next character does not belong to it.
ALONE = rf"(?![{_JOINER}{_PARTS}])"
_JOINED = re.compile(JOINED)


def inside_signs(text: str) -> set[int]:
    """The positions of *text* where a cut would part a sign."""
    return {at for sign in _JOINED.finditer(text) for at in range(sign.start() + 1, sign.end())}
