{prompt Rewrite}
You improve the prompt template of the action {{ source.target_action }}. The template below
gave the failures listed after it, on a sample of records. Rewrite the template so that
these failures do not happen again on any record. Keep every template variable exactly
as it is ({{ source.must_keep }}). Merge rules into short lines. Do not copy a record's
answer unless it is listed under GOLD. Return the whole new template and one line that
says what you changed.

=== TEMPLATE ===
{{ source.template }}
=== FAILURES ===
{{ source.failures }}
=== GOLD ===
{{ source.gold }}
{end_prompt}
