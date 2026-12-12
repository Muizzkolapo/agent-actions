{prompt Extract_Review_Facts}
Read one customer review of a product. Write the facts of the review.

## The review

Title: {{ source.title }}

{{ source.text }}

## The problem categories

Each line gives the name of a category, then what it means.

{% for name, meaning in seed.review_policy.problem_categories.items() %}- {{ name }}: {{ meaning }}
{% endfor %}
## Rules

1. `product`: the kind of product, in 1 to 4 words. For example: "vacuum cleaner".
2. `sentiment`: `negative` when the customer is not satisfied with the product overall. Else `positive`.
3. `problems`: each problem with the product that the review states. Give one item for each problem:
   - `category`: the name of one problem category, for example `poor_performance`. Write the name, not its meaning.
   - `quote`: the words of the review that state the problem. Copy them exactly, 3 to 25 words.
4. A positive review can state a problem. Write it.
5. Do not write a problem that the review does not state. Praise is not a problem.
6. When the review states no problem, `problems` is an empty list.

## Output

```json
{"product": "toaster", "sentiment": "negative", "problems": [{"category": "poor_performance", "quote": "it only toasts one side of the bread"}]}
```
{end_prompt}

{prompt Draft_Reply}
You write a reply from the shop to a customer review. A person reads the reply before the shop posts it.

## The review

Title: {{ source.title }}

{{ source.text }}

## The problems that the review states

{% for problem in check_facts.kept %}- "{{ problem.quote }}"
{% endfor %}
## Rules

1. Thank the customer for the review in one sentence.
2. Name each problem above in plain words. Do not argue with the customer.
3. Ask the customer to contact the support team with the order number, so the team can help.
4. Do not promise a refund, a replacement, a discount or anything free. Only a person can promise these.
5. Do not say that the problem is the fault of the customer.
6. Write {{ seed.review_policy.reply_min_words }} to {{ seed.review_policy.reply_max_words }} words, in plain text, with no greeting name and no signature.

## Output

```json
{"reply": "..."}
```
{end_prompt}
