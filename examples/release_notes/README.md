# Release notes — the worked example of the design skill

Each merged pull request becomes a release note for users who do not read code.
Internal changes get no note. The notes of a file are published as one Markdown file.

This is the worked example of the `agac-workflow-design` skill
(`agent_actions/skills/agac-workflow-design/references/worked-example.md`), which
explains the decision behind each action. It uses the offline mock (`model_vendor: agac-provider`,
`model_name: mock`), so it runs with no API key. Set your own vendor and model to use a real LLM.

## What it shows

| Action | Kind | What it does |
|---|---|---|
| `summarize_change` | LLM, `expect:` with repair | Distils the pull request into its type, its user impact and a summary; an `accepted_values` rule keeps the type known |
| `- route: by_type` | router | Sends features to `write_feature_note` and fixes to `write_fix_note`; internal changes are filtered |
| `write_feature_note`, `write_fix_note` | LLM, `expect:` with repair | Write the note from the distilled fields only; a length rule repairs a body that is too short or too long |
| `- join: notes` | join | Gathers the two branches as `notes` |
| `headlines_vary` | check tool (`agac.check_distinct`) | Warns when the headlines of a file open the same way |
| `publish` | file tool, `terminal: true` | Writes `release/RELEASE_NOTES.md` |

## Run it

```bash
agac inspect -w release_notes
agac run -w release_notes --sandbox
```
