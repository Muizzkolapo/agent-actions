{prompt Find_Clauses}
Read one part of a contract. Report each kind of clause below that this part states.

## The part

This is part {{ source.chunk_index | int + 1 }} of {{ source.chunk_count }} of the contract "{{ source.title }}".

{{ source.text }}

## The clause kinds

Each line gives the name of a clause kind, then the question that defines it.

{% for name, kind in seed.contract_policy.clause_kinds.items() %}- {{ name }}: {{ kind.question }}
{% endfor %}
## Rules

1. Report a clause kind only when this part states a clause that answers its question with yes.
2. `clause_kind`: the name of the kind, for example `audit_rights`. Write the name, not the question.
3. `quote`: the words of the clause, copied exactly from the part, 5 to 40 words.
4. A heading, a definition or a reference to another section is not a clause.
5. One clause can answer two questions. Then give one item for each kind.
6. When the part states no clause of these kinds, `findings` is an empty list.

## Output

```json
{"findings": [{"clause_kind": "anti_assignment", "quote": "Neither party shall assign any of its rights or obligations hereunder without the prior written consent of the other party."}]}
```
{end_prompt}

{prompt Confirm_Clauses}
Each item below is a quote from a contract and a question. Answer each question about its quote only.

{% for finding in check_quotes.kept %}
## Item {{ loop.index }}

Quote: "{{ finding.quote }}"

Question: {{ seed.contract_policy.clause_kinds[finding.clause_kind].question }}
{% endfor %}
## Rules

1. Answer `yes` only when the quote itself states a clause that answers the question with yes.
2. Answer `no` when the quote is about another subject, is a heading, or only refers to another section.
3. Give one answer for each item, with its number.

## Output

```json
{"answers": [{"item": 1, "answer": "yes"}]}
```
{end_prompt}

{prompt Write_Memo}
You write a short memo about a contract for the person who owns it in the company. The memo says what the checks found. A person reads it before it is sent.

## The contract

Title: {{ assemble_contract.title }}

Status: {{ assemble_contract.status }}

Clauses that need a lawyer:
{% for flag in assemble_contract.lawyer_flags %}- {{ flag }}
{% else %}- none
{% endfor %}
Notes:
{% for note in assemble_contract.notes %}- {{ note }}
{% else %}- none
{% endfor %}
Clauses that a check found but could not confirm:
{% for clause in assemble_contract.unconfirmed %}- {{ clause }}
{% else %}- none
{% endfor %}
## Rules

1. Start with the status: the contract goes to a lawyer (`lawyer_review`), a person checks it by hand because a check failed (`check_by_hand`), or it can follow the standard process (`standard`).
2. Name each clause that needs a lawyer, and say why in plain words.
3. Then give the notes, and name each clause that could not be confirmed, in one or two sentences.
4. Use only the facts above. Do not add a clause, a term, a date or legal advice.
5. Write 20 to 150 words, in plain text.

## Output

```json
{"memo": "..."}
```
{end_prompt}
