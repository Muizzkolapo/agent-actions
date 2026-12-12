{prompt Extract_Listing_Facts}
Read the title and the description of one product from a shop. Write the facts of the product.

## The product

Title: {{ source.title }}

Description: {{ source.description }}

## The candidate categories

{% for category in source.candidate_categories %}{{ loop.index }}. {{ category }}
{% endfor %}
## Rules

1. `brand`: the brand of the product, copied exactly from the title or the description.
2. `category_number`: the number of the one candidate category that fits the product best. Pick the most specific category that is true for the product.
3. `attributes`: 2 to 6 facts about the product, for example its size, capacity, material, color, model or what it fits. Each item has:
   - `name`: a short name, for example `capacity`.
   - `value`: the value, copied exactly from the title or the description, for example `800 L`.
4. Do not write a claim of the seller as an attribute, for example "fast", "gorgeous" or "100% original".

## Output

```json
{"brand": "Sunspa", "category_number": 3, "attributes": [{"name": "capacity", "value": "800 L"}, {"name": "seats", "value": "6 persons"}]}
```
{end_prompt}

{prompt Write_Listing}
Write the listing of one product for a marketplace. Use only the facts below.

## The facts

Brand: {{ check_facts.brand }}

Category: {{ check_facts.category }}

Attributes:
{% for attribute in check_facts.attributes %}- {{ attribute.name }}: {{ attribute.value }}
{% endfor %}
## Rules

1. `title`: {{ seed.listing_policy.title_rule }}
2. `bullets`: {{ seed.listing_policy.bullet_count }} bullets. {{ seed.listing_policy.bullet_rule }}
3. {{ seed.listing_policy.claims_not_allowed }}
4. Copy each number and unit exactly as the attributes give it.

## Output

```json
{"title": "Sunspa Inflatable Spa, 800 L, 6 Persons", "bullets": ["Holds 800 L of water.", "Seats 6 persons.", "Includes 1 filter and an air pump."]}
```
{end_prompt}
