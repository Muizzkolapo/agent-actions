# Question rounds

{prompt Write}
Write one FAQ question that a customer may ask about: {{ spec.topic }}
{% if prior %}
Your last question was checked and failed: {{ prior.reasons }}
Write a better one.
{% endif %}
{end_prompt}
