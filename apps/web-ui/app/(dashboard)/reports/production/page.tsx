"use client"

// 30 Nov 2026 Reports R3 (Floor): Production, one page for Throughput and Operations command (decision 4).
// "Did the floor make what it should, and what is stopping it?" KPIs each in their unit, then tabs read from
// ?tab=: output | machines | operators | stopped | entry-delay. /reports/operations and the old analytics
// addresses open this page on the right tab. Machine use says "Not measured" with the reason while floor runs
// carry no start and end times (decision 10); the 7 × 24 grid shows only when at least half the runs are timed.
import { useMemo, useState } from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import {
  BarList,
  CHART,
  DrawerFacts,
  EmptyState,
  KpiRow,
  KpiTile,
  MissingData,
  NotMeasured,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  STAGE_COLORS,
  Sparkline,
  StatBlock,
  TabStrip,
  dateWords,
  exportReportExcel,
  hours,
  num,
  partState,
  pct,
  periodQuery,
  qty,
  stageWords,
  useReportPeriod,
  useReportPlant,
  whenIst,
  type ReportColumn,
  type ReportPeriod,
} from "@/components/reports/frame"
import { CalendarHeatmap } from "@/components/reports/primitives"
import { RoleGate } from "@/components/workspace/role-gate"
import { useAuth } from "@/context/AuthContext"
import { useProductionReport } from "@/hooks/use-analytics"
import { useFloorDowntime, useFloorEntryDelay, useFloorMachineHours, useFloorShortCloses } from "@/hooks/use-report-floor"
import { cardNumberKey, fewActiveBuckets, firstMeasured, machineUseState, shiftWords, stoppedReason, sumKey, unitOf } from "@/lib/floor-report"

const TABS = ["output", "machines", "operators", "stopped", "entry-delay"] as const
type Tab = (typeof TABS)[number]
const TAB_WORDS: Record<Tab, string> = { output: "Output", machines: "Machines", operators: "Operators", stopped: "Stopped work", "entry-delay": "Entry delay" }
const SCHEDULE_TARGET = 92 // decision 6: schedule kept, target 92%
const LATE_HOURS = 6

const tabOf = (value: string | null): Tab => (TABS as readonly string[]).includes(String(value)) ? (value as Tab) : "output"

/** The output charts: one per stage, each in its own unit, with the plan line where the stage is planned. */
const OUTPUT_STAGES: Array<{ stage: string; key: string; plan?: string; unit: "bamboos" | "pcs"; hint: string }> = [
  { stage: "WINDER", key: "winder_qty", plan: "winder_plan", unit: "bamboos", hint: "Good bamboos wound" },
  { stage: "OVEN", key: "oven_qty", plan: "oven_plan", unit: "bamboos", hint: "Good bamboos baked" },
  { stage: "PROCESS", key: "process_qty", plan: "process_plan", unit: "pcs", hint: "Good pieces processed" },
  { stage: "PACKING", key: "packing_qty", unit: "pcs", hint: "Pieces packed (boxes and packing forms)" },
]

function useTab(): [Tab, (next: Tab) => void] {
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const tab = tabOf(search?.get("tab") || null)
  const setTab = (next: Tab) => {
    const query = new URLSearchParams(search?.toString() || "")
    query.set("tab", next)
    router.replace(`${pathname}?${query.toString()}`, { scroll: false })
  }
  return [tab, setTab]
}

function Production() {
  const period = useReportPeriod()
  const { plantName } = useReportPlant()
  const { activePlant } = useAuth()
  const [tab, setTab] = useTab()
  const [excelBusy, setExcelBusy] = useState(false)
  const plant = activePlant || undefined
  const range = { from: period.from, to: period.to, plant: activePlant || null }

  const q = useProductionReport({ startDate: period.from, endDate: period.to, plant, granularity: period.granularity })
  const hoursQ = useFloorMachineHours(range, { enabled: tab === "machines" })
  const lagQ = useFloorEntryDelay(range, LATE_HOURS, { enabled: tab === "entry-delay" })
  const downtimeQ = useFloorDowntime(range, { enabled: tab === "stopped" })
  const shortQ = useFloorShortCloses(range, { enabled: tab === "stopped" })

  const data: any = q.data || {}
  const s: any = data.summary || {}
  const before: any = data.compare?.summary || {}
  const series: any[] = useMemo(() => (Array.isArray(data.series) ? data.series : []), [data.series])
  const planSeries: any[] = useMemo(() => (Array.isArray(data.plan_series) ? data.plan_series : []), [data.plan_series])
  const machines: any[] = useMemo(() => (Array.isArray(data.machine_utilization) ? data.machine_utilization : []), [data.machine_utilization])
  const operators: any[] = useMemo(() => (Array.isArray(data.operators) ? data.operators : []), [data.operators])
  const blocked: any[] = useMemo(() => (Array.isArray(data.blocked_rows) ? data.blocked_rows : []).slice().sort((a: any, b: any) => cardNumberKey(a.job_card_no).localeCompare(cardNumberKey(b.job_card_no))), [data.blocked_rows])
  const meta = data.meta
  const vs = period.compareLabel
  const floorState = partState(q, "series")

  // Stage totals: the server's keys, else the sum of the daily series (the same numbers, before a server restart).
  const stageTotal = (key: string) => firstMeasured(s[key], sumKey(series, key))
  const packed = firstMeasured(s.packed_qty, sumKey(series, "packing_qty"))
  const winding = stageTotal("winder_qty")
  const oven = stageTotal("oven_qty")
  const processed = stageTotal("process_qty")
  const planOf = (stage: string) => firstMeasured(s[`${stage}_plan_qty`])
  const stageRows: any[] = Array.isArray(data.stage_output) ? data.stage_output : []
  const stageRow = (stage: string) => stageRows.find((row) => row.stage === stage)
  const rejectOf = (stage: string) => firstMeasured(s[`${stage.toLowerCase()}_reject_percent`], stageRow(stage)?.reject_percent)
  const use = data.machine_use
    ? { measured: data.machine_use.measured as boolean | null, reason: data.machine_use.reason as string | null, hourGrid: Boolean(data.machine_use.hour_grid), timed: data.machine_use.timed_runs as number | null }
    : machineUseState(s.runs, s.untimed_runs)
  const beforeUse = machineUseState(before.runs, before.untimed_runs)

  // Merged chart rows: output and plan per bucket.
  const chartRows = useMemo(() => {
    const plans = new Map(planSeries.map((row: any) => [row.bucket, row]))
    return series.map((row: any) => ({ ...row, ...(plans.get(row.bucket) || {}), bucket: row.bucket }))
  }, [series, planSeries])
  const spark = (key: string) => series.map((row: any) => Number(row[key] || 0))

  const planLine = (done: number | null, planned: number | null, unit: string) =>
    planned ? <>plan <b>{qty(planned, unit)}</b> · {pct(((done || 0) * 100) / planned, 0)}</> : <span>no plan in this period</span>

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Production",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [
          { name: "Output per day", rows: chartRows, columns: [
            { head: "Day", width: 13, value: (row: any) => dateWords(row.bucket) },
            { head: "Winding bamboos", width: 16, value: (row: any) => row.winder_qty ?? 0, fmt: "#,##0" },
            { head: "Winding plan", width: 14, value: (row: any) => row.winder_plan ?? "", fmt: "#,##0" },
            { head: "Oven bamboos", width: 14, value: (row: any) => row.oven_qty ?? 0, fmt: "#,##0" },
            { head: "Oven plan", width: 12, value: (row: any) => row.oven_plan ?? "", fmt: "#,##0" },
            { head: "Process pcs", width: 13, value: (row: any) => row.process_qty ?? 0, fmt: "#,##0" },
            { head: "Process plan", width: 13, value: (row: any) => row.process_plan ?? "", fmt: "#,##0" },
            { head: "Packed pcs", width: 12, value: (row: any) => row.packing_qty ?? 0, fmt: "#,##0" },
          ] },
          { name: "Machines", rows: machines, columns: [
            { head: "Machine", width: 26, value: (row: any) => row.machine_name || row.machine_code },
            { head: "Stage", width: 12, value: (row: any) => stageWords(row.stage) },
            { head: "Runs", width: 8, value: (row: any) => row.runs, fmt: "#,##0" },
            { head: "Runs with no times", width: 12, value: (row: any) => row.untimed_runs, fmt: "#,##0" },
            { head: "Good", width: 11, value: (row: any) => row.good, fmt: "#,##0" },
            { head: "Unit", width: 9, value: (row: any) => unitOf(row.unit, row.stage) },
            { head: "Run hours", width: 10, value: (row: any) => row.run_hours, fmt: "0.0" },
            { head: "Available hours", width: 12, value: (row: any) => row.available_hours, fmt: "#,##0" },
            { head: "Use %", width: 9, value: (row: any) => (Number(row.runs) && Number(row.untimed_runs) >= Number(row.runs) ? "Not measured" : row.utilization_percent ?? "") },
          ] },
          { name: "Operators", rows: operators, columns: [
            { head: "Operator", width: 24, value: (row: any) => row.operator || "Not recorded" },
            { head: "Stage", width: 12, value: (row: any) => row.stage_label || stageWords(row.stage) },
            { head: "Runs", width: 8, value: (row: any) => row.runs, fmt: "#,##0" },
            { head: "Good", width: 11, value: (row: any) => row.good, fmt: "#,##0" },
            { head: "Unit", width: 9, value: (row: any) => unitOf(row.unit, row.stage) },
            { head: "Rejected", width: 10, value: (row: any) => row.rejected, fmt: "#,##0" },
            { head: "Reject %", width: 9, value: (row: any) => row.reject_pct ?? "" },
            { head: "Cards", width: 8, value: (row: any) => row.cards, fmt: "#,##0" },
            { head: "Shifts", width: 8, value: (row: any) => row.shifts_worked, fmt: "#,##0" },
          ] },
          { name: "Stopped cards", rows: blocked, columns: [
            { head: "Job card", width: 12, value: (row: any) => row.job_card_no },
            { head: "Customer", width: 28, value: (row: any) => row.customer_name || "" },
            { head: "Stage", width: 12, value: (row: any) => stageWords(row.current_stage) },
            { head: "Why", width: 30, value: (row: any) => stoppedReason(row.reason, stageWords(row.current_stage)) },
          ] },
        ],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const tabs = TABS.map((key) => ({
    key,
    label: TAB_WORDS[key],
    count: key === "stopped" && Number.isFinite(Number(s.blocked_jobs)) ? Number(s.blocked_jobs) : key === "machines" ? machines.filter((row) => Number(row.runs)).length || null : key === "operators" ? operators.length || null : null,
  }))

  return (
    <ReportPage
      title="Production"
      purpose="Did the floor make what it should, and what is stopping it? Each stage in its own unit: bamboos at Winding and Oven, pieces at Process and Packing."
      plant={plantName}
      period={period}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => void q.refetch()}
      refreshing={q.isFetching}
      onExcel={excel}
      excelBusy={excelBusy}
      testId="reports-production-page"
    >
      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={4}>
          <KpiTile label="Packed" scope="period" periodTag={period.tag} value={packed} unit="pcs" state={floorState} testId="kpi-packed"
            detail={planLine(packed, planOf("process"), "pcs")} compare={{ label: vs, previous: before.packed_qty }}
            visual={<Sparkline values={spark("packing_qty")} color={STAGE_COLORS.PACKING} label="Packed pcs per bucket" />}
            info={{ how: "Pieces packed in the period (boxes, or the packing form for cards packed the old way). The plan is the pieces planned at Process in the same days.", period: period.label, calculatedAt: meta?.calculated_at }}
            onOpen={() => setTab("output")} />
          <KpiTile label="Winding" scope="period" periodTag={period.tag} value={winding} unit="bamboos" state={floorState} testId="kpi-winding"
            detail={planLine(winding, planOf("winder"), "bamboos")} compare={{ label: vs, previous: before.winder_qty }}
            visual={<Sparkline values={spark("winder_qty")} color={STAGE_COLORS.WINDER} label="Bamboos wound per bucket" />}
            info={{ how: "Good bamboos wound in the period. Wound and baked bamboos are never added together.", period: period.label, calculatedAt: meta?.calculated_at }}
            onOpen={() => setTab("output")} />
          <KpiTile label="Oven" scope="period" periodTag={period.tag} value={oven} unit="bamboos" state={floorState} testId="kpi-oven"
            detail={planLine(oven, planOf("oven"), "bamboos")} compare={{ label: vs, previous: before.oven_qty }}
            visual={<Sparkline values={spark("oven_qty")} color={STAGE_COLORS.OVEN} label="Bamboos baked per bucket" />}
            info={{ how: "Good bamboos baked in the period (the same bamboos counted at Winding are not added in).", period: period.label, calculatedAt: meta?.calculated_at }}
            onOpen={() => setTab("output")} />
          <KpiTile label="Process" scope="period" periodTag={period.tag} value={processed} unit="pcs" state={floorState} testId="kpi-process"
            detail={planLine(processed, planOf("process"), "pcs")} compare={{ label: vs, previous: before.process_qty }}
            visual={<Sparkline values={spark("process_qty")} color={STAGE_COLORS.PROCESS} label="Pieces processed per bucket" />}
            info={{ how: "Good pieces out of Process in the period.", period: period.label, calculatedAt: meta?.calculated_at }}
            onOpen={() => setTab("output")} />
          <KpiTile label="Rejected at Process" scope="period" periodTag={period.tag} format="percent" value={rejectOf("PROCESS")} state={floorState} testId="kpi-rejected"
            notMeasured={rejectOf("PROCESS") === null && !floorState.loading && !floorState.error ? { reason: "Nothing went through Process in this period" } : null}
            detail={<>Winding <b>{pct(rejectOf("WINDER"))}</b> · Oven <b>{pct(rejectOf("OVEN"))}</b></>}
            compare={{ label: vs, previous: before.process_reject_percent, good: "down" }}
            info={{ how: "Rejected ÷ made at each stage, in the stage's own unit. Winding and Oven are bamboos, Process pieces.", period: period.label, calculatedAt: meta?.calculated_at }} />
          <KpiTile label="Schedule kept" scope="period" periodTag={period.tag} format="percent" value={s.schedule_adherence_percent} state={partState(q, "schedule_adherence_percent")} testId="kpi-schedule"
            tone={Number.isFinite(Number(s.schedule_adherence_percent)) && Number(s.schedule_adherence_percent) < SCHEDULE_TARGET ? "warn" : null}
            notMeasured={s.schedule_adherence_percent === null && Number(s.planned_slots) === 0 ? { label: "No planned slot", reason: "No planned slot finished in this period" } : null}
            detail={<><b>{num(s.planned_slots)}</b> planned slots · target {SCHEDULE_TARGET}%</>}
            compare={{ label: vs, previous: before.schedule_adherence_percent }}
            info={{ how: "Planned machine slots done in their own slot, out of the slots that have finished. Target 92%.", period: period.label, calculatedAt: meta?.calculated_at, rowsHref: `/reports/plan-vs-actual?${periodQuery(period)}`, rowsLabel: "Plan vs actual" }}
            href={`/reports/plan-vs-actual?${periodQuery(period)}`} />
          <KpiTile label="Machine use" scope="period" periodTag={period.tag} format="percent" value={s.avg_machine_utilization_percent} state={partState(q, "avg_machine_utilization_percent")} testId="kpi-machine-use"
            notMeasured={use.measured === false ? { reason: use.reason || "Floor runs have no start or end time", fix: s.runs ? { href: "/production/job-cards", label: "Add run times" } : undefined } : null}
            detail={<><b>{hours(s.run_hours)}</b> run of {num(s.available_hours)} h</>}
            note={use.measured && use.reason ? use.reason : undefined} noteTone="warn"
            compare={{ label: vs, previous: beforeUse.measured ? before.avg_machine_utilization_percent : null }}
            info={{ how: "Run hours ÷ available shift hours (24 h a day) of every active machine. Runs with no start or end time are left out; with none timed it is not measured.", period: period.label, calculatedAt: meta?.calculated_at }}
            onOpen={() => setTab("machines")} />
          <KpiTile label="Stopped" scope="now" value={s.blocked_jobs} unit="cards" state={partState(q, "blocked_jobs")} testId="kpi-stopped"
            tone={Number(s.blocked_jobs) > 0 ? "alert" : null}
            detail={<>of <b>{num(s.active_job_cards)}</b> open job cards</>}
            info={{ how: "Open cards on a QC hold, or whose current stage is planned but not started, as of now." }}
            onOpen={() => setTab("stopped")} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />

      <div className="rf-print-hide">
        <TabStrip ariaLabel="Production" value={tab} onChange={setTab} tabs={tabs} idPrefix="production" />
      </div>

      <div id="production-panel" role="tabpanel" aria-labelledby={`production-tab-${tab}`} data-testid={`production-tab-${tab}`}>
        <Refreshing busy={q.isPlaceholderData} dataKey={tab}>
          {tab === "output" ? (
            <OutputTab q={q} rows={chartRows} period={period} planOk={data.plan_ok !== false && planSeries.length > 0} machines={machines} data={data} />
          ) : tab === "machines" ? (
            <MachinesTab q={q} hoursQ={hoursQ} machines={machines} use={use} runs={s.runs} untimed={s.untimed_runs} />
          ) : tab === "operators" ? (
            <OperatorsTab q={q} rows={operators} period={period} />
          ) : tab === "stopped" ? (
            <StoppedTab q={q} blocked={blocked} pipeline={data.stage_pipeline || []} downtimeQ={downtimeQ} shortQ={shortQ} machines={machines} />
          ) : (
            <EntryDelayTab lagQ={lagQ} />
          )}
        </Refreshing>
      </div>
    </ReportPage>
  )
}

// ── Output ──────────────────────────────────────────────────────────────────────────────────────────────────

function OutputTab({ q, rows, period, planOk, machines, data }: { q: any; rows: any[]; period: ReportPeriod; planOk: boolean; machines: any[]; data: any }) {
  const state = partState(q, "series")
  const slitting = sumKey(rows, "slitting_qty")
  const stages = slitting ? [{ stage: "SLITTING", key: "slitting_qty", plan: "slitting_plan", unit: "pcs" as const, hint: "Good pieces slit" }, ...OUTPUT_STAGES] : OUTPUT_STAGES
  const ran = machines.filter((row) => Number(row.runs) > 0)
  const byUnit = (unit: "bamboos" | "pcs") => ran.filter((row) => unitOf(row.unit, row.stage) === unit).sort((a, b) => Number(b.good || 0) - Number(a.good || 0))
  const rejects: any[] = Array.isArray(data.rejects) ? data.rejects : []
  const stageDays: any[] = Array.isArray(data.stage_days) ? data.stage_days : []
  return (
    <div className="space-y-3">
      <ReportGrid cols={2}>
        {stages.map((item) => {
          const total = sumKey(rows, item.key)
          const planned = item.plan && planOk ? sumKey(rows, item.plan) : null
          const sparse = fewActiveBuckets(rows, [item.key])
          const label = stageWords(item.stage)
          return (
            <ReportPanel key={item.stage} title={`${label} · ${item.unit}`} state={state} skeletonHeight={200} reveal={false}
              hint={<>{item.hint} per {period.granularity}{item.plan ? (planOk ? ", with the plan line" : "; no plan in this period") : " (packing is not planned)"}.</>}>
              {sparse ? (
                <div>
                  <p className="mb-2 text-[12px] text-muted-foreground">Only on {rows.filter((row) => Number(row[item.key] || 0)).length} {period.granularity === "day" ? "days" : `${period.granularity}s`} in this period, so the days are listed instead of a chart.</p>
                  <BarList unit={item.unit} rows={rows.filter((row) => Number(row[item.key] || 0) || Number(item.plan ? row[item.plan] || 0 : 0)).map((row) => ({
                    key: row.bucket,
                    label: period.granularity === "week" ? `Week of ${dateWords(row.bucket)}` : dateWords(row.bucket),
                    value: Number(row[item.key] || 0),
                    color: STAGE_COLORS[item.stage],
                    detail: item.plan && planOk && Number(row[item.plan] || 0) ? `plan ${qty(row[item.plan], item.unit)} · ${pct((Number(row[item.key] || 0) * 100) / Number(row[item.plan]), 0)}` : undefined,
                  }))} />
                </div>
              ) : (
                <ReportBarChart data={rows} x="bucket" granularity={period.granularity} unit={item.unit} height={200}
                  series={[{ key: item.key, label, color: STAGE_COLORS[item.stage] }]}
                  line={item.plan && planOk ? { key: item.plan, label: "Plan", dashed: true } : undefined}
                  emptyText={`Nothing at ${label} in this period.`}
                  ariaLabel={`${label} ${item.unit} per ${period.granularity}, ${period.label}`} />
              )}
              <p className="mt-2 text-[12px] text-muted-foreground">
                Total <b className="text-foreground">{qty(total, item.unit)}</b>
                {planned ? <> · plan {qty(planned, item.unit)} · <b className="text-foreground">{pct(((total || 0) * 100) / planned, 0)}</b> of plan</> : null}
              </p>
            </ReportPanel>
          )
        })}
      </ReportGrid>

      <ReportGrid cols={2}>
        <ReportPanel title="Output per machine · bamboos" hint="Good bamboos each Winding and Oven machine made. Tap Machines for run hours and use." state={partState(q, "avg_machine_utilization_percent")} reveal={false}>
          <BarList unit="bamboos" emptyText="No Winding or Oven machine ran in this period."
            rows={byUnit("bamboos").map((row) => ({ key: row.machine_id, label: row.machine_name || row.machine_code, value: Number(row.good || 0), color: STAGE_COLORS[row.stage] || CHART.c2, detail: `${stageWords(row.stage)} · ${num(row.runs)} runs` }))} />
        </ReportPanel>
        <ReportPanel title="Output per machine · pcs" hint="Good pieces each Process and Packing machine made." state={partState(q, "avg_machine_utilization_percent")} reveal={false}>
          <BarList unit="pcs" emptyText="No Process or Packing machine ran in this period."
            rows={byUnit("pcs").map((row) => ({ key: row.machine_id, label: row.machine_name || row.machine_code, value: Number(row.good || 0), color: STAGE_COLORS[row.stage] || CHART.c3, detail: `${stageWords(row.stage)} · ${num(row.runs)} runs` }))} />
        </ReportPanel>
      </ReportGrid>

      <ReportGrid cols={2}>
        <ReportPanel title="Rejected, by reason" hint="What the floor wrote as the reason, each stage in its own unit." state={state} reveal={false}>
          {rejects.length ? (
            <div className="space-y-3">
              {(["bamboos", "pcs"] as const).map((unit) => {
                const list = rejects.filter((row) => unitOf(row.unit, row.stage) === unit)
                if (!list.length) return null
                return (
                  <div key={unit}>
                    <p className="mb-1 text-[12px] font-semibold text-muted-foreground">{unit === "bamboos" ? "Bamboos (Winding, Oven)" : "Pieces (Process, Packing)"}</p>
                    <BarList unit={unit} rows={list.slice(0, 8).map((row, index) => ({
                      key: `${row.stage}-${row.reason}-${index}`,
                      label: `${row.stage_label || stageWords(row.stage)} · ${row.reason}`,
                      value: Number(row.qty || 0),
                      color: CHART.bad,
                      detail: `${num(row.events)} run${Number(row.events) === 1 ? "" : "s"}`,
                    }))} />
                  </div>
                )
              })}
            </div>
          ) : (
            <EmptyState title="Nothing rejected in this period." hint="Rejects written on a run show here with their reason." />
          )}
        </ReportPanel>
        <ReportPanel title="Days a card spends at each stage" hint="Average days from a stage's first run to its close, for stages closed in the period." state={state} reveal={false}>
          {stageDays.length ? (
            <BarList unit="days" rows={stageDays.map((row) => ({ key: row.stage, label: row.label || stageWords(row.stage), value: Number(row.avg_days || 0), color: STAGE_COLORS[row.stage] || CHART.c1, detail: `${num(row.samples)} card stages` }))} />
          ) : (
            <EmptyState title="No stage closed in this period." />
          )}
        </ReportPanel>
      </ReportGrid>
    </div>
  )
}

// ── Machines ────────────────────────────────────────────────────────────────────────────────────────────────

function MachinesTab({ q, hoursQ, machines, use, runs, untimed }: { q: any; hoursQ: any; machines: any[]; use: { measured: boolean | null; reason: string | null; hourGrid: boolean; timed: number | null }; runs: unknown; untimed: unknown }) {
  const [machineKey, setMachineKey] = useState("")
  const grid: any[] = Array.isArray(hoursQ.data?.machines) ? hoursQ.data.machines : []
  const shown = grid.find((row) => row.key === machineKey) || grid[0]
  const values = useMemo(() => (shown?.heatmap ? (shown.heatmap as number[][]).flat().map((cell) => Number(cell) || 0) : Array.from({ length: 168 }, () => 0)), [shown])
  const columns: Array<ReportColumn<any>> = [
    { key: "machine", header: "Machine", card: "title", sortValue: (row) => row.machine_name || row.machine_code, cell: (row) => (
      <span><span className="font-semibold">{row.machine_name || row.machine_code}</span><span className="block text-[11.5px] text-muted-foreground">{row.machine_code}</span></span>
    ) },
    { key: "stage", header: "Stage", card: "meta", sortValue: (row) => stageWords(row.stage), cell: (row) => stageWords(row.stage) },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.runs || 0), cell: (row) => num(row.runs) },
    { key: "good", header: "Output", align: "right", card: "value", sortValue: (row) => Number(row.good || 0), cell: (row) => (Number(row.runs) ? qty(row.good, unitOf(row.unit, row.stage)) : "—") },
    { key: "hours", header: "Run hours", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.run_hours || 0), cell: (row) => (Number(row.runs) && Number(row.untimed_runs) >= Number(row.runs) ? <span className="text-muted-foreground">No times</span> : hours(row.run_hours)) },
    { key: "use", header: "Use", align: "right", card: "fact", sortValue: (row) => (machineUseState(row.runs, row.untimed_runs).measured ? Number(row.utilization_percent || 0) : null), cell: (row) => {
      const state = machineUseState(row.runs, row.untimed_runs)
      if (!Number(row.runs)) return <span className="text-muted-foreground">Did not run</span>
      if (!state.measured) return <span className="text-muted-foreground" title={state.reason || undefined}>Not measured</span>
      return <span className="font-semibold tabular-nums">{pct(row.utilization_percent)}</span>
    } },
    { key: "untimed", header: "Runs with no times", align: "right", hideBelow: "lg", sortValue: (row) => Number(row.untimed_runs || 0), cell: (row) => (Number(row.untimed_runs) ? <span className="font-semibold text-signal-amber-ink">{num(row.untimed_runs)}</span> : "0") },
  ]
  return (
    <div className="space-y-3">
      <ReportPanel title="Machines" hint="Per machine: runs, output in its unit, run hours and use (run hours ÷ available shift hours). Tap a row for its facts." state={partState(q, "avg_machine_utilization_percent")} reveal={false}>
        <ReportTable caption="Machines, most runs first" columns={columns} rows={machines} rowKey={(row) => row.machine_id} initialSort={{ key: "runs", dir: "desc" }}
          rowTone={(row) => (Number(row.runs) && Number(row.untimed_runs) >= Number(row.runs) ? "warn" : null)}
          empty={{ title: "No active machine for this plant.", action: { href: "/masters/machines", label: "Machines in Masters" } }}
          drawer={{
            title: (row) => row.machine_name || row.machine_code,
            subtitle: (row) => `${stageWords(row.stage)} · ${row.machine_code}`,
            body: (row) => {
              const state = machineUseState(row.runs, row.untimed_runs)
              return (
                <div className="space-y-3">
                  <DrawerFacts items={[
                    { label: "Runs", value: num(row.runs) },
                    { label: "Good", value: qty(row.good, unitOf(row.unit, row.stage)) },
                    { label: "Made", value: qty(row.made, unitOf(row.unit, row.stage)) },
                    { label: "Rejected", value: qty(row.rejected, unitOf(row.unit, row.stage)) },
                    { label: "Run hours", value: state.timed ? hours(row.run_hours) : "No times" },
                    { label: "Available", value: `${num(row.available_hours)} h` },
                    { label: "Use", value: !Number(row.runs) ? "Did not run" : state.measured ? pct(row.utilization_percent) : "Not measured" },
                    { label: "Runs with no times", value: num(row.untimed_runs) },
                  ]} />
                  {state.measured === false && Number(row.runs) ? <NotMeasured reason={state.reason || ""} fix={{ href: "/production/job-cards", label: "Add run times on the cards" }} /> : null}
                </div>
              )
            },
          }} />
      </ReportPanel>

      <ReportPanel title="Machine use by hour" hint="Run hours logged in each hour of the week (7 × 24). Shown when at least half the runs carry start and end times." reveal={false}
        state={use.hourGrid ? partState(hoursQ, "machines") : undefined}
        extra={use.hourGrid && grid.length > 1 ? (
          <label className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
            Machine
            <select aria-label="Machine shown in the hour grid" value={shown?.key || ""} onChange={(event) => setMachineKey(event.target.value)}
              className="h-9 max-w-[14rem] rounded-lg border border-input bg-card px-2 text-[13px] text-foreground max-sm:h-11">
              {grid.map((row) => <option key={row.key} value={row.key}>{row.machine_name || row.label}</option>)}
            </select>
          </label>
        ) : undefined}>
        {use.hourGrid ? (
          shown ? (
            <CalendarHeatmap rows={7} cols={24} values={values} rowLabels={hoursQ.data?.day_labels || ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]} colLabels={hoursQ.data?.hour_labels || Array.from({ length: 24 }, (_, index) => String(index).padStart(2, "0"))} unit=" h" />
          ) : <EmptyState title="No machine ran in this period." />
        ) : (
          <NotMeasured label="Hour grid not shown"
            reason={`It needs start and end times on at least half the runs; ${num(use.timed ?? 0)} of ${num(runs)} runs have them${Number(untimed) ? ` (${num(untimed)} have none)` : ""}.`}
            fix={Number(runs) ? { href: "/production/job-cards", label: "Add run times on the cards" } : undefined} />
        )}
      </ReportPanel>
    </div>
  )
}

// ── Operators ───────────────────────────────────────────────────────────────────────────────────────────────

function OperatorsTab({ q, rows, period }: { q: any; rows: any[]; period: ReportPeriod }) {
  const columns: Array<ReportColumn<any>> = [
    { key: "operator", header: "Operator", card: "title", sortValue: (row) => row.operator || "", cell: (row) => (
      <span><span className="font-semibold">{row.operator || "Not recorded"}</span>{row.operator_code ? <span className="block text-[11.5px] text-muted-foreground">{row.operator_code}</span> : null}</span>
    ) },
    { key: "stage", header: "Stage", card: "meta", sortValue: (row) => row.stage_label || stageWords(row.stage), cell: (row) => row.stage_label || stageWords(row.stage) },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.runs || 0), cell: (row) => num(row.runs) },
    { key: "good", header: "Good", align: "right", card: "value", sortValue: (row) => Number(row.good || 0), cell: (row) => <b>{qty(row.good, unitOf(row.unit, row.stage))}</b> },
    { key: "rejected", header: "Rejected", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.rejected || 0), cell: (row) => qty(row.rejected, unitOf(row.unit, row.stage)) },
    { key: "reject", header: "Reject %", align: "right", card: "fact", sortValue: (row) => row.reject_pct, cell: (row) => (
      row.reject_pct === null || row.reject_pct === undefined ? <span className="text-muted-foreground">—</span>
        : <span className={Number(row.reject_pct) > 5 ? "font-semibold text-signal-rose-ink" : Number(row.reject_pct) > 2 ? "font-semibold text-signal-amber-ink" : ""}>{pct(row.reject_pct)}</span>
    ) },
    { key: "hours", header: "Hours", align: "right", hideBelow: "lg", sortValue: (row) => row.hours, cell: (row) => (row.hours === null || row.hours === undefined ? <span className="text-muted-foreground" title="No run had a start and end time">No times</span> : hours(row.hours)) },
    { key: "cards", header: "Cards", align: "right", hideBelow: "lg", sortValue: (row) => Number(row.cards || 0), cell: (row) => num(row.cards) },
    { key: "shifts", header: "Shifts", align: "right", hideBelow: "xl", sortValue: (row) => Number(row.shifts_worked || 0), cell: (row) => num(row.shifts_worked) },
  ]
  const totals = (["WINDER", "OVEN", "PROCESS"] as const).map((stage) => ({ stage, good: sumKey(rows.filter((row) => row.stage === stage), "good") }))
  return (
    <ReportPanel title="Operators" hint="Good and rejected output per operator and stage, each in the stage's unit (never added across stages)." state={partState(q, "series")} reveal={false}
      action={{ href: `/reports/employees?${periodQuery(period)}`, label: "Employee performance" }}>
      <div className="mb-3 flex flex-wrap gap-6">
        {totals.map((item) => (
          <StatBlock key={item.stage} value={qty(item.good ?? 0, unitOf(null, item.stage))} label={item.stage === "WINDER" ? "Wound" : item.stage === "OVEN" ? "Baked" : "Processed"} detail={stageWords(item.stage)} />
        ))}
      </div>
      <ReportTable caption="Operators, most good output first within each unit" columns={columns} rows={rows} rowKey={(row) => `${row.operator_key}-${row.stage}`}
        initialSort={{ key: "runs", dir: "desc" }}
        empty={{ title: "No floor run with an operator in this period.", hint: "The operator is chosen on every floor log." }}
        drawer={{
          title: (row) => row.operator || "Not recorded",
          subtitle: (row) => `${row.stage_label || stageWords(row.stage)} · ${period.label}`,
          body: (row) => (
            <DrawerFacts items={[
              { label: "Runs", value: num(row.runs) },
              { label: "Good", value: qty(row.good, unitOf(row.unit, row.stage)) },
              { label: "Made", value: qty(row.made, unitOf(row.unit, row.stage)) },
              { label: "Rejected", value: `${qty(row.rejected, unitOf(row.unit, row.stage))} (${pct(row.reject_pct)})` },
              { label: "Hours on cards", value: row.hours === null || row.hours === undefined ? "No times" : hours(row.hours) },
              { label: "Cards", value: num(row.cards) },
              { label: "Shifts worked", value: num(row.shifts_worked) },
              { label: "Last run", value: whenIst(row.last_activity_at) },
            ]} />
          ),
          footer: () => (
            <Link href={`/reports/employees?${periodQuery(period)}`} className="erp-btn-primary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Employee performance ›</Link>
          ),
        }} />
    </ReportPanel>
  )
}

// ── Stopped work ────────────────────────────────────────────────────────────────────────────────────────────

function StoppedTab({ q, blocked, pipeline, downtimeQ, shortQ, machines }: { q: any; blocked: any[]; pipeline: any[]; downtimeQ: any; shortQ: any; machines: any[] }) {
  const machineName = (id: unknown, code?: unknown) => machines.find((row) => String(row.machine_id) === String(id))?.machine_name || String(code || "Machine not in Masters")
  const downtime: any[] = Array.isArray(downtimeQ.data) ? downtimeQ.data : []
  const shorts: any[] = Array.isArray(shortQ.data) ? shortQ.data : []
  const columns: Array<ReportColumn<any>> = [
    { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.job_card_no), cell: (row) => (
      <span><span className="font-semibold text-primary">{row.job_card_no || "Job card"}</span><span className="block text-[11.5px] text-muted-foreground">{row.customer_name || ""}</span></span>
    ) },
    { key: "why", header: "Why it is stopped", card: "meta", sortValue: (row) => stoppedReason(row.reason, stageWords(row.current_stage)), cell: (row) => <span className="font-semibold text-signal-rose-ink">{stoppedReason(row.reason, stageWords(row.current_stage))}</span> },
    { key: "stage", header: "Stage", card: "fact", hideBelow: "md", sortValue: (row) => stageWords(row.current_stage), cell: (row) => stageWords(row.current_stage) },
    { key: "qty", header: "Card qty", align: "right", card: "value", sortValue: (row) => Number(row.planned_qty || 0), cell: (row) => qty(row.planned_qty, "pcs") },
  ]
  return (
    <div className="space-y-3">
      <ReportGrid wide>
        <ReportPanel title="Stopped cards" hint="Open cards on a QC hold, or whose stage is planned but not started, oldest card first. Tap a row for the card." state={partState(q, "blocked_jobs")} reveal={false}>
          <ReportTable caption="Stopped cards, oldest first" columns={columns} rows={blocked} rowKey={(row) => row.job_card_id || row.job_card_no}
            rowHref={(row) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)} rowTone={() => "alert"}
            empty={{ title: "Nothing is stopped right now.", hint: "Every open card is running or waiting its turn." }} />
        </ReportPanel>
        <ReportPanel title="Open cards by stage" hint="Where the open job cards are now." state={partState(q, "active_job_cards")} reveal={false}>
          <BarList unit="cards" emptyText="No open job card."
            rows={pipeline.map((row: any) => ({ key: row.stage_type, label: stageWords(row.stage_type), value: Number(row.count || 0), color: STAGE_COLORS[String(row.stage_type)] || CHART.c1 }))} />
        </ReportPanel>
      </ReportGrid>
      <ReportGrid cols={2}>
        <ReportPanel title="Machine downtime" hint="Stops logged in the period, with the reason." state={partState(downtimeQ)} reveal={false} action={{ href: "/operations/control", label: "Operations control" }}>
          <ReportTable caption="Machine downtime, longest first" rows={downtime} rowKey={(row) => row.id} initialSort={{ key: "minutes", dir: "desc" }}
            empty={{ title: "No downtime logged in this period." }}
            columns={[
              { key: "machine", header: "Machine", card: "title", sortValue: (row) => machineName(row.machine_id, row.machine_code), cell: (row) => <span className="font-semibold">{machineName(row.machine_id, row.machine_code)}</span> },
              { key: "reason", header: "Reason", card: "meta", sortValue: (row) => row.reason_label || row.reason_code, cell: (row) => row.reason_label || stageWords(row.reason_code) },
              { key: "minutes", header: "Stopped", align: "right", card: "value", sortValue: (row) => Number(row.duration_minutes || 0), cell: (row) => (row.duration_minutes === null || row.duration_minutes === undefined ? "Still stopped" : hours(Number(row.duration_minutes) / 60)) },
              { key: "kind", header: "Kind", card: "fact", hideBelow: "md", sortValue: (row) => (row.is_planned ? 1 : 0), cell: (row) => (row.is_planned ? "Planned" : "Not planned") },
              { key: "when", header: "From", card: "fact", hideBelow: "lg", sortValue: (row) => row.started_at, cell: (row) => whenIst(row.started_at) },
            ]} />
        </ReportPanel>
        <ReportPanel title="Short-closed cards" hint="Cards closed below their quantity in the period: the gap, the reason and what was decided." state={partState(shortQ)} reveal={false}>
          <ReportTable caption="Short-closed cards, newest first" rows={shorts} rowKey={(row) => row.id}
            rowHref={(row) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)}
            empty={{ title: "No card was short-closed in this period." }}
            columns={[
              { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.job_card_no), cell: (row) => <span className="font-semibold text-primary">{row.job_card_no || "Job card"}</span> },
              { key: "gap", header: "Gap", align: "right", card: "value", sortValue: (row) => Number(row.gap_qty || 0), cell: (row) => <span className="font-semibold text-signal-rose-ink">{qty(row.gap_qty, unitOf(null, row.stage_type))}</span> },
              { key: "reason", header: "Reason", card: "meta", sortValue: (row) => row.reason_label || row.reason_code, cell: (row) => row.reason_label || stageWords(row.reason_code) },
              { key: "decision", header: "Decision", card: "fact", hideBelow: "md", sortValue: (row) => row.decision, cell: (row) => ({ CARRY_FORWARD: "Carried forward", SHORT_CLOSE_SO: "Order line short-closed", HOLD: "On hold", CLOSE: "Closed" } as Record<string, string>)[row.decision] || stageWords(row.decision) },
              { key: "when", header: "When", card: "fact", hideBelow: "lg", sortValue: (row) => row.created_at, cell: (row) => whenIst(row.created_at) },
            ]} />
        </ReportPanel>
      </ReportGrid>
    </div>
  )
}

// ── Entry delay ─────────────────────────────────────────────────────────────────────────────────────────────

function EntryDelayTab({ lagQ }: { lagQ: any }) {
  const lag: any = lagQ.data || {}
  const summary = lag.summary || {}
  const rows: any[] = Array.isArray(lag.laggard_rows) ? lag.laggard_rows : []
  const state = partState(lagQ)
  const sample = Number(summary.sample_size || 0)
  const minutesWords = (value: unknown) => hours(Number(value || 0) / 60)
  return (
    <div className="space-y-3">
      <KpiRow cols={3}>
        <KpiTile label="Median delay" scope="period" value={sample ? Number(summary.median_minutes || 0) : null} unit="min" state={state}
          notMeasured={!state.loading && !state.error && !sample ? { label: "Not measured", reason: "No stage entry has both an end time and an entry time" } : null}
          detail={<>half the entries were in within <b>{minutesWords(summary.median_minutes)}</b></>} />
        <KpiTile label="Slowest 1 in 10" scope="period" value={sample ? Number(summary.p90_minutes || 0) : null} unit="min" state={state}
          tone={Number(summary.p90_minutes || 0) > LATE_HOURS * 60 ? "warn" : null}
          notMeasured={!state.loading && !state.error && !sample ? { label: "Not measured", reason: "No entries to time" } : null}
          detail={<>9 in 10 entered within <b>{minutesWords(summary.p90_minutes)}</b></>} />
        <KpiTile label={`Entered over ${LATE_HOURS} h late`} scope="period" value={sample ? Number(summary.late_count || 0) : null} unit="entries" state={state}
          tone={Number(summary.late_count || 0) > 0 ? "alert" : null}
          notMeasured={!state.loading && !state.error && !sample ? { label: "Not measured", reason: "No entries to time" } : null}
          detail={<>of <b>{num(sample)}</b> entries timed</>} />
      </KpiRow>
      <ReportPanel title="Latest entries" hint="How long after a stage ended its output was entered, the longest first. Tap a row for the card." state={state} reveal={false}>
        <ReportTable caption="Stage entries, longest delay first" rows={rows} rowKey={(row) => `${row.job_card_id}-${row.stage_type}-${row.actual_end}`}
          initialSort={{ key: "lag", dir: "desc" }}
          rowHref={(row) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)}
          rowTone={(row) => (Number(row.lag_minutes) > LATE_HOURS * 60 ? "alert" : Number(row.lag_minutes) > 60 ? "warn" : null)}
          empty={{ title: "No stage entry with both an end time and an entry time in this period." }}
          columns={[
            { key: "card", header: "Job card", card: "title", sortValue: (row) => cardNumberKey(row.job_card_no), cell: (row) => <span className="font-semibold text-primary">{row.job_card_no || "Job card"}</span> },
            { key: "stage", header: "Stage", card: "meta", sortValue: (row) => stageWords(row.stage_type), cell: (row) => stageWords(row.stage_type) },
            { key: "ended", header: "Stage ended", card: "fact", hideBelow: "md", sortValue: (row) => row.actual_end, cell: (row) => whenIst(row.actual_end) },
            { key: "entered", header: "Entered", card: "fact", hideBelow: "md", sortValue: (row) => row.entered_at, cell: (row) => whenIst(row.entered_at) },
            { key: "lag", header: "Delay", align: "right", card: "value", sortValue: (row) => Number(row.lag_minutes || 0), cell: (row) => <span className={Number(row.lag_minutes) > LATE_HOURS * 60 ? "font-semibold text-signal-rose-ink" : Number(row.lag_minutes) > 60 ? "font-semibold text-signal-amber-ink" : ""}>{minutesWords(row.lag_minutes)}</span> },
            { key: "who", header: "Entered by", card: "fact", hideBelow: "lg", sortValue: (row) => row.entered_by, cell: (row) => <span>{row.entered_by || "—"}<span className="block text-[11.5px] text-muted-foreground">{shiftWords(row.shift_code)}</span></span> },
          ]} />
      </ReportPanel>
    </div>
  )
}

export default function ProductionReportPage() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Owner", "Admin"]}>
      <ReportBoundary>
        <Production />
      </ReportBoundary>
    </RoleGate>
  )
}
