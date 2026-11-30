"use client"

// 30 Nov 2026 Reports R3 (Floor): Plan vs actual, one page for Planning performance and Plan vs actual
// (decision 4). "Did the plan hold, and where did it not?" Schedule kept against the 92% target (decision 6),
// compared with the period before (decision 8); per day, stage, shift and machine; only the exceptions listed
// first, the runs that went as planned folded into a count. /reports/planning opens this page.
import { useMemo, useState } from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import {
  CHART,
  DrawerFacts,
  KpiRow,
  KpiTile,
  MiniBar,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Segmented,
  Sparkline,
  StackedBar,
  dateShort,
  dateWords,
  exportReportExcel,
  num,
  partState,
  pct,
  qty,
  stageWords,
  useReportPeriod,
  useReportPlant,
  timeIst,
  todayIst,
  whenIst,
  type ReportColumn,
} from "@/components/reports/frame"
import { RoleGate } from "@/components/workspace/role-gate"
import { useAuth } from "@/context/AuthContext"
import { usePlanningPerformance, usePlanVsActualRuns } from "@/hooks/use-report-floor"
import { cardNumberKey, percentOf, shiftWords, unitOf } from "@/lib/floor-report"

const TARGET = 92 // decision 6: schedule kept, target 92%
const STAGES = [
  { key: "all", label: "All stages" },
  { key: "WINDER", label: "Winding" },
  { key: "OVEN", label: "Oven" },
  { key: "PROCESS", label: "Process" },
  { key: "SLITTING", label: "Slitting" },
] as const
type StageKey = (typeof STAGES)[number]["key"]
const LIST_TABS = ["look", "runs", "cards"] as const
type ListTab = (typeof LIST_TABS)[number]

const DEVIATION: Record<string, string> = { LATE: "ran later", EARLY: "ran earlier", SHIFT: "other shift", MACHINE: "other machine", TIME: "card time outside the planned shift" }
const STATUS_WORDS: Record<string, string> = { ON_PLAN: "As planned", OFF_PLAN: "Different from plan", UNPLANNED: "Run before planning", MISSED: "Planned, not run" }

/** One line of the exceptions list: a slot not run, a stage finished late, a run off plan or before planning. */
type Exception = {
  key: string
  kind: "NOT_RUN" | "LATE" | "OPEN_LATE" | "OFF_PLAN" | "UNPLANNED"
  rank: number
  cardId: string
  cardNo: string
  customer: string
  stage: string
  planned: string
  actual: string
  why: string
  when: string
  /** Late cards: "Late by 3 days · due 26 Nov" (the planned finish the late rule compares with). */
  status?: string
}
const KIND_WORDS: Record<Exception["kind"], string> = {
  NOT_RUN: "Not run",
  LATE: "Finished late",
  OPEN_LATE: "Open past its planned finish",
  OFF_PLAN: "Different from plan",
  UNPLANNED: "Run before planning",
}

/** planned_finish / finished_at come as IST wall times with no zone (planning_overview.py): read them as IST, not UTC. */
function istWall(value?: string | null): string | null {
  if (!value) return null
  const text = String(value)
  return /[zZ]|[+-]\d{2}:?\d{2}$/.test(text) || /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : `${text}+05:30`
}

function deviationWords(row: any): string {
  if (row.status === "UNPLANNED") return row.reason || "Entered before the planner placed the stage"
  const codes: string[] = Array.isArray(row.deviations) ? row.deviations : []
  return codes
    .map((code) => (code === "LATE" || code === "EARLY" ? `${DEVIATION[code]} by ${Math.abs(Number(row.days_off || 0))} day${Math.abs(Number(row.days_off || 0)) === 1 ? "" : "s"}` : DEVIATION[code] || code.toLowerCase()))
    .join(" · ")
}

function useParam<K extends string>(name: string, fallback: K, allowed: readonly string[]): [K, (next: K) => void] {
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const raw = search?.get(name) || ""
  const value = (allowed.includes(raw) ? raw : fallback) as K
  const set = (next: K) => {
    const query = new URLSearchParams(search?.toString() || "")
    if (!next || next === fallback) query.delete(name)
    else query.set(name, next)
    const text = query.toString()
    router.replace(text ? `${pathname}?${text}` : pathname, { scroll: false })
  }
  return [value, set]
}

function PlanVsActual() {
  const period = useReportPeriod()
  const { plantName } = useReportPlant()
  const { activePlant } = useAuth()
  const [stage, setStage] = useParam<StageKey>("stage", "all", STAGES.map((item) => item.key))
  const [list, setList] = useParam<ListTab>("list", "look", LIST_TABS)
  const [showPlanned, setShowPlanned] = useState(false)
  const [excelBusy, setExcelBusy] = useState(false)
  const stageParam = stage === "all" ? "" : stage
  const current = { from: period.from, to: period.to, plant: activePlant || null, stage: stageParam }
  const previous = { from: period.compareFrom, to: period.compareTo, plant: activePlant || null, stage: stageParam }

  const planQ = usePlanningPerformance(current)
  const runsQ = usePlanVsActualRuns(current)
  const planBeforeQ = usePlanningPerformance(previous)
  const runsBeforeQ = usePlanVsActualRuns(previous)

  const plan: any = planQ.data || {}
  const runs: any = runsQ.data || {}
  const ps: any = plan.summary || {}
  const rs: any = runs.summary || {}
  const psBefore: any = planBeforeQ.data?.summary || {}
  const rsBefore: any = runsBeforeQ.data?.summary || {}
  const planState = partState(planQ)
  const runsState = partState(runsQ)
  const vs = period.compareLabel

  const machineNames = useMemo(() => new Map(((plan.machines || []) as any[]).map((row) => [String(row.id), String(row.name || row.code || "")])), [plan.machines])
  const machineName = (id?: string | null) => (id && id !== "—" ? machineNames.get(String(id)) || "Machine not in Masters" : "No machine")

  const finishedSlots = (summary: any) => ["done", "partly", "moved", "not_run"].reduce((total, key) => total + Number(summary?.[key] || 0), 0)
  const lateStages = (summary: any) => (Number.isFinite(Number(summary?.stages_finished)) ? Math.max(0, Number(summary.stages_finished || 0) - Number(summary.finished_on_time || 0)) : null)
  const openLate = ((plan.cards || []) as any[]).filter((row) => row.status === "OPEN_LATE").length

  // Per day: one stacked bar (as planned / different / not run / before planning), slots.
  const days = useMemo(
    () => ((plan.trend || []) as any[]).map((row) => ({ date: row.date, done: Number(row.done || 0), different: Number(row.partly || 0) + Number(row.moved || 0), not_run: Number(row.not_run || 0), before: Number(row.floor_placed || 0), adherence: row.adherence_pct })),
    [plan.trend],
  )

  // The exceptions, most serious first: slots not run, stages finished late, runs off plan, runs before planning.
  const exceptions: Exception[] = useMemo(() => {
    const out: Exception[] = []
    for (const slot of (plan.slots || []) as any[]) {
      if (slot.result !== "NOT_RUN") continue
      out.push({
        key: `slot:${slot.id}`, kind: "NOT_RUN", rank: 1, cardId: slot.job_card_id, cardNo: slot.job_card_no || "Job card", customer: slot.customer_name || "",
        stage: slot.stage, planned: `${dateShort(slot.plan_date)} · ${shiftWords(slot.shift_code)} · ${machineName(slot.machine_id)}`, actual: "No entry",
        why: slot.requeue_at ? `Slot passed with no entry; back in the queue ${whenIst(slot.requeue_at)}` : "Slot passed with no entry", when: String(slot.plan_date || ""),
      })
    }
    for (const card of (plan.cards || []) as any[]) {
      if (card.status !== "LATE" && card.status !== "OPEN_LATE") continue
      // The late rule compares the close (or now) with planned_finish: say how late and the due day it used.
      const due = istWall(card.planned_finish)
      const finished = istWall(card.finished_at)
      const dueAt = due ? new Date(due) : null
      const dueDay = dueAt && !Number.isNaN(dueAt.getTime()) ? dueAt.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }) : null
      const openDays = card.status === "OPEN_LATE" && dueDay ? Math.max(0, Math.round((Date.parse(`${todayIst()}T00:00:00Z`) - Date.parse(`${dueDay}T00:00:00Z`)) / 86_400_000)) : 0
      const lateDays = Number(card.late_days || 0) || openDays
      const status = !dueDay ? "Late · no due date" : `${lateDays ? `Late by ${lateDays} day${lateDays === 1 ? "" : "s"}` : "Late"} · due ${dateShort(dueDay).replace(" ", "\u00a0")}` // "29 Nov" never splits
      out.push({
        status,
        key: `card:${card.job_card_id}:${card.stage}`, kind: card.status, rank: 2, cardId: card.job_card_id, cardNo: card.job_card_no || "Job card", customer: card.customer_name || "",
        stage: card.stage, planned: due ? `finish by ${dateShort(due)}, ${timeIst(due)}` : "No due date", actual: finished ? `finished ${whenIst(finished)}` : "Not finished yet",
        why: lateDays ? `${lateDays} day${lateDays === 1 ? "" : "s"} late` : card.status === "OPEN_LATE" ? "Past its planned finish" : "Finished after its slot", when: String(card.planned_finish || ""),
      })
    }
    for (const row of (runs.rows || []) as any[]) {
      if (row.status !== "OFF_PLAN" && row.status !== "UNPLANNED") continue
      out.push({
        key: `run:${row.job_card_id}:${row.stage}:${row.run}:${row.actual_date}`, kind: row.status, rank: row.status === "OFF_PLAN" ? 3 : 4, cardId: row.job_card_id, cardNo: row.job_card_no || "Job card",
        customer: row.customer || "", stage: row.stage,
        planned: row.planned_date ? `${dateShort(row.planned_date)} · ${shiftWords(row.planned_shift)} · ${machineName(row.planned_machine_id)}` : "Not planned",
        actual: `${dateShort(row.actual_date)} · ${shiftWords(row.actual_shift)} · ${machineName(row.machine_id)}`, why: deviationWords(row), when: String(row.actual_date || ""),
      })
    }
    return out.sort((a, b) => a.rank - b.rank || b.when.localeCompare(a.when) || cardNumberKey(a.cardNo).localeCompare(cardNumberKey(b.cardNo)))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan.slots, plan.cards, runs.rows, machineNames])

  const allRuns: any[] = useMemo(() => (Array.isArray(runs.rows) ? runs.rows : []), [runs.rows])
  const asPlanned = allRuns.filter((row) => row.status === "ON_PLAN").length
  const runRows = useMemo(() => {
    const rank: Record<string, number> = { OFF_PLAN: 0, UNPLANNED: 1, ON_PLAN: 2 }
    const ordered = allRuns.slice().sort((a, b) => (rank[a.status] ?? 3) - (rank[b.status] ?? 3) || String(b.actual_date || "").localeCompare(String(a.actual_date || "")))
    return showPlanned ? ordered : ordered.filter((row) => row.status !== "ON_PLAN")
  }, [allRuns, showPlanned])
  const offCards: any[] = useMemo(
    () => ((runs.cards || []) as any[]).filter((row) => Number(row.off_plan || 0) + Number(row.unplanned || 0) > 0).sort((a, b) => Number(b.off_plan || 0) + Number(b.unplanned || 0) - (Number(a.off_plan || 0) + Number(a.unplanned || 0))),
    [runs.cards],
  )

  const exceptionColumns: Array<ReportColumn<Exception>> = [
    { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.cardNo), cell: (row) => (
      <span><span className="font-semibold text-primary">{row.cardNo}</span><span className="block text-[11.5px] text-muted-foreground">{row.customer}</span></span>
    ) },
    { key: "kind", header: "What happened", card: "meta", sortValue: (row) => row.rank, cell: (row) => (
      <span className={row.rank <= 2 ? "font-semibold text-signal-rose-ink" : "font-semibold text-signal-amber-ink"}>
        {row.status || KIND_WORDS[row.kind]}
        {row.status ? <span className="block text-[11.5px] font-normal text-muted-foreground">{KIND_WORDS[row.kind]}</span> : null}
      </span>
    ) },
    { key: "stage", header: "Stage", card: "fact", sortValue: (row) => stageWords(row.stage), cell: (row) => stageWords(row.stage) },
    { key: "planned", header: "Planned", card: "fact", hideBelow: "md", sortValue: (row) => row.when, cell: (row) => <span className="whitespace-nowrap">{row.planned}</span> },
    { key: "actual", header: "Actual", card: "fact", hideBelow: "lg", cell: (row) => <span className="whitespace-nowrap">{row.actual}</span> },
    { key: "why", header: "Why", card: "fact", hideBelow: "xl", cell: (row) => <span className="text-muted-foreground">{row.why}</span> },
  ]
  const runColumns: Array<ReportColumn<any>> = [
    { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.job_card_no), cell: (row) => (
      <span><span className="font-semibold text-primary">{row.job_card_no || "Job card"}</span><span className="block text-[11.5px] text-muted-foreground">{row.customer || ""}</span></span>
    ) },
    { key: "stage", header: "Stage · run", card: "meta", sortValue: (row) => stageWords(row.stage), cell: (row) => <span>{stageWords(row.stage)}<span className="block text-[11.5px] text-muted-foreground">{row.run}{row.operator ? ` · ${row.operator}` : ""}</span></span> },
    { key: "ran", header: "Ran", card: "fact", sortValue: (row) => row.actual_date, cell: (row) => <span className="whitespace-nowrap">{dateShort(row.actual_date)} · {shiftWords(row.actual_shift)}<span className="block text-[11.5px] text-muted-foreground">{machineName(row.machine_id)}</span></span> },
    { key: "planned", header: "Planned", card: "fact", hideBelow: "md", sortValue: (row) => row.planned_date, cell: (row) => (row.planned_date ? <span className="whitespace-nowrap">{dateShort(row.planned_date)} · {shiftWords(row.planned_shift)}<span className="block text-[11.5px] text-muted-foreground">{machineName(row.planned_machine_id)}</span></span> : <span className="text-muted-foreground">Not planned</span>) },
    { key: "result", header: "Result", card: "value", sortValue: (row) => row.status, cell: (row) => (
      <span><span className={row.status === "ON_PLAN" ? "font-semibold text-signal-emerald-ink" : "font-semibold text-signal-amber-ink"}>{STATUS_WORDS[row.status] || row.status}</span>
        {row.status !== "ON_PLAN" ? <span className="block max-w-[260px] text-[11.5px] text-muted-foreground">{deviationWords(row)}</span> : null}</span>
    ) },
    { key: "good", header: "Good", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => Number(row.accepted || 0), cell: (row) => qty(row.accepted, unitOf(row.unit, row.stage)) },
  ]
  const cardColumns: Array<ReportColumn<any>> = [
    { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.job_card_no), cell: (row) => <span><span className="font-semibold text-primary">{row.job_card_no}</span><span className="block text-[11.5px] text-muted-foreground">{row.customer || ""}</span></span> },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.runs || 0), cell: (row) => num(row.runs) },
    { key: "on", header: "As planned", align: "right", card: "fact", sortValue: (row) => Number(row.on_plan || 0), cell: (row) => num(row.on_plan) },
    { key: "off", header: "Different", align: "right", card: "value", sortValue: (row) => Number(row.off_plan || 0), cell: (row) => <span className={Number(row.off_plan) ? "font-semibold text-signal-amber-ink" : ""}>{num(row.off_plan)}</span> },
    { key: "before", header: "Before planning", align: "right", card: "fact", sortValue: (row) => Number(row.unplanned || 0), cell: (row) => num(row.unplanned) },
  ]

  // The three breakdown tables sit three across: name, slots and one "done" cell (bar, %, and the slots not run
  // under it) so nothing is cut at the right; the machine's planned load goes under its name.
  const doneBar = (row: any) => (
    <span className="inline-flex flex-col items-end gap-0.5">
      <span className="flex items-center justify-end gap-2">
        <MiniBar className="w-12" parts={[{ label: "Done in slot", value: Number(row.done || 0), color: CHART.good }, { label: "Different", value: Number(row.partly || 0) + Number(row.moved || 0), color: CHART.warn }, { label: "Not run", value: Number(row.not_run || 0), color: CHART.bad }]} />
        <b className={Number(row.adherence_pct) < TARGET ? "tabular-nums text-signal-amber-ink" : "tabular-nums"}>{pct(row.adherence_pct)}</b>
      </span>
      {Number(row.not_run) ? <span className="text-[11.5px] font-semibold text-signal-rose-ink">{num(row.not_run)} not run</span> : null}
    </span>
  )
  const loadWords = (row: any) => (row.avg_load_pct === null || row.avg_load_pct === undefined ? null : (
    <span className={Number(row.avg_load_pct) > 100 ? "font-semibold text-signal-rose-ink" : ""}> · load {pct(row.avg_load_pct, 0)}</span>
  ))
  const breakdownColumns = (first: ReportColumn<any>): Array<ReportColumn<any>> => [
    first,
    { key: "slots", header: "Slots", align: "right", card: "fact", sortValue: (row) => Number(row.slots || 0), cell: (row) => num(row.slots) },
    { key: "kept", header: "Done in slot", align: "right", card: "value", sortValue: (row) => row.adherence_pct, cell: doneBar },
  ]

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Plan vs actual",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [
          { name: "Needs a look", rows: exceptions, columns: [
            { head: "Job card", width: 12, value: (row: Exception) => row.cardNo },
            { head: "Customer", width: 28, value: (row: Exception) => row.customer },
            { head: "What happened", width: 24, value: (row: Exception) => KIND_WORDS[row.kind] },
            { head: "Stage", width: 11, value: (row: Exception) => stageWords(row.stage) },
            { head: "Planned", width: 34, value: (row: Exception) => row.planned },
            { head: "Actual", width: 34, value: (row: Exception) => row.actual },
            { head: "Why", width: 40, value: (row: Exception) => row.why },
          ] },
          { name: "All runs", rows: allRuns, columns: [
            { head: "Job card", width: 12, value: (row: any) => row.job_card_no },
            { head: "Customer", width: 28, value: (row: any) => row.customer || "" },
            { head: "Stage", width: 11, value: (row: any) => stageWords(row.stage) },
            { head: "Run", width: 10, value: (row: any) => row.run },
            { head: "Ran on", width: 13, value: (row: any) => dateWords(row.actual_date) },
            { head: "Ran shift", width: 10, value: (row: any) => shiftWords(row.actual_shift) },
            { head: "Ran machine", width: 22, value: (row: any) => machineName(row.machine_id) },
            { head: "Planned date", width: 13, value: (row: any) => (row.planned_date ? dateWords(row.planned_date) : "Not planned") },
            { head: "Planned shift", width: 12, value: (row: any) => shiftWords(row.planned_shift) },
            { head: "Planned machine", width: 22, value: (row: any) => (row.planned_machine_id ? machineName(row.planned_machine_id) : "") },
            { head: "Result", width: 20, value: (row: any) => STATUS_WORDS[row.status] || row.status },
            { head: "Why", width: 34, value: (row: any) => (row.status === "ON_PLAN" ? "" : deviationWords(row)) },
            { head: "Good", width: 10, value: (row: any) => row.accepted, fmt: "#,##0" },
            { head: "Unit", width: 9, value: (row: any) => unitOf(row.unit, row.stage) },
          ] },
          { name: "Per day", rows: days, columns: [
            { head: "Day", width: 13, value: (row: any) => dateWords(row.date) },
            { head: "Done in slot", width: 12, value: (row: any) => row.done, fmt: "#,##0" },
            { head: "Different", width: 11, value: (row: any) => row.different, fmt: "#,##0" },
            { head: "Not run", width: 10, value: (row: any) => row.not_run, fmt: "#,##0" },
            { head: "Before planning", width: 15, value: (row: any) => row.before, fmt: "#,##0" },
            { head: "Done in slot %", width: 14, value: (row: any) => row.adherence ?? "" },
          ] },
          { name: "By machine", rows: plan.by_machine || [], columns: [
            { head: "Machine", width: 26, value: (row: any) => machineName(row.machine_id) },
            { head: "Stage", width: 11, value: (row: any) => stageWords(row.stage) },
            { head: "Slots", width: 8, value: (row: any) => row.slots, fmt: "#,##0" },
            { head: "Done in slot", width: 12, value: (row: any) => row.done, fmt: "#,##0" },
            { head: "Not run", width: 10, value: (row: any) => row.not_run, fmt: "#,##0" },
            { head: "Done in slot %", width: 14, value: (row: any) => row.adherence_pct ?? "" },
            { head: "Average load %", width: 14, value: (row: any) => row.avg_load_pct ?? "" },
          ] },
        ],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const kept = Number.isFinite(Number(ps.adherence_pct)) ? Number(ps.adherence_pct) : null
  const busy = planQ.isPlaceholderData || runsQ.isPlaceholderData

  return (
    <ReportPage
      title="Plan vs actual"
      purpose="Did the plan hold, and where did it not? Planned slots against the floor log, by day, stage, shift and machine; the exceptions first."
      plant={plantName}
      period={period}
      calculatedAt={planQ.dataUpdatedAt ? new Date(planQ.dataUpdatedAt).toISOString() : null}
      onRefresh={() => { void planQ.refetch(); void runsQ.refetch() }}
      refreshing={planQ.isFetching || runsQ.isFetching}
      onExcel={excel}
      excelBusy={excelBusy}
      hasNowFigures={false}
      testId="reports-plan-vs-actual-page"
    >
      <div className="rf-print-hide flex flex-wrap items-center gap-2">
        <span className="text-[12.5px] font-semibold text-muted-foreground">Stage</span>
        <Segmented<StageKey> ariaLabel="Stage" value={stage} onChange={setStage} options={STAGES.map((item) => ({ key: item.key, label: item.label }))} size="sm" />
      </div>

      <Refreshing busy={busy}>
        <KpiRow cols={6}>
          <KpiTile label="Done in their slot" scope="period" periodTag={period.tag} format="percent" value={kept} state={planState} testId="kpi-kept"
            tone={kept !== null && kept < TARGET ? "warn" : null}
            notMeasured={!planState.loading && !planState.error && kept === null ? { label: "No planned slot", reason: "No planned slot finished in this period", fix: { href: "/planning/board", label: "Planning board" } } : null}
            detail={<><b>{num(ps.done)} of {num(finishedSlots(ps))}</b> slots · target {TARGET}%</>}
            compare={{ label: vs, previous: psBefore.adherence_pct }}
            visual={<Sparkline values={days.map((row) => row.adherence)} color={CHART.good} label="Done in slot % per day" />}
            info={{ how: "Planned slots done in their own slot (same day, shift and machine), out of the slots that have finished. Target 92%.", period: period.label }} />
          <KpiTile label="Different from plan" scope="period" periodTag={period.tag} value={rs.off_plan} unit="runs" state={runsState} testId="kpi-off-plan"
            tone={Number(rs.off_plan) > 0 ? "warn" : null}
            detail={<>{num(rs.late)} later · {num(rs.early)} earlier · {num(rs.other_shift)} other shift · {num(rs.other_machine)} other machine</>}
            compare={{ label: vs, previous: rsBefore.off_plan, good: "down" }}
            onOpen={() => setList("look")}
            info={{ how: "Floor runs that ran on another day, shift or machine than their slot (or, where card times are written, outside the planned shift).", period: period.label }} />
          <KpiTile label="Not run" scope="period" periodTag={period.tag} value={ps.not_run} unit="slots" state={planState} testId="kpi-not-run"
            tone={Number(ps.not_run) > 0 ? "alert" : null}
            detail={<>{num(ps.missed_slots)} went back to the queue</>}
            compare={{ label: vs, previous: psBefore.not_run, good: "down" }}
            onOpen={() => setList("look")}
            info={{ how: "Planned slots whose time passed with no floor entry. After 36 hours the card goes back to the queue.", period: period.label }} />
          <KpiTile label="Run before planning" scope="period" periodTag={period.tag} value={rs.unplanned} unit="runs" state={runsState} testId="kpi-before-planning"
            detail={<>of <b>{num(rs.runs)}</b> runs · {pct(percentOf(rs.unplanned, rs.runs))}</>}
            compare={{ label: vs, previous: rsBefore.unplanned, good: "down" }}
            onOpen={() => setList("look")}
            info={{ how: "Floor runs logged while the stage had no slot; the planner placed the slot from the log afterwards.", period: period.label }} />
          <KpiTile label="Stage finished late" scope="period" periodTag={period.tag} value={lateStages(ps)} unit="card stages" state={planState} testId="kpi-late"
            tone={Number(lateStages(ps)) > 0 ? "warn" : null}
            detail={<>on time <b>{pct(ps.on_time_pct)}</b> of {num(ps.stages_finished)}{openLate ? <> · {num(openLate)} open past finish</> : null}</>}
            compare={{ label: vs, previous: lateStages(psBefore), good: "down" }}
            onOpen={() => setList("look")}
            info={{ how: "Card stages that finished after their last planned slot ended.", period: period.label }} />
          <KpiTile label="Average planned load" scope="period" periodTag={period.tag} format="percent" value={ps.avg_load_pct} state={planState} testId="kpi-load"
            tone={Number(ps.avg_load_pct) > 100 ? "alert" : null}
            detail="planned against machine capacity"
            compare={{ label: vs, previous: psBefore.avg_load_pct, good: "none" }}
            info={{ how: "Planned load against each machine's capacity per shift, averaged over every planned machine-shift.", period: period.label }} />
        </KpiRow>
      </Refreshing>

      <Refreshing busy={busy}>
        <ReportGrid wide>
          <ReportPanel title="By day" hint="Planned slots of each day by what happened to them." state={planState} skeletonHeight={240}>
            <ReportBarChart data={days} x="date" xFormat={(value) => dateShort(value)} unit="slots" height={240}
              series={[
                { key: "done", label: "As planned", color: CHART.good, stack: "s" },
                { key: "different", label: "Different", color: CHART.warn, stack: "s" },
                { key: "not_run", label: "Not run", color: CHART.bad, stack: "s" },
                { key: "before", label: "Before planning", color: CHART.c4, stack: "s" },
              ]}
              emptyText="No planned slots in this period."
              ariaLabel={`Planned slots per day by result, ${period.label}`} />
          </ReportPanel>
          <ReportPanel title="Where the slots went" hint={`All ${num(ps.slots)} planned slots of the period.`} state={planState}>
            <StackedBar format={(value) => num(value)} parts={[
              { label: "Done in slot", value: ps.done, color: CHART.good },
              { label: "Partly", value: ps.partly, color: CHART.c6 },
              { label: "Other day or shift", value: ps.moved, color: CHART.warn },
              { label: "Not run", value: ps.not_run, color: CHART.bad },
              { label: "Upcoming or running", value: Number(ps.upcoming || 0) + Number(ps.in_progress || 0), color: CHART.neutral },
            ]} />
            <DrawerFacts className="mt-4" items={[
              { label: "Floor runs", value: num(rs.runs) },
              { label: "Runs as planned", value: `${num(rs.on_plan)} (${pct(rs.adherence_pct)})` },
              { label: "Cards planned", value: num(ps.cards) },
              { label: "Runs with card times", value: num(rs.time_written) },
            ]} />
          </ReportPanel>
        </ReportGrid>

        <ReportGrid cols={3} className="mt-3">
          <ReportPanel title="By stage" hint="Slots done in their slot." state={planState} reveal={false}>
            <ReportTable caption="Planned slots by stage" rows={plan.by_stage || []} rowKey={(row: any) => row.stage} pageSize={10}
              empty={{ title: "No stage was planned in this period." }}
              columns={breakdownColumns({ key: "stage", header: "Stage", card: "title", sortValue: (row) => stageWords(row.stage), cell: (row) => <span className="font-semibold">{stageWords(row.stage)}<span className="block text-[11.5px] font-normal text-muted-foreground">{num(row.cards)} cards</span></span> })} />
          </ReportPanel>
          <ReportPanel title="By shift" hint="Shift A 08:00–20:00 · Shift B 20:00–08:00." state={planState} reveal={false}>
            <ReportTable caption="Planned slots by shift" rows={plan.by_shift || []} rowKey={(row: any) => row.shift_code} pageSize={10}
              empty={{ title: "No shift was planned in this period." }}
              columns={breakdownColumns({ key: "shift", header: "Shift", card: "title", sortValue: (row) => row.shift_code, cell: (row) => <span className="font-semibold">{shiftWords(row.shift_code)}<span className="block text-[11.5px] font-normal text-muted-foreground">{num(row.cards)} cards</span></span> })} />
          </ReportPanel>
          <ReportPanel title="By machine" hint="Slots done in their slot, and the average planned load." state={planState} reveal={false}>
            <ReportTable caption="Planned slots by machine" rows={plan.by_machine || []} rowKey={(row: any) => row.machine_id} pageSize={10}
              empty={{ title: "No machine had a planned slot in this period." }}
              columns={breakdownColumns({ key: "machine", header: "Machine", card: "title", sortValue: (row) => machineName(row.machine_id), cell: (row) => <span className="font-semibold">{machineName(row.machine_id)}<span className="block text-[11.5px] font-normal text-muted-foreground">{stageWords(row.stage)}{loadWords(row)}</span></span> })} />
          </ReportPanel>
        </ReportGrid>

        <ReportPanel
          className="mt-3"
          id="exceptions"
          title="Where the plan did not hold"
          hint="Slots not run first, then stages finished late, runs on another day, shift or machine, and runs before planning. Tap a row for the card."
          state={list === "cards" || list === "runs" ? runsState : planState.loading || planState.error ? planState : runsState}
          tabs={[
            { key: "look", label: "Needs a look", count: exceptions.length },
            { key: "runs", label: "All runs", count: allRuns.length },
            { key: "cards", label: "Cards off plan", count: offCards.length },
          ]}
          tab={list}
          onTabChange={setList}
        >
          {list === "look" ? (
            <>
              <ReportTable caption="Where the plan did not hold, most serious first" rows={exceptions} rowKey={(row) => row.key} columns={exceptionColumns}
                rowHref={(row) => (row.cardId ? `/production/job-cards/${row.cardId}` : null)}
                rowTone={(row) => (row.rank <= 2 ? "alert" : "warn")}
                empty={{ title: "The plan held.", hint: `Every slot in this period ran as planned or is still to come.` }} testId="pva-exceptions" />
              {asPlanned ? (
                <button type="button" onClick={() => { setShowPlanned(true); setList("runs") }} className="rf-print-hide rf-focus mt-3 inline-flex min-h-9 items-center rounded-lg px-1 text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11" data-testid="pva-as-planned">
                  {num(asPlanned)} run{asPlanned === 1 ? "" : "s"} went as planned · show them ›
                </button>
              ) : null}
            </>
          ) : list === "runs" ? (
            <>
              <ReportTable caption="Floor runs, the ones off plan first" rows={runRows} rowKey={(row) => `${row.job_card_id}:${row.stage}:${row.run}:${row.actual_date}:${row.source}`} columns={runColumns}
                rowHref={(row) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)}
                rowTone={(row) => (row.status === "ON_PLAN" ? null : "warn")}
                empty={{ title: showPlanned ? "No floor run in this period." : "No run was off plan.", hint: !showPlanned && asPlanned ? `${num(asPlanned)} runs went as planned.` : undefined }} testId="pva-runs" />
              {asPlanned ? (
                <button type="button" onClick={() => setShowPlanned((value) => !value)} aria-expanded={showPlanned} className="rf-print-hide rf-focus mt-3 inline-flex min-h-9 items-center rounded-lg px-1 text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
                  {showPlanned ? `Hide the ${num(asPlanned)} runs as planned` : `Show the ${num(asPlanned)} runs as planned`}
                </button>
              ) : null}
            </>
          ) : (
            <ReportTable caption="Cards with at least one run off plan or before planning" rows={offCards} rowKey={(row) => row.job_card_id} columns={cardColumns}
              rowHref={(row) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)}
              empty={{ title: "No card had a run off plan.", hint: "Cards show here when at least one run differs from its slot." }} testId="pva-cards" />
          )}
        </ReportPanel>
      </Refreshing>
    </ReportPage>
  )
}

export default function PlanVsActualPage() {
  return (
    <RoleGate allow={["Owner", "Admin", "PlantManager", "Planner", "Production"]}>
      <ReportBoundary>
        <PlanVsActual />
      </ReportBoundary>
    </RoleGate>
  )
}
