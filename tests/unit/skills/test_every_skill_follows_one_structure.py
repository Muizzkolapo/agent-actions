r"""Every bundled skill has one structure, and every file and docs page it names exists.

An assistant moves between the bundled skills. Each had its own layout: one listed its
files mid-page, two named their related skills only in passing, and a pointer to the
docs could name a page that had moved. The standard, in order:

    frontmatter (name, description with "Triggers on")
    # Title, then the purpose
    ## Rules (numbered)
    ... the skill's own sections ...
    ## Gotchas
    ## References    (every file under references/ and scripts/)
    ## Docs          (`docs: \`<page>\`` pointers)
    ## Related skills (every other bundled skill)
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "agent_actions" / "skills"
DOCS = ROOT / "docs.agent-actions" / "docs"
NAMES = sorted(p.name for p in SKILLS.iterdir() if (p / "SKILL.md").is_file())
CLOSING = ["## Gotchas", "## References", "## Docs", "## Related skills"]
DOCS_POINTER = re.compile(r"docs: `([^`]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)")


def _skill(name: str) -> tuple[dict, str]:
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    _, front, body = text.split("---\n", 2)
    return yaml.safe_load(front), body


def _sections(body: str) -> list[str]:
    in_code = False
    found = []
    for line in body.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and line.startswith("## "):
            found.append(line.strip())
    return found


def _section(body: str, heading: str) -> str:
    start = body.index(heading + "\n") + len(heading) + 1
    following = [body.find("\n## ", start)]
    end = min(i for i in following if i != -1) if following[0] != -1 else len(body)
    return body[start:end]


def test_five_skills_ship():
    assert NAMES == [
        "agac-agent-skills",
        "agac-blind-verification",
        "agac-expectations",
        "agac-operations",
        "agac-workflow-design",
    ]


@pytest.mark.parametrize("name", NAMES)
def test_the_frontmatter_names_the_skill_and_its_triggers(name):
    front, body = _skill(name)

    assert set(front) == {"name", "description"}
    assert front["name"] == name
    assert "Triggers on" in front["description"]
    assert body.lstrip().startswith("# ")


@pytest.mark.parametrize("name", NAMES)
def test_the_sections_follow_the_standard_order(name):
    sections = _sections(_skill(name)[1])

    assert "## Rules" in sections
    assert sections[-len(CLOSING) :] == CLOSING
    assert sections.index("## Rules") < sections.index("## Gotchas")
    assert sections.count("## Rules") == 1


@pytest.mark.parametrize("name", NAMES)
def test_the_rules_are_a_numbered_list(name):
    rules = _section(_skill(name)[1], "## Rules")

    assert re.search(r"^1\. ", rules, re.M)


@pytest.mark.parametrize("name", NAMES)
def test_references_lists_every_file_the_skill_ships_and_no_other(name):
    listed = set(
        re.findall(
            r"`((?:references|scripts)/[\w.-]+)`", _section(_skill(name)[1], "## References")
        )
    )
    shipped = {
        str(p.relative_to(SKILLS / name))
        for folder in ("references", "scripts")
        for p in (SKILLS / name / folder).glob("*")
        if p.is_file() and p.suffix in {".md", ".py"}
    }

    assert listed == shipped


@pytest.mark.parametrize("name", NAMES)
def test_related_skills_names_every_other_skill(name):
    related = _section(_skill(name)[1], "## Related skills")

    assert {other for other in NAMES if f"`{other}`" in related} == set(NAMES) - {name}


def _docs_page(pointer: str) -> Path | None:
    page = pointer.split("#", 1)[0].strip("/")
    for candidate in (DOCS / f"{page}.md", DOCS / page / "index.md"):
        if candidate.is_file():
            return candidate
    return None


SKILL_FILES = sorted(p for p in SKILLS.glob("*/**/*.md"))


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: str(p.relative_to(SKILLS)))
def test_every_docs_pointer_names_a_page_that_exists(path):
    pointers = DOCS_POINTER.findall(path.read_text(encoding="utf-8"))

    assert [p for p in pointers if _docs_page(p) is None] == []


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: str(p.relative_to(SKILLS)))
def test_every_relative_link_names_a_file_that_exists(path):
    links = [
        target.split("#", 1)[0]
        for target in LINK.findall(path.read_text(encoding="utf-8"))
        if not target.startswith(("http://", "https://", "#"))
    ]

    assert [t for t in links if t and not (path.parent / t).exists()] == []


@pytest.mark.parametrize("name", NAMES)
def test_the_docs_section_points_at_the_docs(name):
    docs = _section(_skill(name)[1], "## Docs")

    assert DOCS_POINTER.search(docs)
