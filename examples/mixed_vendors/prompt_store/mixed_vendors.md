# mixed_vendors prompts. agac sends the schema of each action with its prompt, so the answer is JSON.

{prompt Read_Claim}
Read this expense claim. Report only what the text says.

Claim: {{ source.text }}

Give four fields:
- category: meal, hotel, travel, equipment or other.
- amount: the total in euros, as a number.
- has_receipt: true only when the text says that a receipt, an invoice or a ticket is there.
- details: one sentence with each other fact that matters: the number of people or nights,
  the reason, and an approval.
{end_prompt}

{prompt Check_Policy}
Decide this expense claim by the policy.

Policy: {{ seed.policy }}

Claim: {{ source.text }}
Category: {{ read_claim.category }}
Amount in euros: {{ read_claim.amount }}
Receipt: {{ read_claim.has_receipt }}
Details: {{ read_claim.details }}

First find each rule that applies, and calculate the cost for each person or night when the
rule needs it. Then give three fields:
- decision: approve when every rule holds, ask when a fact or a receipt is missing or the
  manager must decide, reject when a rule forbids the claim.
- rule: the id of the rule that decides, such as R2.
- reason: one sentence with the numbers that decide.
{end_prompt}

{prompt Write_Answer}
Write a short answer to {{ source.employee }} about an expense claim.

Category: {{ read_claim.category }}
Amount in euros: {{ read_claim.amount }}
Decision: {{ check_policy.decision }}
Reason: {{ check_policy.reason }}

Say the decision first, then the reason, then what the employee must do next, if anything.
Be friendly. Write 15 to 80 words.
{end_prompt}
