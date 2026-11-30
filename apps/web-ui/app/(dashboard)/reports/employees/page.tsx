"use client"

// 30 Nov 2026 Reports R3 (Floor): Employee performance on the report frame. "Who made how much, with how many
// rejects and flagged readings?" Wound and baked bamboos are never added together (the old "Winding / Oven
// bamboos 2,250" card counted the same bamboos twice); one row per person per stage, in the stage's unit.
// A row opens the person's drawer: facts, output per day per stage, the shifts worked and the flagged readings.
import { useMemo, useState } from "react"
import Link from "next/link"

import {
  CHART,
  DrawerFacts,
  EmptyState,
  KpiRow,
  KpiTile,
  PartBody,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportPage,
  ReportPanel,
  ReportTable,
  STAGE_COLORS,
  Segmented,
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
  whenIst,
  type ReportColumn,
} from "@/components/reports/frame"
import { RoleGate } from "@/components/workspace/role-gate"
import { useAuth } from "@/context/AuthContext"
import { useEmployeeReport, type EmployeeFilters } from "@/hooks/use-report-floor"
import { departmentWord, type EmployeeRow, type EmployeeRun } from "@/lib/employee-report"
import { percentOf, shiftWords, sumKey, unitOf } from "@/lib/floor-report"

const STAGES = [
  { key: "all", label: "All stages" },
  { key: "WINDER", label: "Winding" },
  { key: "OVEN", label: "Oven" },
  { key: "PROCESS", label: "Process" },
] as const
const SHIFTS = [
  { key: "all", label: "All shifts" },
  { key: "SHIFT_A", label: "Shift A" },
  { key: "SHIFT_B", label: "Shift B" },
] as const
type StageKey = (typeof STAGES)[number]["key"]
type ShiftKey = (typeof SHIFTS)[number]["key"]

/** Good, made and rejected of one stage over the rows (one unit), with its reject %. */
function stageTotals(rows: EmployeeRow[] | undefined, stage: string) {
  const list = (rows || []).filter((row) => row.stage === stage)
  const made = sumKey(list as any[], "made")
  const rejected = sumKey(list as any[], "rejected")
  return { good: sumKey(list as any[], "good"), made, rejected, rejectPct: percentOf(rejected, made), operators: list.length }
}

function Employees() {
  const period = useReportPeriod()
  const { plantName } = useReportPlant()
  const { activePlant } = useAuth()
  const [stage, setStage] = useState<StageKey>("all")
  const [shift, setShift] = useState<ShiftKey>("all")
  const [department, setDepartment] = useState("")
  const [excelBusy, setExcelBusy] = useState(false)
  const filters: EmployeeFilters = { from: period.from, to: period.to, plant: activePlant || null, stage: stage === "all" ? "" : stage, shift: shift === "all" ? "" : shift, department }
  const q = useEmployeeReport(filters)
  const before = useEmployeeReport({ ...filters, from: period.compareFrom, to: period.compareTo })
  const data = q.data
  const rows: EmployeeRow[] = useMemo(() => (Array.isArray(data?.rows) ? data!.rows : []), [data])
  const prevRows = before.data?.rows
  const state = partState(q)
  const vs = period.compareLabel

  const now = { WINDER: stageTotals(rows, "WINDER"), OVEN: stageTotals(rows, "OVEN"), PROCESS: stageTotals(rows, "PROCESS") }
  const prev = { WINDER: stageTotals(prevRows, "WINDER"), OVEN: stageTotals(prevRows, "OVEN"), PROCESS: stageTotals(prevRows, "PROCESS") }
  const departments = useMemo(() => Array.from(new Set(["WINDER", "OVEN", "PROCESS", "PACKING", ...(data?.departments || [])])), [data?.departments])
  const nameOf = (row: EmployeeRow) => row.operator_name || "Not recorded"

  const columns: Array<ReportColumn<EmployeeRow>> = [
    { key: "name", header: "Operator", card: "title", sortValue: (row) => nameOf(row), cell: (row) => (
      <span><span className="font-semibold">{nameOf(row)}</span><span className="block text-[11.5px] text-muted-foreground">{[row.operator_code, departmentWord(row.department)].filter(Boolean).join(" · ")}</span></span>
    ) },
    { key: "stage", header: "Stage", card: "meta", sortValue: (row) => stageWords(row.stage), cell: (row) => <span>{stageWords(row.stage)}<span className="block text-[11.5px] text-muted-foreground">{unitOf(row.unit, row.stage)}</span></span> },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.runs || 0), cell: (row) => num(row.runs) },
    { key: "made", header: "Made", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => Number(row.made || 0), cell: (row) => num(row.made) },
    { key: "good", header: "Good", align: "right", card: "value", sortValue: (row) => Number(row.good || 0), cell: (row) => <b>{qty(row.good, unitOf(row.unit, row.stage))}</b> },
    { key: "rejected", header: "Rejected", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.rejected || 0), cell: (row) => num(row.rejected) },
    { key: "reject", header: "Reject %", align: "right", card: "fact", sortValue: (row) => row.reject_pct, cell: (row) => (
      row.reject_pct === null || row.reject_pct === undefined ? <span className="text-muted-foreground">—</span>
        : <span className={Number(row.reject_pct) >= 5 ? "font-semibold text-signal-amber-ink" : ""}>{pct(row.reject_pct)}</span>
    ) },
    { key: "flagged", header: "Flagged readings", align: "right", card: "fact", sortValue: (row) => Number(row.flagged_qc || 0), cell: (row) => (
      <span><span className={Number(row.flagged_qc) ? "font-semibold text-signal-amber-ink" : ""}>{num(row.flagged_qc)}</span><span className="block text-[11px] text-muted-foreground">of {num(row.qc_readings)}</span></span>
    ) },
    { key: "shifts", header: "Shifts", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => Number(row.shifts_worked || 0), cell: (row) => (
      <span>{num(row.shifts_worked)}<span className="block text-[11px] text-muted-foreground">{num(row.days_worked)} day{row.days_worked === 1 ? "" : "s"}</span></span>
    ) },
    { key: "last", header: "Last run", hideBelow: "xl", sortValue: (row) => row.last_activity, cell: (row) => whenIst(row.last_activity) },
  ]

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Employee performance",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [{ name: "By operator", rows, columns: [
          { head: "Operator", width: 24, value: (row: EmployeeRow) => nameOf(row) },
          { head: "Code", width: 12, value: (row: EmployeeRow) => row.operator_code || "" },
          { head: "Department", width: 13, value: (row: EmployeeRow) => departmentWord(row.department) },
          { head: "Stage", width: 11, value: (row: EmployeeRow) => stageWords(row.stage) },
          { head: "Unit", width: 9, value: (row: EmployeeRow) => unitOf(row.unit, row.stage) },
          { head: "Runs", width: 8, value: (row: EmployeeRow) => row.runs, fmt: "#,##0" },
          { head: "Made", width: 10, value: (row: EmployeeRow) => row.made, fmt: "#,##0" },
          { head: "Good", width: 10, value: (row: EmployeeRow) => row.good, fmt: "#,##0" },
          { head: "Rejected", width: 10, value: (row: EmployeeRow) => row.rejected, fmt: "#,##0" },
          { head: "Reject %", width: 9, value: (row: EmployeeRow) => row.reject_pct ?? "" },
          { head: "Flagged readings", width: 12, value: (row: EmployeeRow) => row.flagged_qc, fmt: "#,##0" },
          { head: "QC readings", width: 11, value: (row: EmployeeRow) => row.qc_readings, fmt: "#,##0" },
          { head: "Shifts worked", width: 11, value: (row: EmployeeRow) => row.shifts_worked, fmt: "#,##0" },
          { head: "Days worked", width: 11, value: (row: EmployeeRow) => row.days_worked, fmt: "#,##0" },
          { head: "Last run", width: 18, value: (row: EmployeeRow) => (row.last_activity ? whenIst(row.last_activity) : "") },
        ] }],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const stageTile = (stage: "WINDER" | "OVEN" | "PROCESS", label: string, unit: "bamboos" | "pcs", testId: string) => (
    <KpiTile label={label} scope="period" periodTag={period.tag} value={now[stage].good} unit={unit} state={state} testId={testId}
      notMeasured={!state.loading && !state.error && now[stage].good === null ? { label: "No runs", reason: `No ${stageWords(stage)} run with an operator in this period` } : null}
      detail={<>good of <b>{num(now[stage].made)}</b> made · <b>{pct(now[stage].rejectPct)}</b> rejected</>}
      compare={{ label: vs, previous: prev[stage].good }}
      info={{ how: `Good ${unit} at ${stageWords(stage)} by every operator in the period. ${stage === "PROCESS" ? "" : "Wound and baked bamboos are counted at their own stage and never added together."}`, period: period.label }} />
  )

  return (
    <ReportPage
      title="Employee performance"
      purpose="Who made how much, with how many rejects and flagged readings. One row per person per stage, in the stage's unit: bamboos at Winding and Oven, pieces at Process."
      plant={plantName}
      period={period}
      calculatedAt={q.dataUpdatedAt ? new Date(q.dataUpdatedAt).toISOString() : null}
      onRefresh={() => void q.refetch()}
      refreshing={q.isFetching}
      onExcel={excel}
      excelBusy={excelBusy}
      hasNowFigures={false}
      testId="reports-employees-page"
    >
      <div className="rf-print-hide flex flex-wrap items-center gap-x-4 gap-y-2">
        <Segmented<StageKey> ariaLabel="Stage" value={stage} onChange={setStage} options={STAGES.map((item) => ({ key: item.key, label: item.label }))} size="sm" />
        <Segmented<ShiftKey> ariaLabel="Shift" value={shift} onChange={setShift} options={SHIFTS.map((item) => ({ key: item.key, label: item.label }))} size="sm" />
        <label className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
          Department
          <select value={department} onChange={(event) => setDepartment(event.target.value)} aria-label="Department" data-testid="employee-department"
            className="h-8 rounded-lg border border-input bg-card px-2 text-[12.5px] text-foreground max-sm:h-11">
            <option value="">All departments</option>
            {departments.map((value) => <option key={value} value={value}>{departmentWord(value)}</option>)}
          </select>
        </label>
      </div>

      {data && !data.employees_loaded ? (
        <p className="rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] text-signal-amber-ink">Masters › Employees could not be read just now, so departments are missing. The figures are complete.</p>
      ) : null}

      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={6}>
          <KpiTile label="Operators" scope="period" periodTag={period.tag} value={data?.totals?.operators} unit="people" state={state} testId="kpi-operators"
            detail={<><b>{num(data?.totals?.runs)}</b> runs logged</>} compare={{ label: vs, previous: before.data?.totals?.operators, good: "none" }}
            info={{ how: "People chosen as the operator on at least one floor log in the period.", period: period.label }} />
          {stageTile("WINDER", "Winding", "bamboos", "kpi-winding")}
          {stageTile("OVEN", "Oven", "bamboos", "kpi-oven")}
          {stageTile("PROCESS", "Process", "pcs", "kpi-process")}
          <KpiTile label="Rejected at Process" scope="period" periodTag={period.tag} format="percent" value={now.PROCESS.rejectPct} state={state} testId="kpi-rejected"
            notMeasured={!state.loading && !state.error && now.PROCESS.rejectPct === null ? { reason: "Nothing went through Process in this period" } : null}
            detail={<>Winding <b>{pct(now.WINDER.rejectPct)}</b> · Oven <b>{pct(now.OVEN.rejectPct)}</b></>}
            compare={{ label: vs, previous: prev.PROCESS.rejectPct, good: "down" }}
            info={{ how: "Rejected ÷ made at each stage, in the stage's own unit.", period: period.label }} />
          <KpiTile label="Flagged readings" scope="period" periodTag={period.tag} value={data?.totals?.flagged_qc} unit="readings" state={state} testId="kpi-flagged"
            tone={Number(data?.totals?.flagged_qc) > 0 ? "warn" : null}
            detail="outside the band · flagged, never held" compare={{ label: vs, previous: before.data?.totals?.flagged_qc, good: "down" }}
            info={{ how: "QC readings outside their band, logged by these operators in the period. They are flagged for a look, never held.", period: period.label }} />
        </KpiRow>
      </Refreshing>

      <Refreshing busy={q.isPlaceholderData}>
        <ReportPanel title="By operator" hint="One row per person per stage. Sort by any header; tap a row for the person's days, shifts and flagged readings.">
          <ReportTable caption="Operators by stage, most good output first" rows={rows} rowKey={(row) => `${row.operator_key}:${row.stage}`} columns={columns} state={state}
            initialSort={{ key: "runs", dir: "desc" }}
            rowTone={(row) => (Number(row.reject_pct) >= 5 ? "warn" : null)}
            empty={{ title: "No floor log with an operator in this period.", hint: department ? `Nobody in the ${departmentWord(department)} department logged a run.` : "The operator is chosen on every floor log.", action: { href: "/masters/employees", label: "Employees in Masters" } }}
            testId="employee-table"
            drawer={{
              title: (row) => nameOf(row),
              subtitle: (row) => `${[row.operator_code, departmentWord(row.department)].filter(Boolean).join(" · ")} · ${period.label}`,
              body: (row) => <OperatorDrawer row={row} rows={rows} filters={filters} />,
              footer: (row) => (
                <Link href={`/production/job-cards?operator=${encodeURIComponent(nameOf(row))}`} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Their job cards ›</Link>
              ),
            }} />
        </ReportPanel>
      </Refreshing>
    </ReportPage>
  )
}

/** The person's drawer: every stage they worked, output per day per stage, the shifts and the flagged readings. */
function OperatorDrawer({ row, rows, filters }: { row: EmployeeRow; rows: EmployeeRow[]; filters: EmployeeFilters }) {
  const q = useEmployeeReport({ ...filters, operator: row.operator_key })
  const runs: EmployeeRun[] = Array.isArray(q.data?.runs) ? q.data!.runs! : []
  const mine = rows.filter((item) => item.operator_key === row.operator_key)
  const production = runs.filter((run) => run.kind !== "QC")
  const stages = Array.from(new Set(production.map((run) => run.stage)))
  const perDay = (stage: string) => {
    const days = new Map<string, number>()
    for (const run of production) if (run.stage === stage && run.date) days.set(run.date, (days.get(run.date) || 0) + Number(run.good || 0))
    return Array.from(days.entries()).sort(([a], [b]) => a.localeCompare(b)).map(([date, good]) => ({ date, good }))
  }
  const shifts = new Map<string, number>()
  for (const run of production) {
    const key = `${run.date || ""}|${run.shift || ""}`
    shifts.set(key, (shifts.get(key) || 0) + 1)
  }
  const flagged = runs.filter((run) => Number(run.flagged_qc || 0) > 0)
  return (
    <div className="space-y-4" data-testid="employee-drawer">
      <DrawerFacts items={mine.map((item) => ({ label: stageWords(item.stage), value: <>{qty(item.good, unitOf(item.unit, item.stage))} good · {pct(item.reject_pct)} rejected</> }))} />
      <PartBody state={partState(q)} skeletonHeight={150}>
        {stages.length ? stages.map((stage) => (
          <div key={stage}>
            <p className="mb-1 text-[12.5px] font-semibold">{stageWords(stage)} per day · {unitOf(null, stage)}</p>
            <ReportBarChart data={perDay(stage)} x="date" xFormat={(value) => dateShort(value)} unit={unitOf(null, stage)} height={140}
              series={[{ key: "good", label: `Good ${unitOf(null, stage)}`, color: STAGE_COLORS[stage] || CHART.c1 }]}
              ariaLabel={`${stageWords(stage)} good ${unitOf(null, stage)} per day`} />
          </div>
        )) : <EmptyState title="No production run in this period." />}
        <div>
          <p className="mb-1 text-[12.5px] font-semibold">Shifts worked</p>
          {shifts.size ? (
            <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12.5px]">
              {Array.from(shifts.entries()).sort(([a], [b]) => b.localeCompare(a)).map(([key, count]) => {
                const [date, shift] = key.split("|")
                return <li key={key} className="flex justify-between gap-2"><span>{dateWords(date)} · {shiftWords(shift)}</span><span className="tabular-nums text-muted-foreground">{num(count)} run{count === 1 ? "" : "s"}</span></li>
              })}
            </ul>
          ) : <p className="text-[12.5px] text-muted-foreground">No shift recorded.</p>}
        </div>
        <div>
          <p className="mb-1 text-[12.5px] font-semibold">Flagged readings</p>
          {flagged.length ? (
            <ul className="space-y-1 text-[12.5px]">
              {flagged.map((run, index) => (
                <li key={`${run.job_card_id}:${run.run}:${index}`} className="flex justify-between gap-2">
                  <span>
                    <Link href={`/production/job-cards/${run.job_card_id}`} className="font-semibold text-primary hover:underline">{run.job_card_no || "Job card"}</Link>
                    <span className="text-muted-foreground"> · {stageWords(run.stage)} · {dateShort(run.date)} · {shiftWords(run.shift)}</span>
                  </span>
                  <span className="font-semibold tabular-nums text-signal-amber-ink">{num(run.flagged_qc)} of {num(run.qc_readings)}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-[12.5px] text-muted-foreground">No reading outside its band.</p>}
        </div>
      </PartBody>
    </div>
  )
}

export default function EmployeePerformancePage() {
  return (
    <RoleGate allow={["Owner", "Admin", "PlantManager", "Planner"]}>
      <ReportBoundary>
        <Employees />
      </ReportBoundary>
    </RoleGate>
  )
}
