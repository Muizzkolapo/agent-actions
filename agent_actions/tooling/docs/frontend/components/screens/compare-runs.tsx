"use client"

import { useEffect, useMemo, useState } from "react"
import { BackButton, Card, CardHeader, EmptyState, PageTitle, StatusBadge, type Tone } from "@/components/graphite"
import type { Run } from "@/lib/mock-data"
import { KEPT_FROM_EARLIER_RUN } from "@/lib/transformers"

/** The ComparisonReport that `agac traces --diff A B --stats --json` prints. */
interface Metric {
  name: string
  kind: "boolean" | "label" | "number" | "text"
  description: string
  pairs: number
  changed: number
  a: number | string | null
  b: number | string | null
  effect: number
  interval: [number, number] | null
  p: number | null
  p_corrected: number | null
  significant: boolean
  note: string | null
  direction: string
  change: "better" | "worse" | "up" | "down" | null
  verdict: "non-inferior" | "inferior" | "inconclusive" | null
  pairs_to_decide: number | null
  detail: Record<string, unknown>
}

export interface ComparisonReport {
  action: string
  a: { name: string; label: string | null }
  b: { name: string; label: string | null }
  pairs: number
  metrics: Metric[]
  skipped: { name: string; reason: string }[]
  min_pairs: number
  alpha: number
  correction: string
  margin: number | null
  note: string | null
}

type State =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "report"; report: ComparisonReport; workflow: string }

/** The records behind one metric, from `/api/compare/records`. */
interface ChangedRecords {
  metric: string
  kind: Metric["kind"]
  pairs: number
  changed: number
  records: { source: string; a: unknown; b: unknown }[]
}

const CHANGE_TONE: Record<string, Tone> = { better: "passed", worse: "failed", up: "running", down: "running" }
const CHANGE_TEXT: Record<string, string> = {
  better: "text-success-t",
  worse: "text-danger-t",
  up: "text-info-t",
  down: "text-info-t",
}
const VERDICT_TONE: Record<string, Tone> = { "non-inferior": "passed", inferior: "failed", inconclusive: "warning" }

const SELECT =
  "h-8 min-w-0 rounded-control border border-border bg-surface px-2 font-mono text-[12px] text-foreground focus:border-accent-a30 focus:outline-none"

/** A run that skipped an action, or kept its earlier output, wrote no traces of it. */
function ran(run: Run, action: string): boolean {
  const entry = run.actions[action]
  return !!entry && entry.status !== "skipped" && entry.skipReason !== KEPT_FROM_EARLIER_RUN
}

export function CompareRuns({ runs, onBack }: { runs: Run[]; onBack: () => void }) {
  const newest = useMemo(() => [...runs].sort((x, y) => y.started.localeCompare(x.started)), [runs])
  const workflows = useMemo(() => [...new Set(newest.map((r) => r.wf))], [newest])
  const [wf, setWf] = useState(workflows[0] ?? "")
  const ofWorkflow = useMemo(() => newest.filter((r) => r.wf === wf), [newest, wf])
  const actions = useMemo(
    () => [...new Set(ofWorkflow.flatMap((r) => Object.keys(r.actions)))].sort(),
    [ofWorkflow],
  )
  const [action, setAction] = useState("")
  const [a, setA] = useState("previous")
  const [b, setB] = useState("current")
  const [state, setState] = useState<State>({ kind: "idle" })
  const chosenAction = actions.includes(action) ? action : (actions[0] ?? "")

  const compare = async () => {
    setState({ kind: "loading" })
    const query = new URLSearchParams({ workflow: wf, action: chosenAction, a, b })
    try {
      const response = await fetch(`/api/compare?${query}`)
      const body = response.headers.get("content-type")?.includes("json") ? await response.json() : null
      if (!body) {
        setState({ kind: "error", message: "Comparing runs needs the agac docs server: run agac docs." })
      } else if (!response.ok) {
        setState({ kind: "error", message: body.error ?? `The comparison failed (${response.status}).` })
      } else {
        setState({ kind: "report", report: body as ComparisonReport, workflow: wf })
      }
    } catch {
      setState({ kind: "error", message: "The docs server did not answer." })
    }
  }

  const sides = [
    { value: "current", label: "current (answers that stand)" },
    { value: "previous", label: "previous" },
    // Named by label first, as the comparison's own header does; a run that did not run the
    // action has no traces of it, so it says so and goes last.
    ...[...ofWorkflow]
      .sort((x, y) => Number(!ran(x, chosenAction)) - Number(!ran(y, chosenAction)))
      .map((r) => ({
        value: r.id,
        label: `${r.label ? `${r.label} · ` : ""}${r.id}${ran(r, chosenAction) ? "" : " (did not run it)"}`,
      })),
  ]

  return (
    <div className="flex animate-view-in flex-col gap-4">
      <div className="flex items-center gap-3.5">
        <BackButton onClick={onBack} title="Back to runs" />
        <PageTitle
          title="Compare runs"
          subtitle="Did a change move a field, a rule or the answer by more than chance?"
        />
      </div>

      <Card>
        <div className="flex flex-wrap items-end gap-3 px-[17px] py-3.5">
          <Picker label="Workflow">
            <select className={SELECT} value={wf} onChange={(e) => { setWf(e.target.value); setA("previous"); setB("current"); setState({ kind: "idle" }) }}>
              {workflows.map((w) => <option key={w} value={w}>{w}</option>)}
            </select>
          </Picker>
          <Picker label="Action">
            <select className={SELECT} value={chosenAction} onChange={(e) => setAction(e.target.value)}>
              {actions.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </Picker>
          <Picker label="Run A">
            <select className={SELECT} value={a} onChange={(e) => setA(e.target.value)}>
              {sides.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </select>
          </Picker>
          <Picker label="Run B">
            <select className={SELECT} value={b} onChange={(e) => setB(e.target.value)}>
              {sides.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </select>
          </Picker>
          <button
            onClick={compare}
            disabled={!wf || !chosenAction || state.kind === "loading"}
            className="h-8 rounded-control border border-accent-a30 bg-surface-2 px-3.5 text-[12px] font-medium text-foreground hover:border-border-2 disabled:opacity-50"
          >
            {state.kind === "loading" ? "Comparing…" : "Compare"}
          </button>
        </div>
      </Card>

      {state.kind === "idle" && (
        <EmptyState dashed message="Pick an action and two runs, then compare." />
      )}
      {state.kind === "error" && (
        <Card>
          <p className="px-[17px] py-3.5 text-[12.5px] text-danger-t" role="alert">{state.message}</p>
        </Card>
      )}
      {state.kind === "report" && <ReportTable report={state.report} workflow={state.workflow} />}
    </div>
  )
}

function Picker({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex min-w-[160px] flex-col gap-1 text-[11px] font-medium text-muted-foreground">
      {label}
      {children}
    </label>
  )
}

const NO_EXTRA_QUERY: Record<string, string> = {}

/** *extraQuery* goes with each records request: `tune=1` reads the held-back runs of a tuning. */
export function ReportTable({
  report,
  workflow,
  extraQuery = NO_EXTRA_QUERY,
}: {
  report: ComparisonReport
  workflow: string
  extraQuery?: Record<string, string>
}) {
  const [open, setOpen] = useState<string | null>(null)
  const title = (side: { name: string; label: string | null }) =>
    side.label ? `${side.name} (${side.label})` : side.name
  const notes = report.metrics.flatMap((m) => [
    ...(m.note ? [`not tested: ${m.name} (${m.note})`] : []),
    ...(m.detail.direction_ignored ? [`direction ignored: ${m.name}; a label has no better or worse way`] : []),
    ...(m.detail.definition_changed ? [`changed rule: ${m.name}; its definition differs between the runs`] : []),
    ...(m.verdict === "inconclusive" && m.pairs_to_decide
      ? [`inconclusive: ${m.name}; about ${m.pairs_to_decide} pairs would decide it`]
      : []),
  ])
  const columns = "grid-cols-[minmax(0,1.6fr)_70px_56px_64px_80px_80px_90px_170px_70px_96px]"

  return (
    <Card>
      <CardHeader
        title={`${report.action}: ${title(report.a)} → ${title(report.b)}`}
        count={`${report.pairs} pairs`}
      />
      <p className="px-[17px] pt-3 text-[11.5px] text-muted-foreground">
        p-values corrected ({report.correction}); a change is named when its corrected p-value is below{" "}
        {report.alpha}
        {report.margin != null ? `; margin ${report.margin} for each rate with a direction` : ""}.
        {report.note ? ` ${report.note}.` : ""}
      </p>
      <div className="overflow-x-auto">
        <div className="min-w-[980px]">
          <div className={`mt-3 grid ${columns} gap-2.5 bg-hover px-[17px] py-2.5 text-xs font-medium text-muted-foreground`}>
            <span>Metric</span>
            <span>Kind</span>
            <span className="text-right">Pairs</span>
            <span className="text-right">Changed</span>
            <span className="text-right">A</span>
            <span className="text-right">B</span>
            <span className="text-right">Effect</span>
            <span className="text-center">95% interval</span>
            <span className="text-right">p (corr.)</span>
            <span>Change</span>
          </div>
          {report.metrics.map((m) => (
            <div key={m.name} className="border-t border-border-soft">
            <button
              type="button"
              aria-expanded={open === m.name}
              title="Show the records whose value changed"
              onClick={() => setOpen(open === m.name ? null : m.name)}
              className={`grid w-full ${columns} items-center gap-2.5 px-[17px] py-2 text-left text-[12px] hover:bg-hover`}
            >
              <span className="min-w-0">
                <span className="block truncate font-mono text-accent-bright">
                  <span aria-hidden className="mr-1 inline-block w-2 text-muted-foreground">{open === m.name ? "▾" : "▸"}</span>
                  {m.name}
                </span>
                <span className="block truncate text-[10.5px] text-muted-foreground">{m.description}</span>
              </span>
              <span className="text-muted-foreground">{m.kind}</span>
              <span className="text-right font-mono">{m.pairs}</span>
              <span className="text-right font-mono">{Math.round(m.changed * 100)}%</span>
              <span className="truncate text-right font-mono">{value(m, m.a)}</span>
              <span className="truncate text-right font-mono">{value(m, m.b)}</span>
              <span className={`text-right font-mono ${m.change ? CHANGE_TEXT[m.change] : ""}`}>{effect(m, m.effect)}</span>
              <IntervalBar metric={m} />
              <span className="text-right font-mono text-muted-foreground">
                {m.p_corrected == null ? "–" : m.p_corrected.toPrecision(2)}
              </span>
              <span className="flex flex-wrap gap-1">
                {m.change && <StatusBadge tone={CHANGE_TONE[m.change]} label={m.change} />}
                {m.verdict && <StatusBadge tone={VERDICT_TONE[m.verdict]} label={m.verdict} />}
              </span>
            </button>
            {open === m.name && (
              <RecordsPanel report={report} workflow={workflow} metric={m} extraQuery={extraQuery} />
            )}
            </div>
          ))}
        </div>
      </div>
      {(notes.length > 0 || report.skipped.length > 0) && (
        <ul className="border-t border-border-soft px-[17px] py-3 text-[11.5px] text-muted-foreground">
          {notes.map((n) => <li key={n}>{n}</li>)}
          {report.skipped.map((s) => <li key={s.name}>not measured: {s.name} ({s.reason})</li>)}
        </ul>
      )}
    </Card>
  )
}

/** The records whose value of one metric moved between the two runs of the report. */
function RecordsPanel({
  report,
  workflow,
  metric,
  extraQuery,
}: {
  report: ComparisonReport
  workflow: string
  metric: Metric
  extraQuery: Record<string, string>
}) {
  const [state, setState] = useState<
    { kind: "loading" } | { kind: "error"; message: string } | { kind: "records"; records: ChangedRecords }
  >({ kind: "loading" })

  useEffect(() => {
    const query = new URLSearchParams({
      workflow,
      action: report.action,
      a: report.a.name,
      b: report.b.name,
      metric: metric.name,
      ...extraQuery,
    })
    let live = true
    fetch(`/api/compare/records?${query}`)
      .then(async (response) => {
        const body = response.headers.get("content-type")?.includes("json") ? await response.json() : null
        if (!live) return
        if (!body) setState({ kind: "error", message: "The docs server did not answer." })
        else if (!response.ok) setState({ kind: "error", message: body.error ?? `The records failed (${response.status}).` })
        else setState({ kind: "records", records: body as ChangedRecords })
      })
      .catch(() => live && setState({ kind: "error", message: "The docs server did not answer." }))
    return () => {
      live = false
    }
  }, [report, workflow, metric.name, extraQuery])

  if (state.kind === "loading") {
    return <p className="bg-hover px-[17px] py-2.5 text-[11.5px] text-muted-foreground">Reading the records…</p>
  }
  if (state.kind === "error") {
    return <p className="bg-hover px-[17px] py-2.5 text-[11.5px] text-danger-t" role="alert">{state.message}</p>
  }
  const { records } = state
  const number = records.kind === "number"
  const grid = number
    ? "grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_90px]"
    : "grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)_minmax(0,1.5fr)]"
  return (
    <div className="bg-hover px-[17px] pb-3 pt-2 text-[12px]">
      <p className="pb-2 text-[11.5px] text-muted-foreground">
        {records.changed} of {records.pairs} pairs changed
        {records.records.length < records.changed ? `; the first ${records.records.length} are listed` : ""}
        {number && records.changed > 0 ? ", the largest change first" : ""}.
      </p>
      {records.records.length > 0 && (
        <div className="rounded-control border border-border-soft bg-surface">
          <div className={`grid ${grid} gap-2.5 px-3 py-1.5 text-[11px] font-medium text-muted-foreground`}>
            <span>Record</span>
            <span>A: {report.a.name}</span>
            <span>B: {report.b.name}</span>
            {number && <span className="text-right">Change</span>}
          </div>
          <div className="max-h-[320px] overflow-y-auto">
            {records.records.map((r, i) => (
              <div key={`${r.source}-${i}`} className={`grid ${grid} gap-2.5 border-t border-border-soft px-3 py-1.5`}>
                <span className="truncate font-mono" title={r.source}>{r.source}</span>
                <span className="truncate font-mono" title={shown(records.kind, r.a)}>{shown(records.kind, r.a)}</span>
                <span className="truncate font-mono" title={shown(records.kind, r.b)}>{shown(records.kind, r.b)}</span>
                {number && <span className="text-right font-mono">{effect(metric, Number(r.b) - Number(r.a))}</span>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function shown(kind: Metric["kind"], v: unknown): string {
  if (v == null) return "–"
  if (kind === "boolean") return v ? "yes" : "no"
  if (kind === "number") return short(Number(v))
  return typeof v === "string" ? v : JSON.stringify(v)
}

/** The effect as a dot and its 95% interval as a bar, around a zero line. */
function IntervalBar({ metric }: { metric: Metric }) {
  const width = 160
  const middle = width / 2
  const bounds = metric.interval ?? [metric.effect, metric.effect]
  const reach = Math.max(Math.abs(bounds[0]), Math.abs(bounds[1]), Math.abs(metric.effect)) || 1
  const x = (v: number) => middle + (v / reach) * (middle - 8)
  const tone = metric.change ? CHANGE_TEXT[metric.change] : "text-muted-foreground"
  const label = metric.interval
    ? `${effect(metric, metric.interval[0])} to ${effect(metric, metric.interval[1])}`
    : "no interval"
  return (
    <svg width={width} height={16} role="img" aria-label={label} className={tone}>
      <title>{label}</title>
      <line x1={middle} x2={middle} y1={1} y2={15} stroke="currentColor" opacity={0.35} />
      {metric.interval && (
        <line x1={x(bounds[0])} x2={x(bounds[1])} y1={8} y2={8} stroke="currentColor" strokeWidth={3} strokeLinecap="round" opacity={0.6} />
      )}
      <circle cx={x(metric.effect)} cy={8} r={3.5} fill="currentColor" />
    </svg>
  )
}

function value(m: Metric, v: number | string | null): string {
  if (v == null) return "–"
  if (m.kind === "label") return String(v)
  if (m.kind === "boolean") return `${(Number(v) * 100).toFixed(1)}%`
  return short(Number(v))
}

function effect(m: Metric, v: number): string {
  if (m.kind === "boolean") return `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)} pts`
  if (m.kind === "label") return v.toFixed(2)
  return `${v >= 0 ? "+" : ""}${short(v)}`
}

/** Four significant digits, without zeros after the point: 1000 stays 1000, 0.5000 is 0.5. */
function short(v: number): string {
  return String(Number(v.toPrecision(4)))
}
