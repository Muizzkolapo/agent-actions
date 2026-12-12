"""The docs and the example projects teach agent-actions, not one user's domain.

The same words the bundled skills refuse (``test_bundled_skills_stay_domain_neutral``)
make a docs page or an example read as if agent-actions served only assessment
generation. Book data that names a real subject category is not such a use.
"""

import re
from pathlib import Path

import pytest

from tests.unit.skills.test_bundled_skills_stay_domain_neutral import _PATTERN

# Words of the same domain that the docs used beyond the skills' list.
_MORE = re.compile(r"\b(?:syllabus|multiple[- ]choice|thinkific)\b", re.IGNORECASE)

_REPO = Path(__file__).resolve().parents[3]
_SUFFIXES = {".md", ".mdx", ".py", ".yml", ".yaml", ".json"}
# Real records of the book catalog example: subject categories, titles and descriptions
# of books.
_BOOKS = _REPO / "examples" / "book_catalog_enrichment"
_DATA = (_BOOKS / "agent_workflow", _BOOKS / "seed_data")
_PAGES = sorted(
    path
    for root in (_REPO / "docs.agent-actions" / "docs", _REPO / "examples")
    for path in root.rglob("*")
    if path.is_file()
    and path.suffix in _SUFFIXES
    and not any(path.is_relative_to(data) for data in _DATA)
    and "node_modules" not in path.parts
)


def test_there_are_pages():
    assert _PAGES


@pytest.mark.parametrize("page", _PAGES, ids=lambda p: str(p.relative_to(_REPO)))
def test_page_uses_no_domain_words(page: Path):
    found = [
        f"{page.relative_to(_REPO)}:{number}: {match.group(0)!r}"
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), start=1)
        for pattern in (_PATTERN, _MORE)
        for match in pattern.finditer(line)
    ]
    assert not found, "Domain words in a docs page or an example:\n" + "\n".join(found)


def test_the_extra_words_are_found():
    assert _MORE.search("read the Syllabus")
    assert _MORE.search("a multiple-choice item")
    assert not _MORE.search("multiple choices of vendor")
