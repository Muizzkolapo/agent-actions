"use client"

import { useMemo, useState } from "react"
import { useCatalogData } from "@/lib/catalog-context"
import { EM_DASH, fmtClock, fmtSeconds, fmtTimestampShort } from "@/lib/format"
import {
  Card,
  EarlierRunTag,
  EmptyState,
  Kbd,
  PageTitle,
  runIdTail,
  SearchInput,
  Segmented,
  TypeTag,
  issueCounts,
} from "@/components/graphite"
import type { LogsIntent } from "@/components/screens/logs-screen"
import type { Action, LogEvent, Run } from "@/lib/mock-data"

type SortKey = "issues" | "dur" | "wf" | "name"

const PLACEMENTS_SHOWN = 8
const SCHEMAS_SHOWN = 4

/** *names*, the first two of them and how many more. */
function someNames(names: string[]): string {
  return names.length > 2 ? `${names.slice(0, 2).join(", ")} +${names.length - 2}` : names.join(", ")
}
const EVENTS_SHOWN = 4

const LEVEL_RANK: Record<string, number> = { error: 0, warn: 1, info: 2, debug: 3 }

/** A record's error names the record last ("… (record 1a2b3c4d)"); without it, the same
 *  failure on every record reads as one line. */
const withoutRecord = (message: string) => message.replace(/ \(record [0-9a-f]+\)$/, "")

/** The events an action's panel shows: problems first, framework mechanics last, and a
 *  line repeated across records or runs once, with its count. *events* is newest first. */
function recentEvents(events: LogEvent[]): { event: LogEvent; message: string; count: number }[] {
  const groups = new Map<string, { event: LogEvent; message: string; count: number }>()
  for (const e of events) {
    const message = withoutRecord(e.message)
    const key = `${e.level}|${e.code}|${message}`
    const group = groups.get(key)
    if (group) group.count += 1
    else groups.set(key, { event: e, message, count: 1 })
  }
  for (const group of groups.values()) {
    if (group.count === 1) group.message = group.event.message
  }
  // Framework mechanics go after every other event, whatever their level: a per-item
  // diagnostic error line would otherwise fill the panel ahead of a real warning.
  const rank = (e: LogEvent) => (e.diagnostic ? 4 : 0) + (LEVEL_RANK[e.level] ?? 2)
  return [...groups.values()]
    .sort((x, y) => rank(x.event) - rank(y.event) || y.event.timestamp.localeCompare(x.event.timestamp))
    .slice(0, EVENTS_SHOWN)
}

/** What this action looks like inside the workflow scope the reader has chosen. */
function scopeOf(entry: ActionEntry, workflow: string) {
  const events =
    workflow === "all" ? entry.events : (entry.eventsByWf.get(workflow) ?? [])
  return { events, ...issueCounts(events) }
}

interface Member {
  key: string
  name: string
  wf: string
  /** Placements can name different schemas, such as one per version (`score_${rater}`). */
  schema: string | null
  outputs: string[]
  sec: number | null
  running: boolean
  /** The newest run that ran this placement, and how it ended there. */
  lastRun: Run | null
  lastOutcome: Outcome | null
}

/** How a run ended an action: `partial` is completed with some records failed. */
type Outcome = "success" | "partial" | "failed"

interface ActionEntry {
  name: string
  type: "llm" | "tool" | "hitl" | null
  wfs: string[]
  /** The schemas its placements name, each once, in placement order. */
  schemas: string[]
  deps: number | null
  guard: boolean
  intent: string
  impl?: string
  promptName: string | null
  members: Member[]
  /** Events per workflow: two workflows can each declare an action of this name,
   *  and showing one's failures against the other is how a reader is misled. */
  eventsByWf: Map<string, LogEvent[]>
  events: LogEvent[]
  errors: number
  warnings: number
  running: boolean
  sec: number | null
  source: string
  sample: Action
}

/** The colour of an action's duration bar: a model call, code, or a person's review. */
function barColor(type: ActionEntry["type"]): string {
  return type === "tool" ? "bg-tool" : type === "hitl" ? "bg-warning" : "bg-llm"
}


/** Fan-out placements (extract_1..3) collapse onto their base definition. */
const baseName = (name: string) => name.replace(/_\d+$/, "")

function buildCatalog(
  actions: Record<string, Action>,
  events: LogEvent[],
  runs: Run[],
): ActionEntry[] {
  // Keyed by workflow: an action named `extract` running in one workflow says
  // nothing about the `extract` of another.
  const running = new Set<string>()
  for (const run of runs) {
    if (run.status !== "running") continue
    for (const [name, a] of Object.entries(run.actions)) {
      if (a.status === "running") running.add(`${run.wf}/${name}`)
    }
  }

  // The newest run that ran each placement, from the run history: the event log may not
  // hold that run (a later run kept the action, or did not reach it).
  const lastRan = new Map<string, { sec: number; outcome: Outcome; run: Run }>()
  for (const run of [...runs].sort((x, y) => y.started.localeCompare(x.started))) {
    for (const [name, a] of Object.entries(run.actions)) {
      const key = `${run.wf}/${name}`
      const status = a.status?.toLowerCase()
      if (lastRan.has(key) || status === "running" || status === "skipped") continue
      // A skip reason marks an action the run did not run: kept, or passed by a WHERE clause.
      if (a.skipReason) continue
      const outcome: Outcome = status === "failed" ? "failed" : status === "partial" ? "partial" : "success"
      lastRan.set(key, { sec: a.dur, outcome, run })
    }
  }

  const byBase = new Map<string, ActionEntry>()
  for (const [key, a] of Object.entries(actions)) {
    const name = key.split("/").pop() ?? key
    const base = baseName(name)
    let entry = byBase.get(base)
    if (!entry) {
      entry = {
        name: base,
        type: a.type,
        wfs: [],
        schemas: [],
        deps: a.deps.length,
        guard: Boolean(a.guard),
        intent: a.intent,
        impl: a.impl,
        promptName: a.promptName,
        members: [],
        eventsByWf: new Map(),
        events: [],
        errors: 0,
        warnings: 0,
        running: false,
        sec: null,
        source: "",
        sample: a,
      }
      byBase.set(base, entry)
    }
    if (a.schema && !entry.schemas.includes(a.schema)) entry.schemas.push(a.schema)
    if (!entry.intent) entry.intent = a.intent
    if (!entry.impl) entry.impl = a.impl
    if (!entry.promptName) entry.promptName = a.promptName
    entry.guard = entry.guard || Boolean(a.guard)
    if (!entry.wfs.includes(a.wf)) entry.wfs.push(a.wf)
    const last = lastRan.get(`${a.wf}/${name}`)
    entry.members.push({
      key,
      name,
      wf: a.wf,
      schema: a.schema,
      outputs: a.outputs,
      sec: last ? last.sec : a.metrics.execution_time,
      running: running.has(`${a.wf}/${name}`),
      lastRun: last?.run ?? null,
      lastOutcome: last?.outcome ?? null,
    })
  }

  for (const e of events) {
    if (!e.actionName || !e.workflow) continue
    const entry = byBase.get(baseName(e.actionName))
    if (!entry || !entry.wfs.includes(e.workflow)) continue
    const forWf = entry.eventsByWf.get(e.workflow)
    if (forWf) forWf.push(e)
    else entry.eventsByWf.set(e.workflow, [e])
  }

  for (const entry of byBase.values()) {
    for (const list of entry.eventsByWf.values()) {
      list.sort((a, b) => b.timestamp.localeCompare(a.timestamp))
    }
    entry.events = [...entry.eventsByWf.values()]
      .flat()
      .sort((a, b) => b.timestamp.localeCompare(a.timestamp))
    const { errors, warnings } = issueCounts(entry.events)
    entry.errors = errors
    entry.warnings = warnings
    entry.running = entry.members.some((m) => m.running)
    const timed = entry.members.map((m) => m.sec).filter((s): s is number => s != null && s > 0)
    entry.sec = timed.length ? Math.max(...timed) : null
    const lastRun = entry.members[0]?.lastRun
    entry.source =
      entry.members.length > 1
        ? `wall, ×${entry.members.length} placements`
        : lastRun
          ? `${lastRun.label ?? runIdTail(lastRun.id)} · ${fmtTimestampShort(lastRun.started)}`
          : "last recorded run"
  }

  return [...byBase.values()]
}

export function ActionsScreen({ onOpenLogs }: { onOpenLogs: (intent: LogsIntent) => void }) {
  const { actions, logEvents, runs, workflows } = useCatalogData()
  const [search, setSearch] = useState("")
  const [type, setType] = useState("all")
  const [workflow, setWorkflow] = useState("all")
  const [sort, setSort] = useState<SortKey>("issues")
  const [issuesOnly, setIssuesOnly] = useState(false)
  const [selectedName, setSelectedName] = useState<string | null>(null)

  const catalog = useMemo(() => buildCatalog(actions, logEvents, runs), [actions, logEvents, runs])

  const scoped = useMemo(() => {
    const q = search.trim().toLowerCase()
    return catalog.filter((c) => {
      if (workflow !== "all" && !c.wfs.includes(workflow)) return false
      if (issuesOnly && scopeOf(c, workflow).errors + scopeOf(c, workflow).warnings === 0)
        return false
      if (!q) return true
      return [c.name, c.intent, ...c.schemas, c.impl, c.wfs.join(" ")].join(" ").toLowerCase().includes(q)
    })
  }, [catalog, search, workflow, issuesOnly])

  const rows = useMemo(() => {
    const list = scoped.filter((c) => type === "all" || c.type === type)
    const issuesOf = (c: ActionEntry) => scopeOf(c, workflow)
    const sorters: Record<SortKey, (a: ActionEntry, b: ActionEntry) => number> = {
      issues: (a, b) =>
        issuesOf(b).errors - issuesOf(a).errors ||
        issuesOf(b).warnings - issuesOf(a).warnings ||
        Number(b.running) - Number(a.running) ||
        a.name.localeCompare(b.name),
      dur: (a, b) => (b.sec ?? -1) - (a.sec ?? -1),
      wf: (a, b) => b.wfs.length - a.wfs.length || a.name.localeCompare(b.name),
      name: (a, b) => a.name.localeCompare(b.name),
    }
    return [...list].sort(sorters[sort])
  }, [scoped, type, sort, workflow])

  const selected = rows.find((c) => c.name === selectedName) ?? rows[0] ?? null
  const maxSec = Math.max(1, ...catalog.map((c) => c.sec ?? 0))
  const placements = Object.keys(actions).length

  const runningNow = catalog.find((c) => c.running) ?? null
  const slowest = [...catalog].filter((c) => !c.running && c.sec != null).sort((a, b) => b.sec! - a.sec!)[0] ?? null
  const withIssues = catalog.filter((c) => scopeOf(c, workflow).errors + scopeOf(c, workflow).warnings > 0)

  const typeTabs = [
    { value: "all", label: "All", count: scoped.length },
    { value: "llm", label: "LLM", count: scoped.filter((c) => c.type === "llm").length },
    { value: "tool", label: "Tool", count: scoped.filter((c) => c.type === "tool").length },
    { value: "hitl", label: "Review", count: scoped.filter((c) => c.type === "hitl").length },
    // Shown while selected, so a filter that leaves no review action does not hide the tab in use.
  ].filter((t) => t.value !== "hitl" || t.count > 0 || type === "hitl")

  const filtersActive = search !== "" || type !== "all" || workflow !== "all" || issuesOnly

  return (
    <div className="flex max-w-[1280px] animate-view-in flex-col gap-4">
      <PageTitle
        title="All Actions"
        subtitle={`${catalog.length} distinct actions in loaded configs · ${placements} placements across ${workflows.length} workflows`}
      />

      <div className="grid grid-cols-[repeat(auto-fit,minmax(210px,1fr))] gap-2.5">
        <SummaryCard
          label="Running now"
          onClick={() => runningNow && setSelectedName(runningNow.name)}
          value={runningNow ? runningNow.name : "nothing running"}
          valueClass={runningNow ? "text-accent-t" : "text-muted-foreground"}
          dot={runningNow ? "bg-info" : undefined}
          sub={runningNow ? `${runningNow.members.length} placement(s)` : "no in-flight run"}
        />
        <SummaryCard
          label="Slowest recorded"
          onClick={() => slowest && setSelectedName(slowest.name)}
          value={slowest ? slowest.name : EM_DASH}
          sub={slowest ? fmtSeconds(slowest.sec) : "no timings recorded"}
        />
        <SummaryCard
          label="With errors or warnings"
          onClick={() => setIssuesOnly(true)}
          value={withIssues.length ? String(withIssues.length) : "0"}
          valueClass={withIssues.length ? "text-warning-t" : "text-foreground"}
          sub={`${withIssues.reduce((n, c) => n + scopeOf(c, workflow).errors, 0)} err · ${withIssues.reduce((n, c) => n + scopeOf(c, workflow).warnings, 0)} warn`}
        />
      </div>

      <div className="flex flex-wrap items-center gap-2.5">
        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Search name, intent, schema, tool or workflow…"
          className="min-w-[200px] flex-1"
        />
        <Segmented options={typeTabs} value={type} onChange={setType} />
        <select
          value={workflow}
          onChange={(e) => setWorkflow(e.target.value)}
          aria-label="Workflow"
          className="max-w-[180px] cursor-pointer rounded-control border border-border bg-surface px-2.5 py-[7px] font-mono text-[11.5px] text-foreground-2 outline-none"
        >
          <option value="all">all workflows</option>
          {workflows.map((w) => (
            <option key={w.id} value={w.id}>{w.name}</option>
          ))}
        </select>
        <select
          value={sort}
          onChange={(e) => setSort(e.target.value as SortKey)}
          title="Sort"
          className="cursor-pointer rounded-control border border-border bg-surface px-2.5 py-[7px] text-[11.5px] text-foreground-2 outline-none"
        >
          <option value="issues">Sort: issues first</option>
          <option value="dur">Sort: slowest</option>
          <option value="wf">Sort: most reused</option>
          <option value="name">Sort: name</option>
        </select>
        <button
          onClick={() => setIssuesOnly((v) => !v)}
          aria-pressed={issuesOnly}
          className={`shrink-0 rounded-control border border-border px-2.5 py-[7px] text-[11.5px] ${
            issuesOnly ? "bg-accent-a12 text-accent-t" : "bg-surface text-muted-foreground"
          }`}
        >
          Issues only
        </button>
      </div>

      <div className="flex flex-wrap items-start gap-3.5">
        <Card className="min-w-0 flex-[1_1_520px]">
          <div className="grid grid-cols-[44px_minmax(0,1fr)_40px_116px_40px] gap-2.5 bg-surface-2 px-3.5 py-2 text-xs font-medium text-muted-foreground">
            <span>Type</span>
            <span>Action</span>
            <span className="text-right">WFs</span>
            <span>Last run</span>
            <span className="text-right">Issues</span>
          </div>
          {rows.map((c) => (
            <button
              key={c.name}
              onClick={() => setSelectedName(c.name)}
              className={`grid w-full grid-cols-[44px_minmax(0,1fr)_40px_116px_40px] items-center gap-2.5 border-t border-border-soft px-3.5 py-2 text-left hover:bg-hover ${
                selected?.name === c.name ? "bg-accent-a12" : ""
              }`}
            >
              <TypeTag type={c.type ?? ""} />
              <span className="min-w-0">
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate font-mono text-xs text-foreground">{c.name}</span>
                  {c.members.length > 1 && (
                    <span
                      title="Placements across workflows and fan-outs"
                      className="shrink-0 rounded-sm border border-border-2 px-1 font-mono text-[9.5px] text-foreground-3"
                    >
                      ×{c.members.length}
                    </span>
                  )}
                  {c.guard && (
                    <span
                      title="Has a guard condition"
                      className="shrink-0 rounded-sm border border-border-2 px-1 font-mono text-[9.5px] text-foreground-3"
                    >
                      guard
                    </span>
                  )}
                </span>
                <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                  {c.intent || (c.impl ? `${c.impl}()` : "No intent in loaded config")}
                </span>
              </span>
              <span className="text-right font-mono text-[11px] text-foreground-3">{c.wfs.length}</span>
              <span className="flex flex-col gap-1">
                <span className={`font-mono text-[10.5px] ${c.running ? "text-info-t" : c.sec != null ? "text-foreground-3" : "text-muted-2"}`}>
                  {c.running ? `${fmtSeconds(c.sec)}…` : fmtSeconds(c.sec)}
                </span>
                <span className="h-[3px] overflow-hidden rounded-sm bg-surface-2">
                  <span
                    className={`block h-full rounded-sm ${c.running ? "bg-info" : barColor(c.type)}`}
                    style={{
                      width: c.sec
                        ? `${Math.max(3, (Math.log1p(c.sec) / Math.log1p(maxSec)) * 100).toFixed(1)}%`
                        : "0%",
                    }}
                  />
                </span>
              </span>
              <span className="flex justify-end">
                {scopeOf(c, workflow).errors + scopeOf(c, workflow).warnings > 0 ? (
                  <span
                    className={`rounded-sm px-1.5 py-px font-mono text-[10px] font-bold ${
                      scopeOf(c, workflow).errors
                        ? "bg-danger-a12 text-danger-t"
                        : "bg-warning-a12 text-warning-t"
                    }`}
                  >
                    {scopeOf(c, workflow).errors + scopeOf(c, workflow).warnings}
                  </span>
                ) : (
                  <span className="font-mono text-[11px] text-muted-2">{EM_DASH}</span>
                )}
              </span>
            </button>
          ))}
          {rows.length === 0 && (
            <EmptyState
              message="No actions match these filters"
              actionLabel={filtersActive ? "Clear filters" : undefined}
              onAction={
                filtersActive
                  ? () => { setSearch(""); setType("all"); setWorkflow("all"); setIssuesOnly(false) }
                  : undefined
              }
            />
          )}
          <div className="flex items-center gap-3 border-t border-border-soft px-3.5 py-2 text-[10.5px] text-muted-foreground">
            <span className="flex items-center gap-1"><Kbd>j</Kbd><Kbd>k</Kbd>move</span>
            <span className="flex-1" />
            <span className="font-mono">{rows.length.toLocaleString()} shown</span>
          </div>
        </Card>

        {selected && (
          <ActionDetailPanel
            entry={selected}
            scope={workflow}
            workflowCount={workflows.length}
            onOpenLogs={onOpenLogs}
          />
        )}
      </div>
    </div>
  )
}

function SummaryCard({
  label,
  value,
  valueClass = "text-foreground",
  dot,
  sub,
  onClick,
}: {
  label: string
  value: string
  valueClass?: string
  dot?: string
  sub: string
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      className="rounded-card border border-border bg-surface px-4 py-3 text-left hover:border-border-2"
    >
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className="mt-2 flex items-center gap-2">
        {dot && <span className={`h-[7px] w-[7px] shrink-0 animate-breathe rounded-pill ${dot}`} />}
        <span className={`truncate font-mono text-[13px] ${valueClass}`}>{value}</span>
      </div>
      <div className="mt-1 font-mono text-[11px] text-muted-foreground">{sub}</div>
    </button>
  )
}

function ActionDetailPanel({
  entry,
  scope,
  workflowCount,
  onOpenLogs,
}: {
  entry: ActionEntry
  scope: string
  workflowCount: number
  onOpenLogs: (intent: LogsIntent) => void
}) {
  const a = entry.sample
  const { events, errors, warnings } = scopeOf(entry, scope)
  // How the placements in the chosen workflow ended their last runs; one failed placement
  // of several says how many.
  const placed = scope === "all" ? entry.members : entry.members.filter((m) => m.wf === scope)
  const ended = (outcome: Outcome) => placed.filter((m) => m.lastOutcome === outcome).length
  const ofPlaced = (n: number) => (placed.length > 1 ? ` (${n} of ${placed.length})` : "")
  const failed = ended("failed")
  const partial = ended("partial")
  const schemas = [...new Set(placed.map((m) => m.schema).filter((s): s is string => Boolean(s)))]
  // Placements that name different schemas write different fields: one row per set of
  // outputs, named by the placements that write it.
  const writers = new Map<string, string[]>()
  for (const m of placed) {
    if (!m.outputs.length) continue
    const outputs = m.outputs.join(", ")
    const names = writers.get(outputs) ?? []
    if (!names.includes(m.name)) names.push(m.name)
    writers.set(outputs, names)
  }
  const outputRows: [string, string][] = [...writers].map(([outputs, names]) => [
    writers.size > 1 ? `outputs · ${someNames(names)}` : "outputs",
    outputs,
  ])
  const status = entry.running
    ? { label: "running", text: "text-info-t", dot: "bg-info" }
    : errors > 0
      ? { label: "errors in window", text: "text-danger-t", dot: "bg-danger" }
      : failed > 0
        ? { label: `failed last${ofPlaced(failed)}`, text: "text-danger-t", dot: "bg-danger" }
        : partial > 0
          ? { label: `records failed last${ofPlaced(partial)}`, text: "text-warning-t", dot: "bg-warning" }
          : placed.some((m) => m.sec != null)
            ? { label: "succeeded last", text: "text-success-t", dot: "bg-success" }
            : { label: "not in loaded runs", text: "text-muted-foreground", dot: "bg-muted-2" }

  const memberMax = Math.max(1, ...entry.members.map((m) => m.sec ?? 0))
  // A widely reused action has dozens of placements; the slow ones are the story.
  const shownMembers = [...entry.members]
    .sort((a, b) => Number(b.running) - Number(a.running) || (b.sec ?? -1) - (a.sec ?? -1))
    .slice(0, PLACEMENTS_SHOWN)

  const known = (v: string | undefined, skip: string[] = []) =>
    v && v !== "unknown" && !skip.includes(v) ? v : null
  const model = known(a.model)
  const provider = known(a.provider, [entry.type ?? ""])

  const config: [string, string][] = [
    ["kind", entry.type ?? EM_DASH],
    ...(model ? ([["model", model]] as [string, string][]) : []),
    ...(provider ? ([["provider", provider]] as [string, string][]) : []),
    ...(entry.impl ? ([["function", `${entry.impl}()`]] as [string, string][]) : []),
    ...(a.guard ? ([["guard on_false", a.guard.on_false]] as [string, string][]) : []),
    ...(a.inputs.length ? ([["inputs", a.inputs.join(", ")]] as [string, string][]) : []),
    ...outputRows,
    ...(a.drops.length ? ([["drops", a.drops.join(", ")]] as [string, string][]) : []),
    ...(a.observe.length ? ([["observe", a.observe.join(", ")]] as [string, string][]) : []),
  ]

  return (
    <div className="sticky top-0 flex min-w-0 max-w-[480px] flex-[1_1_360px] animate-panel-in flex-col rounded-card border border-border bg-surface">
      <div className="flex flex-col gap-2 border-b border-border-soft px-[18px] pb-3.5 pt-4">
        <div className="flex flex-wrap items-center gap-2">
          <TypeTag type={entry.type ?? ""} />
          <span className={`flex items-center gap-1.5 text-[11px] ${status.text}`}>
            <span className={`h-1.5 w-1.5 rounded-pill ${status.dot}`} />
            {status.label}
          </span>
        </div>
        <div className="overflow-x-auto whitespace-nowrap font-mono text-base font-semibold">{entry.name}</div>
        <p className="m-0 text-[12.5px] leading-[1.5] text-foreground-3 [text-wrap:pretty]">
          {entry.intent || "No intent declared in the loaded workflow configs."}
        </p>
      </div>

      <div className="grid grid-cols-3 border-b border-border-soft">
        <PanelStat
          label="Last run"
          value={entry.running ? `${fmtSeconds(entry.sec)}…` : fmtSeconds(entry.sec)}
          sub={entry.sec != null ? entry.source : "no run data"}
        />
        <PanelStat label="Workflows" value={String(entry.wfs.length)} sub={`of ${workflowCount}`} />
        <PanelStat
          label="Issues"
          value={String(errors + warnings)}
          valueClass={errors ? "text-danger-t" : warnings ? "text-warning-t" : "text-foreground"}
          sub={errors + warnings ? `${errors} err · ${warnings} warn` : "in loaded window"}
          last
        />
      </div>

      <div className="flex flex-col gap-4 px-[18px] py-3.5">
        <div className="flex flex-wrap gap-[18px]">
          <div className="flex min-w-0 flex-col gap-1.5">
            <div className="text-xs font-medium text-muted-foreground">
              {entry.type === "llm" ? "Prompt" : entry.type === "hitl" ? "Answered by" : "Implementation"}
            </div>
            <span className="whitespace-nowrap font-mono text-[11px] text-accent-t">
              {entry.type === "llm"
                ? (entry.promptName ?? "inline")
                : entry.type === "hitl"
                  ? "a person (review page)"
                  : entry.impl
                    ? `${entry.impl}()`
                    : "not resolved"}
            </span>
          </div>
          <div className="flex min-w-0 flex-col gap-1.5">
            <div className="text-xs font-medium text-muted-foreground">Output schema</div>
            <span
              title={schemas.join(", ")}
              className={`font-mono text-[11px] ${schemas.length ? "text-accent-t" : "text-muted-foreground"}`}
            >
              {schemas.length === 0
                ? "none"
                : schemas.slice(0, SCHEMAS_SHOWN).join(" · ") +
                  (schemas.length > SCHEMAS_SHOWN ? ` · +${schemas.length - SCHEMAS_SHOWN} more` : "")}
            </span>
          </div>
          <div className="flex flex-col gap-1.5">
            <div className="text-xs font-medium text-muted-foreground">Deps</div>
            <span className="font-mono text-[11px] text-foreground-3">
              {entry.deps === 0 ? "root" : String(entry.deps ?? EM_DASH)}
            </span>
          </div>
        </div>

        {entry.members.length > 1 && (
          <div className="flex flex-col gap-2">
            <div className="flex items-baseline gap-2">
              <span className="text-xs font-medium text-muted-foreground">Placements</span>
              <span className="font-mono text-[10px] text-muted-foreground">
                {entry.members.length} total, slowest first
              </span>
            </div>
            {shownMembers.map((m) => (
              <div key={m.key} className="grid grid-cols-[minmax(0,1fr)_88px_62px] items-center gap-2.5">
                <span
                  title={m.key}
                  className={`truncate font-mono text-[11px] ${m.running ? "text-info-t" : "text-foreground-2"}`}
                >
                  {m.wf}/{m.name}
                </span>
                <span className="h-[5px] overflow-hidden rounded-sm bg-surface-2">
                  <span
                    className={`block h-full rounded-sm ${m.running ? "bg-info" : barColor(entry.type)}`}
                    style={{ width: `${Math.max(2, ((m.sec ?? 0) / memberMax) * 100).toFixed(1)}%` }}
                  />
                </span>
                <span className={`text-right font-mono text-[10.5px] ${m.running ? "text-info-t" : "text-muted-foreground"}`}>
                  {m.running ? `${fmtSeconds(m.sec)}…` : fmtSeconds(m.sec)}
                </span>
              </div>
            ))}
            {entry.members.length > shownMembers.length && (
              <span className="font-mono text-[10.5px] text-muted-foreground">
                +{entry.members.length - shownMembers.length} more
              </span>
            )}
          </div>
        )}

        <div className="flex flex-col gap-2">
          <div className="text-xs font-medium text-muted-foreground">Used in</div>
          <div className="flex flex-wrap gap-1.5">
            {entry.wfs.map((w) => (
              <span
                key={w}
                className="flex items-center gap-1.5 whitespace-nowrap rounded-control border border-border bg-surface px-2 py-1 font-mono text-[10.5px] text-foreground-2"
              >
                {w}
              </span>
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-muted-foreground">Recent events</span>
            <span className="text-[10.5px] text-muted-2">problems first</span>
            <span className="flex-1" />
            {events.length > 0 && (
              <button
                onClick={() => onOpenLogs({ q: entry.name })}
                className="border-0 bg-transparent p-0 text-[11px] text-accent-t hover:underline"
              >
                All in Logs →
              </button>
            )}
          </div>
          {recentEvents(events).map(({ event: e, message, count }) => (
            <button
              key={e.id}
              onClick={() => onOpenLogs({ q: entry.name })}
              title="Open in Logs"
              className="flex w-full flex-col gap-1 rounded-control border border-border-soft bg-well px-2.5 py-2 text-left hover:border-border-2"
            >
              <span className="flex items-center gap-2 font-mono text-[10.5px] text-muted-foreground">
                <span className={e.level === "error" ? "text-danger-t" : e.level === "warn" ? "text-warning-t" : "text-foreground-3"}>
                  {e.level.toUpperCase()}
                </span>
                <span>{e.code}</span>
                {count > 1 && <span title={`${count} times in the loaded window`}>×{count}</span>}
                {e.earlierRun && <EarlierRunTag />}
                <span className="flex-1" />
                <span>{fmtClock(e.timestamp)}</span>
              </span>
              <span className="line-clamp-2 text-[11.5px] leading-[1.45] text-foreground-2 [overflow-wrap:anywhere]">{message}</span>
            </button>
          ))}
          {events.length === 0 && (
            <span className="text-[11.5px] text-muted-foreground">No events for this action in the loaded window.</span>
          )}
        </div>

        {a.guard && (
          <div className="flex flex-col gap-2">
            <div className="text-xs font-medium text-muted-foreground">Guard</div>
            <div className="rounded-control border border-border-soft bg-well px-2.5 py-2 font-mono text-[11px] leading-[1.5] text-warning-t">
              {a.guard.condition}
            </div>
          </div>
        )}

        <div className="flex flex-col overflow-hidden rounded-control border border-border-soft">
          {config.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-3 border-t border-border-soft px-2.5 py-1.5 text-[11px] first:border-t-0">
              <span className="shrink-0 text-muted-foreground">{k}</span>
              <span className="truncate font-mono text-foreground-3">{v}</span>
            </div>
          ))}
        </div>

        {a.toolFunction?.signature && (
          <div className="flex flex-col gap-2">
            <div className="text-xs font-medium text-muted-foreground">Signature</div>
            <div className="overflow-x-auto rounded-control border border-border-soft bg-well px-2.5 py-2 font-mono text-[11px] text-accent-bright">
              {a.toolFunction.signature}
            </div>
            {a.toolFunction.docstring && (
              <p className="m-0 text-[11.5px] leading-[1.5] text-muted-foreground">{a.toolFunction.docstring}</p>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

function PanelStat({
  label,
  value,
  valueClass = "text-foreground",
  sub,
  last = false,
}: {
  label: string
  value: string
  valueClass?: string
  sub: string
  last?: boolean
}) {
  return (
    <div className={`px-[18px] py-2.5 ${last ? "" : "border-r border-border-soft"}`}>
      <div className="text-xs font-medium text-muted-foreground">{label}</div>
      <div className={`mt-1 font-mono text-[15px] ${valueClass}`}>{value}</div>
      <div className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">{sub}</div>
    </div>
  )
}
