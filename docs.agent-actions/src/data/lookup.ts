/**
 * The entries of the index at /lookup. Each entry summarises one docs page or
 * section and links to it. The build fails if `to` names a page that does not exist.
 */
export type LookupKind = 'setting' | 'command' | 'problem';

export type LookupEntry = {
  kind: LookupKind;
  name: string;
  /** One line, shown in the list. */
  summary: string;
  /** Where the reader meets it: which file, which block, which output. */
  where: string;
  text: string;
  facts: [term: string, detail: string][];
  code: string;
  language: 'yaml' | 'bash' | 'python' | 'text';
  to: string;
  /** Names of related entries. */
  related: string[];
  /** Words a reader may type that the entry itself does not contain. */
  keywords?: string;
};

const REF = '/docs/reference';

export const LOOKUP: LookupEntry[] = [
  {
    kind: 'setting', name: 'guard', summary: 'Run an action only for matching records', where: 'Setting of an action',
    text: 'Examines a condition for each record before the action runs. A record that fails the condition is skipped, filtered or allowed with a warning.',
    facts: [['condition', 'Required. Each field needs its action prefix.'], ['on_false', 'filter, skip or warn.'], ['timeout', '5 seconds for each record by default.']],
    code: 'guard:\n  condition: \'classify_message.category != "spam"\'\n  on_false: skip', language: 'yaml',
    to: `${REF}/execution/guards`, related: ['on_false', 'agac dispositions', 'G002'], keywords: 'if when conditional',
  },
  {
    kind: 'setting', name: 'on_false', summary: 'What happens to a record that fails a guard', where: 'Setting of guard',
    text: 'Selects the result when the condition of a guard is false.',
    facts: [['skip', 'The action does not run. The record continues.'], ['filter', 'The record leaves the output of the action.'], ['warn', 'The action runs, and the log gets a warning.'], ['Default', 'filter for a SQL-style guard, skip for a UDF guard.']],
    code: 'guard:\n  condition: \'evaluate_quality.quality_score >= 85\'\n  on_false: filter', language: 'yaml',
    to: `${REF}/execution/guards#on_false-options`, related: ['guard', 'agac dispositions'],
  },
  {
    kind: 'setting', name: 'context_scope', summary: 'Select the fields that an action sees', where: 'Setting of an action',
    text: 'Controls which data an action can see. Each action must declare one.',
    facts: [['observe', 'Adds fields to the model context.'], ['drop', 'Removes fields that observe added.'], ['passthrough', 'Sends fields to the output, not to the model.'], ['seed', 'Loads static reference data.'], ['retrieve', 'Searches a knowledge base for each record.']],
    code: 'context_scope:\n  observe: [source.message]\n  passthrough: [source.id]', language: 'yaml',
    to: `${REF}/context/context-scope`, related: ['prompt', 'dependencies', 'agac inspect'], keywords: 'tokens cost visibility input',
  },
  {
    kind: 'setting', name: 'expect', summary: 'Check the content of an answer, and repair it', where: 'Setting of an action',
    text: 'Runs rules after schema validation. A rule can be deterministic, or a model can judge it.',
    facts: [['repair: none', 'Reports only. Start with this.'], ['repair: auto', 'Sends the answer back with the reason. This is the default.'], ['max_iterations', '3 by default.']],
    code: 'expect:\n  repair: auto\n  max_iterations: 3\n  expectations:\n    - id: known_urgency\n      type: accepted_values\n      field: urgency\n      params: {values: [low, normal, high]}', language: 'yaml',
    to: `${REF}/validation/expectations`, related: ['schema', 'agac expect report'], keywords: 'validate quality judge llm_judge wrong answer hallucination',
  },
  {
    kind: 'setting', name: 'schema', summary: 'Define the output of an action', where: 'Setting of an action',
    text: 'A contract for the output. It finds missing fields and wrong types before the next action runs.',
    facts: [['Value', 'A schema name, or an inline schema.'], ['Location', 'The folder that schema_path names in agent_actions.yml.']],
    code: 'schema: message_label', language: 'yaml',
    to: `${REF}/schemas`, related: ['expect', 'agac schema', 'SchemaValidationError'], keywords: 'json format types structured output',
  },
  {
    kind: 'setting', name: 'prompt', summary: 'The instructions for the model', where: 'Setting of an action',
    text: 'An inline prompt, or a reference to a template in the prompt store.',
    facts: [['$store.template', 'Reads a template from prompt_store/.'], ['{{ action.field }}', 'Inserts a field that context_scope lists.']],
    code: 'prompt: $csv_classify.Classify_Message', language: 'yaml',
    to: `${REF}/prompts/prompt-store`, related: ['context_scope', 'agac traces', 'agac tune'], keywords: 'template jinja',
  },
  {
    kind: 'setting', name: 'dependencies', summary: 'Set which actions must finish first', where: 'Setting of an action',
    text: 'Lists the upstream actions to wait for. The engine works out the order from these lists.',
    facts: [['One name', 'The action runs after that action.'], ['Several names', 'The action runs after all of them.']],
    code: '- name: draft_reply\n  dependencies: [classify_message]', language: 'yaml',
    to: `${REF}/configuration`, related: ['context_scope', 'agac inspect'], keywords: 'order dag graph parallel fan-in',
  },
  {
    kind: 'setting', name: 'kind', summary: 'Select a model, a tool, a person or MCP', where: 'Setting of an action',
    text: 'Selects what does the work of an action.',
    facts: [['llm', 'A model call. This is the default.'], ['tool', 'A Python function.'], ['hitl', 'A person reviews the data.'], ['mcp', 'A tool of an MCP server.']],
    code: '- name: write_table\n  kind: tool\n  impl: write_table', language: 'yaml',
    to: `${REF}/tools`, related: ['impl', 'hitl', 'mcp_servers'], keywords: 'type python function',
  },
  {
    kind: 'setting', name: 'impl', summary: 'Name the Python function of a tool', where: 'Setting of a tool action',
    text: 'The name of the function that a tool action runs. The @udf_tool decorator registers the function.',
    facts: [['Required', 'For kind: tool.'], ['Location', 'The folders that tool_path names.']],
    code: 'from agent_actions import udf_tool\n\n@udf_tool()\ndef process_text(data: dict, **kwargs) -> dict:\n    return {"result": data["source"]["text"].upper()}', language: 'python',
    to: `${REF}/tools`, related: ['kind', 'granularity', 'agac list-udfs'], keywords: 'udf custom code',
  },
  {
    kind: 'setting', name: 'hitl', summary: 'Pause for a person to review', where: 'Setting of a hitl action',
    text: 'Pauses the workflow until a person approves or rejects the data in a review page.',
    facts: [['port', '3001 by default.'], ['timeout', '300 seconds by default.'], ['require_comment_on_reject', 'true by default.']],
    code: '- name: review_data\n  kind: hitl\n  dependencies: [extract_data]\n  intent: "Human reviews extracted data before processing"\n  hitl:\n    instructions: "Review the extracted data for accuracy"\n  context_scope:\n    observe: [extract_data.*]', language: 'yaml',
    to: '/docs/guides/human-in-the-loop', related: ['kind', 'guard'], keywords: 'human approval approve reject',
  },
  {
    kind: 'setting', name: 'granularity', summary: 'Process one record, or all together', where: 'Setting of an action or defaults',
    text: 'Sets the scope of an action.',
    facts: [['record', 'One record at a time. This is the default.'], ['file', 'All the records together.']],
    code: '- name: aggregate_results\n  kind: tool\n  impl: aggregate_results\n  granularity: file\n  dependencies: [extract_items]', language: 'yaml',
    to: `${REF}/execution/granularity`, related: ['kind', 'impl'], keywords: 'aggregate deduplicate join',
  },
  {
    kind: 'setting', name: 'versions', summary: 'Run copies of one action in parallel', where: 'Setting of an action',
    text: 'Makes several instances from one action. The instances can run in parallel with different parameters.',
    facts: [['range: [1, 3]', 'Creates the instances _1, _2 and _3.'], ['{{ i }}', 'The number of the instance, in the prompt.']],
    code: '- name: extract_raw_qa\n  versions:\n    range: [1, 3]', language: 'yaml',
    to: `${REF}/execution/versions`, related: ['dependencies', 'route'], keywords: 'voters consensus vote fan-out',
  },
  {
    kind: 'setting', name: 'route', summary: 'Send each record to one branch', where: 'Entry in actions',
    text: 'Selects a branch by the value of one field. A join gathers the branches again under one name.',
    facts: [['on', 'The field that decides.'], ['cases', 'The first actions of each branch.'], ['default', 'Where all other values go.']],
    code: '- route: format_router\n  on: route_focus.format\n  cases:\n    article: [article_write]\n    faq: [faq_write]\n  default: [other_write]', language: 'yaml',
    to: `${REF}/configuration/routes`, related: ['loop', 'include', 'guard'], keywords: 'router switch branch join',
  },
  {
    kind: 'setting', name: 'loop', summary: 'Repeat a branch until its check passes', where: 'Entry in actions',
    text: 'Runs a branch again for each record whose check failed, up to a fixed number of times.',
    facts: [['until', 'A record leaves the loop when this is true.'], ['max_iterations', 'The largest number of iterations.'], ['result', 'The action whose last output the loop name holds.']],
    code: '- loop: round\n  include: answer_round\n  max_iterations: 3\n  inputs: {spec: spec}\n  feedback: {prior: write}\n  until: write.expect.overall_pass == true\n  result: write', language: 'yaml',
    to: `${REF}/configuration/loops`, related: ['include', 'expect'], keywords: 'iterate refine repeat',
  },
  {
    kind: 'setting', name: 'include', summary: 'Use the same actions in several places', where: 'Entry in actions',
    text: 'Puts the actions of a branch file in the workflow. After the load, they are ordinary actions.',
    facts: [['File', 'branches/<name>.yml'], ['as', 'Names the instance, so that you can include a branch more than one time.']],
    code: '- include: question_round', language: 'yaml',
    to: `${REF}/configuration/branches`, related: ['loop', 'route'], keywords: 'reuse branch share',
  },
  {
    kind: 'setting', name: 'retry', summary: 'Send a request again after a transport error', where: 'Setting of an action or defaults',
    text: 'Retries a rate limit, a network problem or a server error. It is off until a retry block enables it.',
    facts: [['max_attempts', '3 by default. This includes the first call.'], ['base_delay', '1 second by default.'], ['max_delay', '60 seconds by default.'], ['on_exhausted', 'return_last by default.']],
    code: 'retry:\n  max_attempts: 5\n  on_exhausted: raise', language: 'yaml',
    to: `${REF}/execution/retry`, related: ['agac retry', 'defaults'], keywords: 'timeout 429 backoff',
  },
  {
    kind: 'setting', name: 'run_mode', summary: 'Send requests now, or as a batch', where: 'Setting of an action or defaults',
    text: 'Selects how an action sends its requests to the provider.',
    facts: [['online', 'Real-time processing. This is the default.'], ['batch', 'Asynchronous processing at a lower cost.']],
    code: 'run_mode: batch', language: 'yaml',
    to: `${REF}/execution/run-modes`, related: ['agac batch', 'agac run', 'defaults'], keywords: 'cheap price',
  },
  {
    kind: 'setting', name: 'enable_prompt_caching', summary: 'Pay less for text that repeats', where: 'Setting of an Anthropic action or defaults',
    text: 'Lowers the price of a prompt that starts with text that other requests also send. The model reads the same text.',
    facts: [['Provider', 'Anthropic.'], ['Changes', 'The price and the latency only.']],
    code: 'defaults:\n  model_vendor: anthropic\n  enable_prompt_caching: true', language: 'yaml',
    to: `${REF}/prompts/prompt-caching`, related: ['defaults', 'agac usage'], keywords: 'cost cheap tokens cache',
  },
  {
    kind: 'setting', name: 'defaults', summary: 'Settings that every action inherits', where: 'Block of a workflow file',
    text: 'Sets a value one time for all the actions of a workflow. An action can override each value.',
    facts: [['Scope', 'All actions in the workflow file.'], ['Override', 'Set the same key on the action.']],
    code: 'defaults:\n  model_vendor: openai\n  model_name: gpt-6-luna', language: 'yaml',
    to: `${REF}/configuration/defaults`, related: ['model_vendor', 'retry', 'run_mode'], keywords: 'global shared',
  },
  {
    kind: 'setting', name: 'model_vendor', summary: 'Select the provider of the model', where: 'Setting of an action or defaults',
    text: 'Selects the provider. Set it with model_name. Each action can use a different provider.',
    facts: [['Hosted', 'openai, anthropic, gemini, groq, cohere, ollama_cloud.'], ['Local', 'ollama_local, llamafile.'], ['Your server', 'The name of a declared endpoint.']],
    code: 'model_vendor: anthropic\nmodel_name: claude-sonnet-5-5\napi_key: ANTHROPIC_API_KEY', language: 'yaml',
    to: `${REF}/configuration`, related: ['endpoints', 'defaults'], keywords: 'provider model_name api_key claude gpt',
  },
  {
    kind: 'setting', name: 'endpoints', summary: 'Use your own OpenAI-compatible server', where: 'Block of agent_actions.yml',
    text: 'Declares a server one time. An action selects it with model_vendor. The server must give OpenAI structured output.',
    facts: [['url', 'The base URL of the server.'], ['auth', 'none, or the environment variable that holds the key.']],
    code: 'endpoints:\n  lab-vllm:\n    url: http://gpu-box:8000/v1\n    auth: none', language: 'yaml',
    to: `${REF}/configuration/endpoints`, related: ['model_vendor'], keywords: 'vllm azure openrouter self-hosted',
  },
  {
    kind: 'setting', name: 'mcp_servers', summary: 'Call the tools of an MCP server', where: 'Block of agent_actions.yml',
    text: 'Declares a server. A kind: mcp action then calls one of its tools for each record.',
    facts: [['command', 'The program that starts the server.'], ['args, env, cwd', 'Optional.'], ['Credentials', 'Write each one as ${NAME}.']],
    code: 'mcp_servers:\n  dbt:\n    command: uvx\n    args: [dbt-mcp]\n    env:\n      DBT_TOKEN: ${DBT_TOKEN}', language: 'yaml',
    to: `${REF}/configuration/mcp-servers`, related: ['kind', 'agac mcp'], keywords: 'model context protocol dbt',
  },
  {
    kind: 'setting', name: 'knowledge', summary: 'Search reference text for each record', where: 'Block of agent_actions.yml',
    text: 'Declares a named set of reference text. An action searches it with context_scope.retrieve. The search is local and makes no model call.',
    facts: [['sources', 'Files, structured files or database queries.']],
    code: 'knowledge:\n  help_center:\n    sources:\n      - knowledge/help_center/**/*.md', language: 'yaml',
    to: '/docs/guides/knowledge', related: ['agac knowledge', 'context_scope'], keywords: 'rag retrieval embeddings',
  },
  {
    kind: 'setting', name: 'seed', summary: 'Load static reference data', where: 'Setting of context_scope',
    text: 'Loads rubrics, lookups and other reference files. All actions can use the data.',
    facts: [['Location', 'seed_data/ by default.'], ['In a guard', 'seed.thresholds.min_score']],
    code: 'defaults:\n  context_scope:\n    seed:\n      style_rubric: $file:rubric.yaml', language: 'yaml',
    to: `${REF}/context/seed-data`, related: ['context_scope', 'guard'], keywords: 'lookup constants file',
  },
  {
    kind: 'setting', name: 'chunk_config', summary: 'Split large documents', where: 'Setting of default_agent_config',
    text: 'Splits large text documents into smaller pieces that fit in the context of the model.',
    facts: [['Files', '.txt, .md, .html, .pdf and .docx.'], ['chunk_size', 'The size of one piece.'], ['chunk_overlap', 'The part that two pieces share.']],
    code: 'default_agent_config:\n  chunk_config:\n    chunk_size: 4000\n    chunk_overlap: 500\n    split_method: tiktoken', language: 'yaml',
    to: `${REF}/data-io/chunking`, related: ['knowledge'], keywords: 'chunk long pdf context window',
  },
  {
    kind: 'setting', name: 'connections', summary: 'Read from and write to a database', where: 'Block of agent_actions.yml',
    text: 'Names a database that a workflow reads its input from or writes its results to.',
    facts: [['type', 'sqlite, duckdb, postgres, mysql, redshift, snowflake, bigquery or databricks.'], ['Credentials', 'Write each one as ${NAME}.']],
    code: 'connections:\n  warehouse:\n    type: postgres\n    host: db.internal\n    dbname: analytics\n    user: loader\n    password: ${WAREHOUSE_PASSWORD}', language: 'yaml',
    to: `${REF}/data-io/databases`, related: ['agac export'], keywords: 'sql table warehouse outputs',
  },

  {
    kind: 'command', name: 'agac run', summary: 'Run a workflow', where: 'Command',
    text: 'Resolves the dependencies and runs independent actions in parallel.',
    facts: [['--sandbox', 'No model call and no API key.'], ['--record-limit N', 'N records for each input file.'], ['--fresh', 'Clears the stored results first.'], ['--wait', 'Waits until no batch is open.'], ['--rerun ACTION', 'Answers the records of one action again.']],
    code: 'agac run -w my_workflow --sandbox', language: 'bash',
    to: `${REF}/cli/run`, related: ['agac inspect', 'agac retry', 'agac sandbox check'], keywords: 'start execute test cost free',
  },
  {
    kind: 'command', name: 'agac inspect', summary: 'Check a workflow before you run it', where: 'Command',
    text: 'Runs the pre-flight validation and lists the actions. It can also show one action, or the data that the action can read.',
    facts: [['inspect action', 'Shows one action.'], ['inspect context', 'Shows the data that an action can read.']],
    code: 'agac inspect -w my_workflow', language: 'bash',
    to: `${REF}/cli/inspect`, related: ['agac run', 'agac schema', 'context_scope'], keywords: 'validate preflight graph',
  },
  {
    kind: 'command', name: 'agac retry', summary: 'Run the failed records again', where: 'Command',
    text: 'Runs failed or exhausted records again, from one action through the actions after it. It starts from the earliest failure by default.',
    facts: [['--from ACTION', 'Starts at this action.'], ['--dry-run', 'Shows what the command would retry.'], ['--all', 'Repeats while a pass closes a failure.']],
    code: 'agac retry -w my_workflow --dry-run', language: 'bash',
    to: `${REF}/cli/retry`, related: ['agac dispositions', 'retry'], keywords: 'error resume',
  },
  {
    kind: 'command', name: 'agac dispositions', summary: 'See what happened to each record', where: 'Command',
    text: 'Shows, for each action, which records succeeded, failed or left the workflow. It can also follow one record.',
    facts: [['--quarantined', 'Only failed, exhausted and unprocessed records.'], ['--record ID', 'One record through the workflow.'], ['--json', 'Counts for a script.']],
    code: 'agac dispositions -w my_workflow --quarantined', language: 'bash',
    to: `${REF}/cli/dispositions`, related: ['agac retry', 'guard', 'agac records'], keywords: 'missing lost skipped filtered where status',
  },
  {
    kind: 'command', name: 'agac traces', summary: 'Read the prompts and the answers', where: 'Command',
    text: 'Prints the prompt that an action sent, its context, and the response that came back. It can also compare two runs.',
    facts: [['-A ACTION', 'The action to read.'], ['--diff A B', 'Compares two runs.'], ['--grep TEXT', 'Only traces that contain this text.']],
    code: 'agac traces -w my_workflow -A classify_message', language: 'bash',
    to: `${REF}/cli/traces`, related: ['prompt', 'agac records', 'agac expect report'], keywords: 'debug response model sent log',
  },
  {
    kind: 'command', name: 'agac records', summary: 'Print the records that an action stored', where: 'Command',
    text: 'Prints stored records as a JSON list.',
    facts: [['--field PATH', 'One value for each record.'], ['--source-guid ID', 'Only one source record.'], ['--snapshots', 'The input of each failed or exhausted record.']],
    code: 'agac records -w my_workflow -A extract_facts --field content', language: 'bash',
    to: `${REF}/cli/records`, related: ['agac preview', 'agac dispositions'], keywords: 'output result json data',
  },
  {
    kind: 'command', name: 'agac preview', summary: 'Look at stored data in a table', where: 'Command',
    text: 'Shows the data that a workflow stored. Without an action, it lists all actions.',
    facts: [['-n N', 'The number of records. 10 by default.'], ['-f FORMAT', 'table, json or raw.'], ['--stats', 'Only the storage statistics.']],
    code: 'agac preview -w my_workflow -A extract_facts', language: 'bash',
    to: `${REF}/cli/preview`, related: ['agac records', 'agac traces'], keywords: 'output result data view',
  },
  {
    kind: 'command', name: 'agac expect report', summary: 'See how many answers pass each rule', where: 'Command',
    text: 'Reports the pass rate of the expectation rules.',
    facts: [['--fail-under N', 'Exits with an error below this pass rate.'], ['--json', 'Output for a script.']],
    code: 'agac expect report -w my_workflow --fail-under 95', language: 'bash',
    to: `${REF}/cli/expect`, related: ['expect', 'agac traces', 'agac tune'], keywords: 'quality ci',
  },
  {
    kind: 'command', name: 'agac tune', summary: 'Improve a prompt from its failures', where: 'Command',
    text: 'A tuner model rewrites the prompt of one action, and other records check the result. The command writes a proposal only.',
    facts: [['--accept', 'Writes the proposal to prompt_store/.'], ['--sample N', '3 records by default.'], ['--holdout N', '5 records by default.'], ['--rounds N', '3 rewrites at most by default.']],
    code: 'agac tune -w my_workflow -A classify_message', language: 'bash',
    to: `${REF}/cli/tune`, related: ['prompt', 'agac expect report'], keywords: 'optimize better rewrite',
  },
  {
    kind: 'command', name: 'agac schema', summary: 'Show the fields of each action', where: 'Command',
    text: 'Shows the fields that each action expects and produces. It finds a wrong field reference before a run, and makes no API call.',
    facts: [['--verbose', 'A detailed diagram of the data flow.'], ['--json', 'Output for a script.']],
    code: 'agac schema -w my_workflow', language: 'bash',
    to: `${REF}/cli/schema`, related: ['schema', 'agac inspect'], keywords: 'lineage flow',
  },
  {
    kind: 'command', name: 'agac batch', summary: 'Check and collect a batch', where: 'Command',
    text: 'Shows the status of a batch job, or collects its results.',
    facts: [['status', 'Shows the status of a batch.'], ['retrieve', 'Collects the results of a batch.'], ['--batch-id', 'Required.']],
    code: 'agac batch status --batch-id batch_abc123', language: 'bash',
    to: `${REF}/cli/batch`, related: ['run_mode', 'agac run'], keywords: 'pending waiting paused',
  },
  {
    kind: 'command', name: 'agac usage', summary: 'See the tokens and the cost', where: 'Command',
    text: 'Shows the model calls and the tokens of each action. With a price table, it also shows an estimated cost.',
    facts: [['--run ID', 'One run only.'], ['--json', 'Output for a script.']],
    code: 'agac usage -w my_workflow', language: 'bash',
    to: `${REF}/cli/usage`, related: ['enable_prompt_caching', 'run_mode'], keywords: 'price money spend bill',
  },
  {
    kind: 'command', name: 'agac export', summary: 'Write the results to database tables', where: 'Command',
    text: 'Writes the outputs of the last run to their tables. It calls no model, so you can run it again.',
    facts: [['-A ACTION', 'Only the output of this action.']],
    code: 'agac export -w my_workflow', language: 'bash',
    to: `${REF}/cli/export`, related: ['connections'], keywords: 'sql warehouse save',
  },
  {
    kind: 'command', name: 'agac knowledge', summary: 'Build and search a knowledge base', where: 'Command',
    text: 'Lists, builds and searches the knowledge bases of the project.',
    facts: [['list', 'Shows the knowledge bases.'], ['build', 'Builds the indexes.'], ['search', 'Tests a search.']],
    code: 'agac knowledge search help_center "charged twice"', language: 'bash',
    to: `${REF}/cli/knowledge`, related: ['knowledge'], keywords: 'rag retrieval index',
  },
  {
    kind: 'command', name: 'agac sandbox check', summary: 'Test a workflow in CI without a model', where: 'Command',
    text: 'Makes a sandbox run and checks the result. It calls no model and needs no API key.',
    facts: [['--scenario', 'happy, chaos or the path of a scenario file.']],
    code: 'agac sandbox check -w my_workflow', language: 'bash',
    to: `${REF}/cli/sandbox`, related: ['agac run'], keywords: 'mock offline free test',
  },
  {
    kind: 'command', name: 'agac init', summary: 'Create a project', where: 'Command',
    text: 'Creates a new project, or a copy of a working example.',
    facts: [['init list', 'Shows the examples.'], ['init example NAME', 'Copies one example.']],
    code: 'agac init example contract_reviewer my_workflow', language: 'bash',
    to: `${REF}/cli/utilities`, related: ['agac run', 'agac inspect'], keywords: 'start new scaffold example install',
  },
  {
    kind: 'command', name: 'agac list-udfs', summary: 'Find your Python tools', where: 'Command',
    text: 'Lists the custom tools in a folder.',
    facts: [['-u DIRECTORY', 'Required. The folder that contains the tools.'], ['--verbose', 'Shows the full signatures and docstrings.']],
    code: 'agac list-udfs -u ./tools', language: 'bash',
    to: `${REF}/cli/tools`, related: ['impl', 'kind'], keywords: 'function python custom',
  },
  {
    kind: 'command', name: 'agac mcp', summary: 'Let an AI assistant use your workflows', where: 'Command',
    text: 'Starts an MCP server. An assistant can then validate, run, retry and inspect workflows.',
    facts: [['--allow-real-runs', 'Permits runs that call models and cost money.'], ['--project DIRECTORY', 'The project to serve.']],
    code: 'agac mcp --project .', language: 'bash',
    to: `${REF}/cli/mcp`, related: ['agac skills', 'mcp_servers'], keywords: 'claude cursor assistant',
  },
  {
    kind: 'command', name: 'agac skills', summary: 'Teach an AI assistant about Agent Actions', where: 'Command',
    text: 'Installs bundled knowledge for an AI coding assistant.',
    facts: [['--claude', 'Installs for Claude Code.'], ['--codex', 'Installs for OpenAI Codex.']],
    code: 'agac skills install --claude', language: 'bash',
    to: `${REF}/cli/skills`, related: ['agac mcp'], keywords: 'assistant coding',
  },

  {
    kind: 'problem', name: 'No records reached the final output', summary: 'A run completed, but wrote nothing', where: 'Warning from agac run',
    text: 'Each record was filtered, skipped or failed before it got to the final action.',
    facts: [['First step', 'Run the command below to see where the records stopped.'], ['One cause', 'A guard that is false for every record.']],
    code: 'agac dispositions -w my_workflow', language: 'bash',
    to: `${REF}/cli/run`, related: ['guard', 'agac dispositions'], keywords: 'empty nothing missing zero',
  },
  {
    kind: 'problem', name: 'has no context_scope', summary: 'An action does not declare its data', where: 'Pre-flight error',
    text: 'Every action must declare its data with observe, passthrough or drop.',
    facts: [['Correction', 'Add a context_scope to the action.']],
    code: 'context_scope:\n  observe: [source.*]', language: 'yaml',
    to: `${REF}/context/context-scope`, related: ['context_scope', 'agac inspect'], keywords: 'missing error',
  },
  {
    kind: 'problem', name: 'bare identifier', summary: 'A guard compares a field with an unquoted word', where: 'Pre-flight error',
    text: 'A word with no quotes is not a string. The pre-flight check refuses it.',
    facts: [['Refused', 'status == approved'], ['Correct', 'status == "approved"']],
    code: 'guard:\n  condition: \'review_report.hitl_status == "approved"\'', language: 'yaml',
    to: `${REF}/execution/guards#unquoted-string-literals`, related: ['guard', 'agac inspect'], keywords: 'quotes string error',
  },
  {
    kind: 'problem', name: 'G002', summary: 'A guard could not examine a record', where: 'Event in agent_io/logs/errors.json',
    text: 'The evaluation of a guard failed for a record. A missing field is one cause.',
    facts: [['Missing field', 'on_false decides the result.'], ['Other data error', 'The record passes, unless passthrough_on_error is false.']],
    code: 'guard:\n  condition: \'upstream_action.passes_filter == true\'\n  passthrough_on_error: false', language: 'yaml',
    to: `${REF}/execution/guards#error-handling`, related: ['guard', 'on_false'], keywords: 'error log',
  },
  {
    kind: 'problem', name: 'SchemaValidationError', summary: 'A tool returned data that its schema refuses', where: 'Error from a run',
    text: 'The framework checks each item that a tool returns. The message names the item, the field and the type.',
    facts: [['is not of type', 'Return the declared type, or change the schema.'], ['was unexpected', 'Declare the field, or do not return it.'], ['is a required property', 'Return the field.']],
    code: "Output schema validation failed for UDF 'add_reply_text' (item 0)\nat target_word_counts -> reply_words: 18 is not of type 'string'", language: 'text',
    to: '/docs/guides/troubleshooting#schemavalidationerror', related: ['schema', 'impl'], keywords: 'udf type',
  },
  {
    kind: 'problem', name: 'RecordContextError', summary: 'An upstream field is missing from a record', where: 'Error from a run',
    text: 'An action reads a field that the upstream action did not store for this record. The record fails, and the other records continue.',
    facts: [['Sometimes absent', 'Add ? to the field to make it optional.'], ['Bad model output', 'Add expect to the upstream action.']],
    code: 'context_scope:\n  observe:\n    - draft_reply.reply?', language: 'yaml',
    to: '/docs/guides/troubleshooting#recordcontexterror-record-namespace', related: ['context_scope', 'expect'], keywords: 'namespace null optional',
  },
  {
    kind: 'problem', name: 'Template rendering failed', summary: 'A prompt names a field that does not exist', where: 'Error from a run',
    text: 'The message shows the available fields. It suggests a name if one is similar.',
    facts: [['Check', 'The spelling of the field.'], ['Check', 'That dependencies lists the action.'], ['Check', 'That the action produces the field.']],
    code: "Field 'ticket_type' in namespace: NO\nAvailable in 'classify': ticket_category, priority_level, tags\n\nDid you mean 'classify.ticket_category'?", language: 'text',
    to: '/docs/guides/troubleshooting#template-variable-error', related: ['prompt', 'context_scope', 'agac schema'], keywords: 'jinja variable undefined',
  },
];
