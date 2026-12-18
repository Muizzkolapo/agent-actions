# csv_classify prompts. agac sends the schema of each action with its prompt, so the answer is JSON.

{prompt Classify_Message}
Read this message that a customer sent to the support team of a notes app.

Channel: {{ source.channel }}
Message: {{ source.message }}

Give three fields:
- category: billing, bug, account, how_to, feedback or spam.
- urgency: high when the customer cannot work or loses money now, low for feedback and
  spam, else normal.
- summary: one sentence that says what the customer reports or asks for. Do not reply to
  the customer.
{end_prompt}

{prompt Draft_Reply}
Write a short reply to this customer of a notes app.

Message: {{ source.message }}
Category: {{ classify_message.category }}
Summary: {{ classify_message.summary }}

Thank the customer, say what the support team will do next, and ask for any detail that
the team needs. Write 20 to 120 words. Do not promise a refund or a date.
{end_prompt}
