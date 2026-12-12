{prompt Classify_Book}
Read the title and the description of one book. A library files each book under one class of the Library of Congress Classification. Pick the class of this book.

## The book

Title: {{ source.title }}

Description: {{ source.description }}

## The classes

{% for letter, name in seed.lcc.classes.items() %}- {{ letter }}: {{ name }}
{% endfor %}
## Rules

1. `lcc_class`: the letter of the one class that fits the subject of the book best. A novel, a poem or a play is P. A biography goes under the subject of the person (a singer is M, a painter is N).
2. `evidence`: one sentence or phrase, copied exactly from the description, that shows the subject of the book.
3. `topics`: 2 to 5 short topics of the book, each copied exactly from the description, for example `Civil War` or `photographs`.

## Output

```json
{"lcc_class": "M", "evidence": "one of today's greatest and most popular tenors", "topics": ["opera", "tenors"]}
```
{end_prompt}

{prompt Write_Note}
Write the catalog note of one book for a library reader.

## The book

Title: {{ source.title }}

Class: {{ check_class.class_name }}

Description: {{ source.description }}

## Rules

1. {{ seed.lcc.note_rule }}
2. Write in the present tense: "The book traces ...", "The poems consider ...".

## Output

```json
{"note": "The book traces the history of underwear, from a 5,300-year-old iceman to modern fashion, and shows how the clothes under the clothes changed with each age."}
```
{end_prompt}

{prompt Pick_Similar}
A reader liked the book below. Pick the books of the candidate list that this reader would read next.

## The book

Title: {{ source.title }}

Description: {{ source.description }}

## The candidates

{% for book in find_similar.candidates %}{{ book.number }}. {{ book.title }} (subjects: {{ book.subjects | join("; ") }})
{% endfor %}
## Rules

1. Pick at most {{ seed.lcc.max_similar }} candidates, by their number. Pick only a candidate on the same subject as the book.
2. If no candidate is on the same subject, return an empty list.
3. `reason`: one short sentence that names the subject that the two books share.

## Output

```json
{"picks": [{"number": 2, "reason": "Both books are about opera singers."}]}
```
{end_prompt}
