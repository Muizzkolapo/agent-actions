// ─── Types ──────────────────────────────────────────────────────────────────

export type WorkflowStatus = "running" | "completed" | "failed" | "paused"
export type ActionType = "llm" | "tool" | "hitl"
export type RunStatus = "PAUSED" | "FAILED" | "SUCCESS" | "running"

export interface Stats {
  total_workflows: number
  total_actions: number
  llm_actions: number
  tool_actions: number
  hitl_actions?: number
  total_prompts: number
  total_schemas: number
  total_tool_functions: number
  total_runs: number
  validation_errors: number
  validation_warnings: number
  runtime_errors: number
  runtime_warnings: number
}

export interface WorkflowDefaults {
  model_vendor: string | null
  model_name: string | null
  json_mode: boolean | null
  granularity: string
  run_mode: string | null
}

export interface Workflow {
  id: string
  name: string
  version: string
  description: string
  path: string
  defaults: WorkflowDefaults
  actionCount: number
  llmCount: number
  toolCount: number
  /** Human review (`kind: hitl`) actions: neither a model nor code answers them. */
  reviewCount: number
  levels: string[][]
  manifestStatus: WorkflowStatus
  readme: string | null
}

export interface ActionMetrics {
  execution_time: number | null
  tokens: { prompt_tokens?: number; completion_tokens?: number }
  success_count: number
  failed_count: number
  filtered_count: number
  skipped_count: number
  exhausted_count: number
  latency_ms: number
  provider: string | null
  model: string | null
  cache_miss_count: number
}

export interface OutputField {
  name: string
  type: unknown
  description?: string
}

export interface Action {
  wf: string
  type: ActionType
  deps: string[]
  schema: string | null
  intent: string
  guard: { condition: string; on_false: string } | null
  prompt: string | null
  promptName: string | null
  impl?: string
  toolFunction?: { signature: string; docstring: string; file: string; sourceCode?: string }
  metrics: ActionMetrics
  // Lineage fields
  inputs: string[]
  outputs: string[]
  outputFields: OutputField[]
  drops: string[]
  observe: string[]
  model?: string
  provider?: string
}

export interface Run {
  id: string
  label: string | null
  wf: string
  status: RunStatus
  started: string
  ended?: string
  duration: number
  total: number
  /** `successful_actions`: the successes this run passed and the ones it kept. */
  success: number
  /** The actions the run finished, which `passed`, `kept`, `partial`, `failed` and `skipped` split. */
  done: number
  /** Successes this run ran. */
  passed: number
  /** Actions an earlier run completed, which this run kept, whatever their status. */
  kept: number
  /** Kept actions that completed with failed records: part of `kept`. */
  keptPartial: number
  /** Actions this run ran that completed with failed records. */
  partial: number
  failed: number
  skipped: number
  /** Actions the run ran: the ones it tracked, less those kept from an earlier run or skipped. */
  ran: number
  tokens: number
  error?: string | null
  actions: Record<string, { status: string; dur: number; type: string; model?: string; vendor?: string; impl?: string; started?: string; ended?: string; skipReason?: string; error?: string }>
}

export interface Schema {
  id: string
  fields: string[] | number
  types: string[]
  source: string
  usedBy: { workflow: string; action: string }[]
}

export interface Prompt {
  id: string
  name: string
  source: string
  length: string
  usedBy: { workflow: string; action: string }[]
  preview: string
  content: string
}

export interface ToolFunction {
  name: string
  sig: string
  udf: boolean
  found: boolean
  file: string
  sourceCode?: string
}

export interface ValidationMessage {
  text: string
  count: number
  firstSeen: string
  lastSeen: string
}

export interface ValidationGroup {
  target: string
  count: number
  sample: string
  distinctCount: number
  timestamps: string[]
  messages: ValidationMessage[]
}

// Data Explorer types (populated from catalog.json workflow_data)
export interface DataNode {
  id: string             // "workflow.action_name"
  node: string           // "extract_raw_qa_3"
  workflow: string        // "my_workflow"
  recordCount: number
  files: string[]
  preview: Record<string, unknown>[]
}

export interface WorkflowDataSummary {
  workflow: string
  dbSize: string
  sourceCount: number
  targetCount: number
  nodes: DataNode[]
}

// ─── Event stream (catalog.json logs.events) ─────────────────────────────

export type EventLevel = "error" | "warn" | "info" | "debug"

/** One row of the NDJSON the logging subsystem writes, as the catalog carries it. */
export interface LogEvent {
  id: string
  seq: number
  eventType: string
  code: string
  level: EventLevel
  category: string
  message: string
  /** Framework mechanics. The console hides these unless the run is verbose. */
  diagnostic: boolean
  /** From the log of an earlier run. Logs shows it; no issue count of a workflow
   *  or an action includes it, since those describe the latest run. */
  earlierRun: boolean
  timestamp: string
  /** From data.action_name, or meta.action_name when the emit site set it there. */
  actionName: string | null
  invocationId: string | null
  correlationId: string | null
  workflow: string | null
  data: Record<string, unknown>
}
