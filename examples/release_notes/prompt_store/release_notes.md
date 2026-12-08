{prompt Summarize_Change}
Read this merged pull request.

Title: {{ source.title }}
Description: {{ source.description }}

Decide its change_type: feature (users can do something new), fix (something users
saw is no longer broken) or internal (users see no change). State the user impact in
one sentence, and summarize the change in at most two sentences.
{end_prompt}

{prompt Write_Feature_Note}
Write a release note for a new feature, for users who do not read code.

Summary: {{ summarize_change.summary }}
User impact: {{ summarize_change.user_impact }}

The headline names what users can now do. The body says how to use it, in 15 to 80 words.
{end_prompt}

{prompt Write_Fix_Note}
Write a release note for a bug fix, for users who do not read code.

Summary: {{ summarize_change.summary }}
User impact: {{ summarize_change.user_impact }}

The headline names what works again. The body says what users saw before, in 15 to 80 words.
{end_prompt}
