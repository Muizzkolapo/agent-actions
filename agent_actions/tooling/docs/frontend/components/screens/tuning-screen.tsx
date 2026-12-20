"use client"

import { useEffect, useState } from "react"
import { BackButton, Card, CardHeader, EmptyState, PageTitle, StatusBadge, type Tone } from "@/components/graphite"
import { ReportTable, type ComparisonReport } from "@/components/screens/compare-runs"
import { EM_DASH, fmtTimestamp } from "@/lib/format"

/** One round of a tuning, as `proposal.json` holds it. */
interface Round {
  round: number
  score: number
  rules: number
  gold: number | null
  clean_records: number
  records: number
  calls: Record<string, number>
  changes: string
  lines: number
  run: string
}

interface HeldBackSide {
  score: number
  rules: number
  gold: number | null
  clean_records: number
  records: number
  calls: Record<string, number>
}

/** A tuning from `/api/tune`: its `proposal.json` and what the dashboard adds. */
interface Tuning {
  workflow: string
  action: string
  sandbox: boolean
  verdict: "better" | "not_better" | "unchanged"
  stopped: string
  current_prompt: string
  tuned_prompt: string
  best_round: number
  prompt_source: { file: string; block: string } | null
  sample: string[]
  holdout: string[]
  rounds: Round[]
  holdout_check: { judge_votes: number; a: string; b: string; current: HeldBackSide; tuned: HeldBackSide } | null
  calls: Record<string, number>
  model: string | null
  tuner_model: string | null
  created_at: string
  accepted_at?: string
  folder: string
  diff: string
  /** Null for a sandbox tuning: --accept refuses its proposal. */
  accept_command: string | null
  comparable: boolean
}

type ListState = { kind: "loading" } | { kind: "error"; message: string } | { kind: "list"; tunings: Tuning[] }

// A verdict is a result, not an error: only `better` changes anything, and neither of the
// others is a failure of the tuning.
const VERDICT: Record<Tuning["verdict"], { tone: Tone; label: string }> = {
  better: { tone: "passed", label: "better" },
  not_better: { tone: "neutral", label: "not better" },
  unchanged: { tone: "neutral", label: "unchanged" },
}

const STOPPED: Record<string, string> = {
  target: "the sample score reached the target",
  no_gain: "two rounds without a better sample score",
  refused: "the tuner gave no usable rewrite",
  rounds: "all rounds done",
}

const NO_SERVER = "The Tuning view needs the agac docs server: run agac docs."

export function TuningScreen() {
  const [state, setState] = useState<ListState>({ kind: "loading" })
  const [selected, setSelected] = useState<Tuning | null>(null)

  useEffect(() => {
    let live = true
    fetch("/api/tune")
      .then(async (response) => {
        const body = response.headers.get("content-type")?.includes("json") ? await response.json() : null
        if (!live) return
        if (!body) setState({ kind: "error", message: NO_SERVER })
        else if (!response.ok) setState({ kind: "error", message: body.error ?? `Listing the tunings failed (${response.status}).` })
        else setState({ kind: "list", tunings: body.tunings as Tuning[] })
      })
      .catch(() => live && setState({ kind: "error", message: NO_SERVER }))
    return () => {
      live = false
    }
  }, [])

  if (selected) return <TuningDetail tuning={selected} onBack={() => setSelected(null)} />

  return (
    <div className="flex animate-view-in flex-col gap-4">
      <PageTitle
        title="Prompt tuning"
        subtitle="Each agac tune proposal: the sample score per round, and the held-back check that decides."
      />
      {state.kind === "loading" && <EmptyState dashed message="Reading the tunings…" />}
      {state.kind === "error" && (
        <Card>
          <p className="px-[17px] py-3.5 text-[12.5px] text-danger-t" role="alert">{state.message}</p>
        </Card>
      )}
      {state.kind === "list" && state.tunings.length === 0 && (
        <EmptyState dashed message="No tuning yet. Run agac tune -w <workflow> -A <action>." />
      )}
      {state.kind === "list" && state.tunings.length > 0 && (
        <Card>
          <CardHeader title="Tunings" count={state.tunings.length} />
          <div className="overflow-x-auto">
            <div className="min-w-[760px]">
              <div className="grid grid-cols-[minmax(0,1.6fr)_110px_130px_190px_80px_150px] gap-2.5 bg-hover px-[17px] py-2.5 text-xs font-medium text-muted-foreground">
                <span>Action</span>
                <span>Verdict</span>
                <span className="text-right">Sample</span>
                <span className="text-right">Held back</span>
                <span className="text-right">Calls</span>
                <span>Tuned</span>
              </div>
              {state.tunings.map((t) => (
                <button
                  key={t.folder}
                  type="button"
                  onClick={() => setSelected(t)}
                  className="grid w-full grid-cols-[minmax(0,1.6fr)_110px_130px_190px_80px_150px] items-center gap-2.5 border-t border-border-soft px-[17px] py-2.5 text-left text-[12px] hover:bg-hover"
                >
                  <span className="min-w-0">
                    <span className="block truncate font-mono text-accent-bright">{t.action}</span>
                    <span className="block truncate text-[10.5px] text-muted-foreground">
                      {t.workflow}
                      {t.sandbox ? " · sandbox" : ""}
                      {t.accepted_at ? " · accepted" : ""}
                    </span>
                  </span>
                  <span><StatusBadge tone={VERDICT[t.verdict].tone} label={VERDICT[t.verdict].label} /></span>
                  <span className="text-right font-mono">{sampleChange(t)}</span>
                  <span className="text-right font-mono">{heldBackChange(t)}</span>
                  <span className="text-right font-mono">{t.calls.total ?? 0}</span>
                  <span className="truncate text-muted-foreground">{t.created_at ? fmtTimestamp(t.created_at) : EM_DASH}</span>
                </button>
              ))}
            </div>
          </div>
        </Card>
      )}
    </div>
  )
}

function bestRound(t: Tuning): Round | undefined {
  return t.rounds.find((r) => r.round === t.best_round)
}

function sampleChange(t: Tuning): string {
  const best = bestRound(t)
  return t.rounds.length ? `${score(t.rounds[0].score)} → ${score(best?.score ?? t.rounds[0].score)}` : EM_DASH
}

/** The two held-back scores, and whether the tuned prompt scored higher, the same or lower:
 *  `not better` covers a tie and a loss alike. */
function heldBackChange(t: Tuning): string {
  const check = t.holdout_check
  if (!check) return EM_DASH
  const current = check.current.score
  const tuned = check.tuned.score
  // proposal.json rounds the scores to 3 places; the verdict compared them unrounded.
  const relation = t.verdict === "better" || tuned > current ? "higher" : tuned < current ? "lower" : "same"
  return `${score(current)} → ${score(tuned)} · ${relation}`
}

function score(v: number | null | undefined): string {
  return v == null ? EM_DASH : v.toFixed(3)
}

function TuningDetail({ tuning, onBack }: { tuning: Tuning; onBack: () => void }) {
  const verdict = VERDICT[tuning.verdict]
  return (
    <div className="flex animate-view-in flex-col gap-4">
      <div className="flex items-center gap-3.5">
        <BackButton onClick={onBack} title="Back to tunings" />
        <PageTitle
          title={tuning.action}
          subtitle={`${tuning.workflow}${tuning.sandbox ? " · sandbox" : ""} · ${tuning.created_at ? fmtTimestamp(tuning.created_at) : ""}`}
        />
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-x-8 gap-y-3 px-[17px] py-3.5 text-[12px]">
          <Fact label="Verdict"><StatusBadge tone={verdict.tone} label={verdict.label} /></Fact>
          <Fact label="Sample score">{sampleChange(tuning)}</Fact>
          <Fact label="Held-back score">{heldBackChange(tuning)}</Fact>
          {/* In a sandbox tuning the mock answers every call: no model is called. */}
          <Fact label={tuning.sandbox ? "Mock calls" : "Model calls"}>
            {tuning.calls.total ?? 0}
            <span className="ml-1 text-muted-foreground">
              ({Object.entries(tuning.calls).filter(([k]) => k !== "total").map(([k, n]) => `${k} ${n}`).join(", ")})
            </span>
          </Fact>
          {tuning.sandbox ? (
            <Fact label="Answered by">
              the mock
              <span className="text-muted-foreground"> · tuner rule-based · {tuning.model ?? "the action's model"} not called</span>
            </Fact>
          ) : (
            <Fact label="Models">
              {tuning.model ?? EM_DASH}
              <span className="text-muted-foreground"> · tuner {tuning.tuner_model ?? EM_DASH}</span>
            </Fact>
          )}
          <Fact label="Stopped">{STOPPED[tuning.stopped] ?? tuning.stopped}</Fact>
        </div>
      </Card>

      <AcceptCard tuning={tuning} />
      <RoundsCard tuning={tuning} />
      <DiffCard diff={tuning.diff} />
      <HeldBackCard tuning={tuning} />
    </div>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <span className="text-[11px] font-medium text-muted-foreground">{label}</span>
      <span className="font-mono">{children}</span>
    </div>
  )
}

function AcceptCard({ tuning }: { tuning: Tuning }) {
  const [copied, setCopied] = useState(false)
  let message: string
  if (tuning.accepted_at) {
    message = `Accepted ${fmtTimestamp(tuning.accepted_at)}${tuning.prompt_source ? ` into {prompt ${tuning.prompt_source.block}} in ${tuning.prompt_source.file}` : ""}.`
  } else if (tuning.sandbox && tuning.verdict === "better") {
    message =
      "The tuned prompt scored better with the mock, whose answers do not depend on the prompt: --accept refuses a sandbox proposal. Tune without --sandbox to accept one."
  } else if (tuning.verdict !== "better") {
    message =
      tuning.verdict === "unchanged"
        ? "No round beat the current prompt on the sample: keep the current prompt."
        : "The tuned prompt was not better on the held-back records: keep the current prompt."
  } else if (!tuning.prompt_source) {
    message = "The prompt is not the text of one prompt_store block: copy prompt.txt into the prompt by hand."
  } else {
    message = `The tuned prompt is better on the held-back records. Read the diff, then accept it from the command line (this view never writes ${tuning.prompt_source.file}):`
  }
  const canAccept =
    tuning.verdict === "better" && !tuning.sandbox && !tuning.accepted_at && tuning.prompt_source && tuning.accept_command
  const copy = () => {
    navigator.clipboard?.writeText(tuning.accept_command ?? "").then(
      () => setCopied(true),
      () => setCopied(false),
    )
  }
  return (
    <Card accent={Boolean(canAccept)}>
      <div className="flex flex-col gap-2.5 px-[17px] py-3.5 text-[12.5px]">
        <p>{message}</p>
        {canAccept && (
          <div className="flex flex-wrap items-center gap-2">
            <code className="rounded-control border border-border bg-surface-2 px-2.5 py-1.5 font-mono text-[12px]">
              {tuning.accept_command}
            </code>
            <button
              type="button"
              onClick={copy}
              className="h-8 rounded-control border border-border bg-surface px-3 text-[11.5px] text-foreground-2 hover:border-border-2"
            >
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
        )}
      </div>
    </Card>
  )
}

function RoundsCard({ tuning }: { tuning: Tuning }) {
  const columns = "grid-cols-[60px_minmax(0,1fr)_64px_64px_70px_70px_minmax(0,1.4fr)]"
  return (
    <Card>
      <CardHeader title="Rounds on the sample" count={`${tuning.sample.length} records: ${tuning.sample.join(", ")}`} />
      <div className="overflow-x-auto">
        <div className="min-w-[720px]">
          <div className={`grid ${columns} gap-2.5 bg-hover px-[17px] py-2.5 text-xs font-medium text-muted-foreground`}>
            <span>Round</span>
            <span>Score</span>
            <span className="text-right">Rules</span>
            <span className="text-right">Gold</span>
            <span className="text-right">Clean</span>
            <span className="text-right">Calls</span>
            <span>Change</span>
          </div>
          {tuning.rounds.map((r) => (
            <div
              key={r.round}
              className={`grid ${columns} items-center gap-2.5 border-t border-border-soft px-[17px] py-2 text-[12px] ${r.round === tuning.best_round ? "bg-hover" : ""}`}
            >
              <span className="font-mono">
                {r.round}
                {r.round === tuning.best_round ? " ★" : ""}
              </span>
              <ScoreBar value={r.score} />
              <span className="text-right font-mono">{score(r.rules)}</span>
              <span className="text-right font-mono">{score(r.gold)}</span>
              <span className="text-right font-mono">{r.clean_records}/{r.records}</span>
              <span className="text-right font-mono">{Object.values(r.calls).reduce((a, b) => a + b, 0)}</span>
              <span className="truncate text-muted-foreground" title={r.changes}>{r.round === 0 ? "current prompt" : r.changes || "rewritten"}</span>
            </div>
          ))}
        </div>
      </div>
    </Card>
  )
}

/** A score from 0 to 1 as a bar and its value. */
function ScoreBar({ value }: { value: number }) {
  const width = Math.max(0, Math.min(1, value)) * 100
  return (
    <span className="flex items-center gap-2">
      <span className="h-1.5 w-full max-w-[140px] overflow-hidden rounded-full bg-surface-2" aria-hidden>
        <span className="block h-full rounded-full bg-accent-t" style={{ width: `${width}%` }} />
      </span>
      <span className="font-mono">{value.toFixed(3)}</span>
    </span>
  )
}

function DiffCard({ diff }: { diff: string }) {
  return (
    <Card>
      <CardHeader title="Prompt diff" count="current → tuned" />
      {diff ? (
        <pre className="max-h-[420px] overflow-auto px-[17px] py-3 font-mono text-[12px] leading-[18px]">
          {diff.split("\n").map((line, i) => (
            <span key={i} className={`block whitespace-pre-wrap ${lineTone(line)}`}>{line || " "}</span>
          ))}
        </pre>
      ) : (
        <EmptyState message="The tuned prompt is the current prompt." />
      )}
    </Card>
  )
}

function lineTone(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---")) return "text-muted-foreground"
  if (line.startsWith("@@")) return "text-info-t"
  if (line.startsWith("+")) return "text-success-t"
  if (line.startsWith("-")) return "text-danger-t"
  return ""
}

type CompareState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "report"; report: ComparisonReport }

function HeldBackCard({ tuning }: { tuning: Tuning }) {
  const [state, setState] = useState<CompareState>({ kind: "idle" })
  const check = tuning.holdout_check
  if (!check) {
    return (
      <Card>
        <CardHeader title="Held-back check" />
        <EmptyState message="No held-back run: no round beat the current prompt on the sample." />
      </Card>
    )
  }
  const extraQuery: Record<string, string> = tuning.sandbox ? { tune: "1", sandbox: "1" } : { tune: "1" }
  const compare = async () => {
    setState({ kind: "loading" })
    const query = new URLSearchParams({ workflow: tuning.workflow, action: tuning.action, a: check.a, b: check.b, ...extraQuery })
    try {
      const response = await fetch(`/api/compare?${query}`)
      const body = response.headers.get("content-type")?.includes("json") ? await response.json() : null
      if (!body) setState({ kind: "error", message: NO_SERVER })
      else if (!response.ok) setState({ kind: "error", message: body.error ?? `The comparison failed (${response.status}).` })
      else setState({ kind: "report", report: body as ComparisonReport })
    } catch {
      setState({ kind: "error", message: NO_SERVER })
    }
  }
  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Held-back check"
          count={`${tuning.holdout.length} records, ${check.judge_votes} judge votes`}
          action={
            tuning.comparable && (
              <button
                type="button"
                onClick={compare}
                disabled={state.kind === "loading"}
                className="h-8 rounded-control border border-accent-a30 bg-surface-2 px-3.5 text-[12px] font-medium text-foreground hover:border-border-2 disabled:opacity-50"
              >
                {state.kind === "loading" ? "Comparing…" : "Compare the two runs"}
              </button>
            )
          }
        />
        <div className="grid grid-cols-2 gap-4 px-[17px] py-3.5 text-[12px]">
          <HeldBackSideView title="Current prompt" side={check.current} />
          <HeldBackSideView title="Tuned prompt" side={check.tuned} />
        </div>
      </Card>
      {state.kind === "error" && (
        <Card>
          <p className="px-[17px] py-3.5 text-[12.5px] text-danger-t" role="alert">{state.message}</p>
        </Card>
      )}
      {state.kind === "report" && (
        <ReportTable report={state.report} workflow={tuning.workflow} extraQuery={extraQuery} />
      )}
    </div>
  )
}

function HeldBackSideView({ title, side }: { title: string; side: HeldBackSide }) {
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[11px] font-medium text-muted-foreground">{title}</span>
      <ScoreBar value={side.score} />
      <span className="text-[11.5px] text-muted-foreground">
        rules {score(side.rules)} · gold {score(side.gold)} · clean {side.clean_records}/{side.records}
      </span>
    </div>
  )
}
