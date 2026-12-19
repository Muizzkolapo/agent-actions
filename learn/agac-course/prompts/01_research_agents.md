# The three research agents

They ran in parallel before the plan. Their results are `PLAN.md` sections 1, 4, 6, 8 and 9.

> The prompts are copied word for word from the session. Paths under `/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/` were a temporary folder of that session: `course_swarm_brief.md` there is `prompts/02_author_brief.md` here, and `tools/dump.py` printed a notebook's outputs.

## Catalog every agac docs feature

````text
You are helping plan a hands-on Jupyter course that teaches the `agac` CLI (Agent Actions, a declarative YAML framework for LLM workflows) end to end, including every advanced feature. Your job is research only: read, then report. Do not edit any file in the repository.

Repository: /home/user/agent-actions (checked out at main, release v5.1.0). The docs site source is docs.agent-actions/docs/ (about 80 Markdown pages under api/, guides/, reference/, tutorials/, plus index.md and installation.md). There is also docs.agent-actions/blog/ (may hold draft posts). The code is under agent_actions/; each module has a _MANIFEST.md that summarizes it. A Python venv with `agac` installed is at /home/user/agent-actions/.venv (activate with `source /home/user/agent-actions/.venv/bin/activate`); `agac <command> --help` is safe to run.

Read EVERY page under docs.agent-actions/docs/ (do not skim only the index), and the blog folder if it has course-like series. Where a page makes a claim that looks surprising or very specific, spot-check it against the code or `agac ... --help`; the code wins when they disagree.

Deliver one report (aim for 2,000–3,500 words; tables preferred over prose) with:

1. FEATURE CATALOG: every user-facing feature, concept, config key family, CLI command and important flag, grouped by area (e.g. project layout, actions and kinds, context scope, prompts, schemas, guards, versions/fan-out, routes/joins/loops/branches/includes/templates, tools/UDFs and granularity, expectations/judges/repair, retry and run modes/batch, store/state/dispositions/record lifecycle/lineage, sandbox, observability: traces/usage/status/preview/records/dashboard, knowledge/retrieval, databases/outputs/export, HITL, MCP actions and the MCP server, endpoints/vendors/model overrides, failure_limit and limits, prompt caching, dispatch, chunking, non-JSON mode, tuning, skills/plugin, editor/LSP, logging, artifacts, stability). For each row give: a one-line plain definition, the docs page path, Basic/Intermediate/Advanced, whether it can be demonstrated offline with no API key (sandbox mock `--sandbox`, `agac-provider`, local files) — say "yes / partly / no" and why, and which other features one must understand first.
2. LEARNING ORDER: a dependency-ordered sequence of the concepts (what must come before what), with one line of reasoning per step. Note where the docs' own tutorials/concepts pages already propose an order.
3. EXISTING TEACHING MATERIAL: what tutorials, guides, worked examples or blog series already exist, what each teaches, and how complete it is.
4. CONTRADICTIONS AND GAPS: any place where docs disagree with code, with each other, or are stale (give file:line and what the code actually does). Also features the code has that the docs barely cover.
5. DEMO IDEAS: for the 10–15 most important advanced features, one concrete offline experiment that would make the feature visible (what to run, what to look at), ideally one that first shows a failure and then the fix.

Be exact: give file paths, config key names and command spellings as they appear in the source. Say clearly what you verified by running a command versus what you only read.
````

## Survey skills and examples offline

````text
You are helping plan a hands-on Jupyter course that teaches the `agac` CLI (Agent Actions, a declarative YAML framework for LLM workflows) end to end. Your job is research: read and run, then report. Do NOT edit any file in the repository.

Repository: /home/user/agent-actions (main, release v5.1.0). A venv with `agac` installed: `source /home/user/agent-actions/.venv/bin/activate`. No API keys are available, and the network allows only package registries and GitHub, so anything that calls a real model will fail; the offline mock is `agac run ... --sandbox` (and the `agac-provider` vendor used by some examples).

Part A — the bundled skills. Read all of agent_actions/skills/ (ARCHITECTURE.md, _MANIFEST.md, and for each of agac-agent-skills, agac-expectations, agac-operations, agac-workflow-design: SKILL.md, every file in references/ and scripts/). Also read docs.agent-actions/docs/guides/skills/*.md. Extract the teaching content these skills encode: the rules, the design method, the patterns and when to use each, the anti-patterns, the gotchas, the review checklists, the worked example. Map each item to the agac feature it concerns.

Part B — the example projects. For each project under examples/ (12 folders; examples/README.md lists most of them), read its README, agent_actions.yml, workflow YAML(s) under agent_workflow/*/agent_config/, and skim prompts, schemas and tools. Then test whether it runs offline: copy the project to a scratch folder first (use /tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/agentB/<example>/ — never run inside examples/, it would write output there), and from the copy run `agac run -w <workflow> --sandbox` (add `-u tools` when the project has a tools/ folder and no tool_path; add `--wait` if it uses batch mode). Use a timeout of a few minutes per run. Record: exit code, the last lines of output, how long it took, and what failed if it failed (and whether the failure is expected, e.g. a deliberate fault or a needed external service). If a project ships sandbox_expected.yml, also run `agac sandbox check -w <workflow>` on the copy.

Deliver one report (2,000–3,000 words, tables preferred):
1. SKILLS CONTENT: a table of rules / patterns / anti-patterns / gotchas / checklists from the four skills, each with the feature it teaches and the file it comes from. Then the skills' design method in steps.
2. EXAMPLES TABLE: for each example — workflow name(s), number of actions, features used (context scope, guards, versions, routes, joins, loops, tools record/file, expect/judge/repair, seed data, HITL, retrieval, database I/O, CSV, golden records, chunking, batch...), sandbox result (pass/fail with exit code and reason), run time.
3. COURSE FIT: which examples make the best teaching vehicles for which features, which single example (or which small new project) would make the best running example across a whole course, and which would make the best capstone. Explain why.
4. PROBLEMS FOUND: any example that fails offline, any README or skill text that disagrees with the code or with what the run did, with file paths and the exact output.
Be exact with paths, workflow names and commands. Say what you ran versus what you only read. Delete nothing outside your scratch folder.
````

## Research how good tech courses are built

````text
Research task (web only; no code changes). I am designing a self-paced course made of Jupyter notebooks that teaches a declarative YAML framework for LLM workflows (a CLI tool: you write workflow YAML, prompts and schemas; it runs model calls over records, with checks, retries, a SQLite store, an offline mock "sandbox" mode, observability, retrieval, human review, prompt tuning). The learner already knows Python and YAML and will read the notebooks top to bottom, run them, and then must be able to explain and defend the design in an interview.

Find out how the best technical courses of this kind are structured, so the course copies what works. Look at well-regarded, current examples such as (adapt the list to what you can actually find and read): DeepLearning.AI short courses on LangChain / LangGraph / CrewAI / DSPy / evaluation; LangChain Academy (Intro to LangGraph); Hugging Face courses (LLM course, agents course); fast.ai; dbt Learn (dbt Fundamentals); Dagster University and Prefect courses; Temporal's courses; Full Stack Deep Learning / LLM Bootcamp; Google's Machine Learning Crash Course; Anthropic or OpenAI cookbooks/courses if they have notebook courses. Also look for evidence-based pedagogy that applies to hands-on technical notebooks: worked examples and faded worked examples, predict-observe-explain, retrieval practice and spaced repetition, Parsons problems, cognitive load theory, "productive failure", concept inventories/glossaries, capstone projects, and how to write exercises with answers.

Deliver one report (1,500–2,500 words) with:
1. A table of 8–12 courses you examined: name, URL, format (notebooks, video+notebook, docs+exercises), number and length of modules, how they order topics, how they use a running example or a capstone, how they check understanding (quizzes, exercises, projects), what is notably good, what is weak.
2. The common structure of the strongest courses: module size, the order of topics for a framework course (setup, first success, core concepts, advanced features, operations, project), how each lesson is built (goal, demo, exercise, recap), and how long a notebook should be.
3. Pedagogy practices with evidence, each with a one-line rule for how to apply it inside a notebook and a source link.
4. Specific recommendations for this course: how many notebooks, how to split basic vs advanced, a running example vs separate examples, where to put exercises, how to add interview preparation, and anti-patterns to avoid (e.g., walls of text, too-long cells, unexplained jargon, demos that need API keys).
Cite every source with a URL. Say which pages you could open and read and which you only saw in search results. Do not include any personal or project-identifying information in your search queries; describe the framework generically.
````

