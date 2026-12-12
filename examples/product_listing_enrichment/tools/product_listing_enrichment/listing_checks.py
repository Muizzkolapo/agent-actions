"""The tools of product_listing_enrichment: plain Python, no network, no model.

check_facts keeps each fact that the product text states. check_listing checks the
listing against the text. format_listing sets the status. golden_check compares each
listing with its golden record.
"""

import re
from typing import Any

from agent_actions import udf_tool

# A number that stands alone: the digits of a code such as "i5" or "G7" are not counted.
NUMBER = re.compile(r"(?<![A-Za-z\d.,])\d+(?:[.,]\d+)*")


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("”", '"').replace("“", '"')
    return re.sub(r"\s+", " ", text).strip()


def _number(text: str) -> str:
    # "1,000" and "1000" are the same number; "2,5" and "2.5" are too.
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        return text.replace(",", "")
    return text.replace(",", ".")


def _key(text: str) -> str:
    # Only the letters and digits: "BULK BUYS" and "Bulk-Buys" are the same brand.
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _contains(text: str, phrase: str) -> bool:
    # Whole words only: the value "red" is not in "covered", and "5" is not in "1135".
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


def _text(source: dict[str, Any]) -> str:
    return _flat(f"{source.get('title') or ''} {source.get('description') or ''}")


@udf_tool()
def check_facts(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the brand and each attribute only when the text states them; map the category.

    The model gives the number of the category on the candidate list of the product.
    """
    source = data.get("source") or {}
    facts = data.get("extract_listing_facts") or {}
    text = _text(source)
    problems = []

    brand = str(facts.get("brand") or "").strip()
    if not _contains(text, _flat(brand)):
        problems.append(f"the brand is not in the text: {brand or 'none'}")
        brand = ""

    candidates = list(source.get("candidate_categories") or [])
    number = facts.get("category_number")
    category = ""
    if isinstance(number, int) and 1 <= number <= len(candidates):
        category = str(candidates[number - 1])
    else:
        problems.append(f"no candidate category has the number {number}")

    attributes = []
    for item in facts.get("attributes") or []:
        name = str((item or {}).get("name") or "").strip()
        value = str((item or {}).get("value") or "").strip()
        if _contains(text, _flat(value)):
            attributes.append({"name": name, "value": value})
        else:
            problems.append(f"the value of {name or 'an attribute'} is not in the text: {value}")
    return {"brand": brand, "category": category, "attributes": attributes, "problems": problems}


@udf_tool()
def check_listing(data: dict[str, Any]) -> dict[str, Any]:
    """The title must have the brand, and each number of the listing must be in the text."""
    source = data.get("source") or {}
    brand = str((data.get("check_facts") or {}).get("brand") or "")
    listing = data.get("write_listing") or {}
    title = str(listing.get("title") or "")
    bullets = [str(b) for b in listing.get("bullets") or []]

    text = _text(source)
    numbers_in_text = {_number(n) for n in NUMBER.findall(text)}
    problems = []
    if brand and _key(brand) not in _key(title):
        problems.append(f"the title does not name the brand {brand}")
    for line in [title, *bullets]:
        for number in NUMBER.findall(line):
            if _number(number) not in numbers_in_text:
                problems.append(f"the number {number} is not in the product text: {line}")
    return {"problems": problems}


@udf_tool()
def format_listing(data: dict[str, Any]) -> list[dict[str, Any]]:
    """ready: every check passed. needs_person: a check failed, and the reasons say which."""
    facts = data.get("extract_listing_facts") or {}
    checked = data.get("check_facts") or {}
    listing = data.get("write_listing") or {}
    reasons = list(checked.get("problems") or [])
    reasons += list((data.get("check_listing") or {}).get("problems") or [])
    for action, answer in (("the facts", facts), ("the listing", listing)):
        failed = (answer.get("expect") or {}).get("failed") or []
        if failed:
            reasons.append(f"{action} fail: " + ", ".join(str(f) for f in failed))
    return [
        {
            "product_id": str((data.get("source") or {}).get("product_id") or ""),
            "brand": str(checked.get("brand") or ""),
            "category": str(checked.get("category") or ""),
            "title": str(listing.get("title") or ""),
            "bullets": [str(b) for b in listing.get("bullets") or []],
            "status": "needs_person" if reasons else "ready",
            "reasons": reasons,
        }
    ]


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare the brand and the category of a listing with its golden record.

    The golden record (seed_data/golden_products.json) holds the labels of the source:
    data/README.md. A brand matches the label, or one of its `brand_aliases` ("Delta" for
    "Delta Faucet"), when case, spaces and marks are ignored. Only this tool reads the
    golden records: no prompt sees them.
    """
    listing = data.get("format_listing") or {}
    product_id = str(listing.get("product_id") or "")
    golden = next(
        (
            g
            for g in (data.get("seed") or {}).get("golden") or []
            if g.get("product_id") == product_id
        ),
        None,
    )
    if golden is None:
        return {
            "product_id": product_id,
            "golden_brand": "",
            "golden_category": "",
            "brand_match": False,
            "category_match": False,
            "matches_golden": False,
            "differences": ["no golden record for this product"],
        }
    golden_brand = str(golden.get("brand") or "")
    golden_category = str(golden.get("category") or "")
    names = {_key(str(n)) for n in [golden_brand, *(golden.get("brand_aliases") or [])]}
    brand = _key(str(listing.get("brand") or ""))
    brand_match = bool(brand) and brand in names - {""}
    category_match = bool(golden_category) and listing.get("category") == golden_category
    differences = []
    if not brand_match:
        differences.append(f"brand: {listing.get('brand') or 'none'}, golden {golden_brand}")
    if not category_match:
        differences.append(
            f"category: {listing.get('category') or 'none'}, golden {golden_category}"
        )
    return {
        "product_id": product_id,
        # The golden values, so that the reviewer sees them next to the workflow's answer.
        "golden_brand": golden_brand,
        "golden_category": golden_category,
        "brand_match": brand_match,
        "category_match": category_match,
        "matches_golden": not differences,
        "differences": differences,
    }
