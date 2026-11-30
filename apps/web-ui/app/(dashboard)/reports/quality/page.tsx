"use client"

// 30 Nov 2026 Reports R4: Quality on the report frame. "Are we right first time, and what fails most?"
// First pass per check point (incoming, winding, oven, process, final) as bars with the 95% target (decision 6),
// compared with the period before; what fails most in words; holds waiting for a decision; complaints. Suppliers
// moved to Suppliers & paper (the link stays). Codes become words (stage, check, reason, material).
import { useMemo, useState } from "react"
import Link from "next/link"
import { LockKeyhole } from "lucide-react"

import { QualityDeskNav } from "@/components/qc/QualityDeskNav"
import { RoleGate } from "@/components/workspace/role-gate"
import { Pill } from "@/components/reports/material/bits"
import {
  BarList,
  CHART,
  CompareLine,
  EmptyState,
  KpiRow,
  KpiTile,
  MissingData,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Refreshing,
  STAGE_COLORS,
  inrWords,
  num,
  partState,
  pct,
  periodQuery,
  qty,
  stageWords,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { useAuth } from "@/context/AuthContext"
import { useReasonCodes } from "@/hooks/use-master-data"
import { useFloorQuality, useIncomingQuality } from "@/hooks/use-report-material"
import { useQuery } from "@tanstack/react-query"
import { seasonApi } from "@/lib/season-api"

const TARGET = 95
const STAGE_ORDER = ["WINDER", "OVEN", "PROCESS", "QC"]
const asArray = (value: any): any[] => (Array.isArray(value) ? value : [])
const ratio = (part: number, whole: number) => (whole ? Math.round((part / whole) * 1000) / 10 : null)

/** "NVA-P350 · Kraft 350 350 GSM" → {name: "Kraft 350", code: "NVA-P350"}. */
function materialWords(text: string): { name: string; code: string } {
  const [code, ...rest] = String(text || "").split(" · ")
  const raw = rest.join(" · ") || code
  const match = raw.match(/^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$/i)
  return { name: match ? match[1].trim() : raw, code: rest.length ? code : "" }
}

type StageRow = { stage: string; units: number; job_cards: number; first_pass: number; first_pass_yield: number | null; checks: number; failed_checks: number; observation_checks?: number }

function floorTotals(data: any) {
  const stages: StageRow[] = asArray(data?.by_stage)
  const inProcess = stages.filter((row) => row.stage !== "QC")
  const units = inProcess.reduce((sum, row) => sum + Number(row.units ?? row.job_cards ?? 0), 0)
  const first = inProcess.reduce((sum, row) => sum + Number(row.first_pass || 0), 0)
  const final = stages.find((row) => row.stage === "QC")
  return { stages, units, first, rate: ratio(first, units), final }
}

function Quality() {
  const period = useReportPeriod()
  const { plantName } = useReportPlant()
  const { user } = useAuth()
  const roles = new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  // In-process QC works the floor only; incoming and complaint figures belong to the wider QC team.
  const seesGate = ["Owner", "Admin", "QC", "InwardQC", "PlantManager", "Planner"].some((role) => roles.has(role))
  const now = { from: period.from, to: period.to }
  const before = { from: period.compareFrom, to: period.compareTo }
  const floor = useFloorQuality(now)
  const floorBefore = useFloorQuality(before)
  const incoming = useIncomingQuality(now, { enabled: seesGate })
  const incomingBefore = useIncomingQuality(before, { enabled: seesGate })
  const reasons = useReasonCodes("CUSTOMER_COMPLAINT", { includeInactive: true })
  // Batch checks store the parameter code (e.g. "od"); the stage rules give its name (e.g. "O.D.").
  const rules = useQuery({ queryKey: ["season-rules", "ROY"], queryFn: async () => (await seasonApi.rules("ROY")).data })
  const checkName = useMemo(() => {
    const names = new Map<string, string>()
    for (const rule of asArray((rules.data?.published || rules.data?.draft)?.rules)) names.set(`${rule.stage}:${rule.parameter}`, rule.label)
    return (stage: string, parameter: string) => names.get(`${stage}:${parameter}`) || String(parameter || "").toUpperCase()
  }, [rules.data])
  const reasonLabel = useMemo(() => new Map(asArray(reasons.data).map((row: any) => [row.code, row.label || row.name || row.code])), [reasons.data])
  const [complaintTab, setComplaintTab] = useState<"reason" | "customer">("reason")
  const [chartTab, setChartTab] = useState<"points" | "weeks">("points")

  const prod: any = floor.data || {}
  const cur = floorTotals(floor.data)
  const prev = floorTotals(floorBefore.data)
  const inc: any = incoming.data?.incoming || {}
  const incPrev: any = incomingBefore.data?.incoming || {}
  const returns: any = incoming.data?.customer_returns || {}
  const returnsPrev: any = incomingBefore.data?.customer_returns || {}
  const floorState = partState(floor)
  const gateState = partState(incoming)
  const vs = { label: period.compareLabel }
  const tag = period.tag

  // First pass per check point: incoming, the three floor stages, final QC (only those checked in the period).
  const points = useMemo(() => {
    const rows: Array<{ key: string; label: string; rate: number | null; checked: number; first: number }> = []
    if (seesGate && Number(inc.lots_inspected) > 0) rows.push({ key: "INCOMING", label: "Incoming", rate: inc.first_pass_rate ?? null, checked: Number(inc.lots_inspected), first: Math.round((Number(inc.first_pass_rate) || 0) * Number(inc.lots_inspected) / 100) })
    for (const stage of STAGE_ORDER) {
      const row = cur.stages.find((entry) => entry.stage === stage)
      if (row && Number(row.units ?? row.job_cards) > 0) rows.push({ key: stage, label: stageWords(stage), rate: row.first_pass_yield, checked: Number(row.units ?? row.job_cards), first: Number(row.first_pass) })
    }
    return rows
  }, [cur.stages, inc.first_pass_rate, inc.lots_inspected, seesGate])
  const pointColor = (key: string) => (key === "INCOMING" ? CHART.c6 : STAGE_COLORS[key === "QC" ? "QC" : key] || CHART.c1)

  // Week by week, one small chart per check point (no 2-point lines).
  const weekly = useMemo(() => {
    const byStage = new Map<string, Array<{ week: string; rate: number | null; units: number }>>()
    for (const row of asArray(prod.weekly)) {
      const list = byStage.get(row.stage) || []
      list.push({ week: row.week, rate: row.first_pass_yield, units: row.units })
      byStage.set(row.stage, list)
    }
    const out = STAGE_ORDER.filter((stage) => byStage.has(stage)).map((stage) => ({ key: stage, label: stageWords(stage), rows: byStage.get(stage)!.sort((a, b) => a.week.localeCompare(b.week)) }))
    if (seesGate && asArray(inc.weekly).length) out.unshift({ key: "INCOMING", label: "Incoming", rows: asArray(inc.weekly).map((row: any) => ({ week: row.week, rate: row.first_pass_rate, units: row.lots })) })
    return out
  }, [prod.weekly, inc.weekly, seesGate])
  const longPeriod = weekly.some((entry) => entry.rows.length > 2)

  const failing = asArray(prod.failing_parameters).slice(0, 10)
  const openHolds = asArray(prod.open_holds)
  const holdTrend = asArray(prod.holds_weekly)
  const complaintReasons = asArray(returns.by_reason).map((row: any) => ({
    ...row,
    label: reasonLabel.get(row.reason_code) || (row.reason_label && row.reason_label !== row.reason_code ? row.reason_label : row.reason_code === "UNSPECIFIED" ? "No reason given" : String(row.reason_code || "").replace(/_/g, " ").toLowerCase()),
  }))
  const complaintCustomers = asArray(returns.by_customer)
  const stagePrev = new Map(prev.stages.map((row) => [row.stage, row.first_pass_yield]))

  const stageColumns: Array<ReportColumn<StageRow>> = [
    { key: "stage", header: "Check point", card: "title", sortValue: (row) => STAGE_ORDER.indexOf(row.stage), cell: (row) => <span className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full" style={{ background: STAGE_COLORS[row.stage] || CHART.neutral }} aria-hidden="true" />{stageWords(row.stage)}</span> },
    { key: "checked", header: "Checked", align: "right", card: "fact", sortValue: (row) => row.units ?? row.job_cards, cell: (row) => num(row.units ?? row.job_cards) },
    { key: "first", header: "First time", align: "right", card: "fact", sortValue: (row) => row.first_pass, cell: (row) => num(row.first_pass) },
    {
      key: "rate", header: "Rate", align: "right", card: "value", sortValue: (row) => row.first_pass_yield,
      cell: (row) => (
        <span>
          <b className={row.first_pass_yield !== null && row.first_pass_yield < TARGET ? "text-signal-rose-ink" : "text-signal-emerald-ink"}>{pct(row.first_pass_yield)}</b>
          <span className="sr-only">{row.first_pass_yield !== null && row.first_pass_yield < TARGET ? " below the 95% target" : " at or above the 95% target"}</span>
          <CompareLine current={row.first_pass_yield} compare={{ ...vs, previous: stagePrev.get(row.stage) ?? null }} format="percent" className="font-semibold" />
        </span>
      ),
    },
    { key: "checks", header: "All checks", align: "right", hideBelow: "md", sortValue: (row) => row.checks, cell: (row) => num(row.checks) },
    { key: "failed", header: "Failed", align: "right", hideBelow: "md", sortValue: (row) => row.failed_checks, cell: (row) => num(row.failed_checks) },
  ]

  const notes = [
    floorBefore.isError ? { key: "before", text: `The period before (${period.compareRangeLabel}) could not be loaded, so there is no compare line` } : null,
    cur.stages.some((row) => Number(row.observation_checks) > 0) ? { key: "obs", text: "Readings that are only recorded (no band set) never count as a failure" } : null,
  ]

  return (
    <ReportPage
      title="Quality"
      purpose="Are we right first time, and what fails most? On the floor, at the gate and at the customer."
      plant={plantName}
      period={period}
      calculatedAt={floor.dataUpdatedAt ? new Date(floor.dataUpdatedAt).toISOString() : undefined}
      onRefresh={() => { void floor.refetch(); void incoming.refetch() }}
      refreshing={floor.isFetching || incoming.isFetching}
      actions={<Link href={`/reports/variance?${periodQuery(period)}`} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11">Material check ›</Link>}
      testId="quality-report-page"
    >
      <QualityDeskNav />
      <Refreshing busy={floor.isPlaceholderData || incoming.isPlaceholderData}>
        <KpiRow cols={seesGate ? 5 : 3}>
          <KpiTile
            label="Right first time · floor"
            scope="period"
            periodTag={tag}
            value={cur.rate}
            format="percent"
            state={floorState}
            tone={cur.rate !== null && cur.rate < TARGET ? "alert" : null}
            notMeasured={!floorState.loading && !floorState.error && cur.units === 0 ? { reason: "No winding, oven or process batch was checked in this period", fix: { href: "/quality/stage", label: "In-process QC" } } : null}
            detail={<><b>{num(cur.first)} of {num(cur.units)}</b> batches · target {TARGET}%</>}
            compare={{ ...vs, previous: prev.units ? prev.rate : null }}
            info={{ how: "Batches whose first QC check at winding, oven or process passed, out of the batches checked. A re-check after a fix never raises it. Target 95% (Settings).", period: period.label }}
          />
          <KpiTile
            label="Final QC first pass"
            scope="period"
            periodTag={tag}
            value={cur.final?.first_pass_yield ?? null}
            format="percent"
            state={floorState}
            tone={cur.final && cur.final.first_pass_yield !== null && cur.final.first_pass_yield < TARGET ? "alert" : null}
            notMeasured={!floorState.loading && !floorState.error && !cur.final ? { reason: "No final QC check in this period" } : null}
            detail={cur.final ? <><b>{num(cur.final.first_pass)} of {num(cur.final.units ?? cur.final.job_cards)}</b> checked · target {TARGET}%</> : null}
            compare={{ ...vs, previous: prev.final?.first_pass_yield ?? null }}
          />
          {seesGate ? (
            <KpiTile
              label="Incoming lots first pass"
              scope="period"
              periodTag={tag}
              value={inc.first_pass_rate ?? null}
              format="percent"
              state={gateState}
              tone={inc.first_pass_rate != null && inc.first_pass_rate < TARGET ? "alert" : null}
              notMeasured={!gateState.loading && !gateState.error && !Number(inc.lots_inspected) ? { reason: "No incoming lot was inspected in this period", fix: { href: "/quality/incoming", label: "Incoming QC" } } : null}
              detail={<><b>{num(inc.lots_inspected)} lots</b> · {num(inc.reinspected_lots)} re-inspected</>}
              compare={{ ...vs, previous: Number(incPrev.lots_inspected) ? incPrev.first_pass_rate : null }}
              href={`/reports/loss?${periodQuery(period)}`}
            />
          ) : null}
          <KpiTile
            label="Holds waiting"
            scope="now"
            value={prod.holds?.still_open ?? null}
            unit={prod.holds?.still_open === 1 ? "batch" : "batches"}
            state={floorState}
            tone={prod.holds?.still_open ? "warn" : null}
            detail={<>{num(prod.holds?.opened)} opened in {tag} · {prod.holds?.avg_hours_to_release == null ? "none decided yet" : `${num(prod.holds.avg_hours_to_release, 1)} h to decide`}</>}
            href="/quality/results?tab=jobs"
          />
          {seesGate ? (
            <KpiTile
              label="Customer complaints"
              scope="period"
              periodTag={tag}
              value={returns.cases ?? null}
              unit={returns.cases === 1 ? "case" : "cases"}
              state={gateState}
              tone={returns.open_cases ? "alert" : null}
              detail={<>{num(returns.open_cases)} open · {qty(returns.qty, "pcs")} · {inrWords(returns.cost_impact)}</>}
              compare={{ ...vs, previous: returnsPrev.cases ?? null, good: "down" }}
              href="/quality/returns"
            />
          ) : null}
        </KpiRow>
      </Refreshing>
      <MissingData notes={notes} />

      <ReportGrid wide>
        <ReportPanel
          title="Right first time by check point"
          hint={chartTab === "points" ? `Share passing their first check, ${period.label}. The dashed line is the ${TARGET}% target.` : "Week by week, one chart per check point."}
          state={floorState}
          tabs={longPeriod ? [{ key: "points", label: "Check points" }, { key: "weeks", label: "Week by week" }] : undefined}
          tab={chartTab}
          onTabChange={setChartTab}
        >
          {chartTab === "weeks" && longPeriod ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {weekly.map((entry) => (
                <div key={entry.key} className="min-w-0">
                  <p className="mb-1 text-[12.5px] font-semibold">{entry.label}</p>
                  <ReportBarChart data={entry.rows} x="week" granularity="week" unit="%" height={130} target={{ value: TARGET, label: `${TARGET}%` }}
                    series={[{ key: "rate", label: "First pass", color: pointColor(entry.key) }]} ariaLabel={`${entry.label}: first pass per week`} />
                </div>
              ))}
            </div>
          ) : (
            <ReportBarChart
              data={points}
              x="label"
              unit="%"
              height={230}
              target={{ value: TARGET, label: `Target ${TARGET}%` }}
              series={[{ key: "rate", label: "First pass", color: CHART.c1 }]}
              emptyText="No QC check in this period yet. The chart fills in as QC records readings."
              ariaLabel={`First pass per check point, ${period.label}: ${points.map((row) => `${row.label} ${pct(row.rate)}`).join(", ")}`}
            />
          )}
          {points.length ? (
            <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted-foreground tabular-nums">
              {points.map((row) => <li key={row.key}><b className="text-foreground">{row.label}</b> {num(row.first)} of {num(row.checked)}</li>)}
            </ul>
          ) : null}
        </ReportPanel>

        <ReportPanel title="Waiting for a decision" hint="Batches held after a failed check. Plant head, Owner or Admin decides." state={floorState} action={{ href: "/quality/results?tab=jobs", label: "All holds" }}>
          {!openHolds.length ? (
            <EmptyState title="Nothing on hold." hint="Every held batch in this period has been decided." />
          ) : (
            <ul className="-mx-1 divide-y divide-border">
              {openHolds.slice(0, 8).map((row: any) => (
                <li key={row.id}>
                  <Link href={`/quality/results?tab=jobs&card=${row.job_card_id}`} className="rf-row rf-focus flex items-center gap-3 rounded-md px-1 py-2.5 max-sm:min-h-11">
                    <LockKeyhole className="h-4 w-4 shrink-0 text-signal-amber-ink" aria-hidden="true" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[13px] font-semibold">{row.job_card_no || "Job card"} · {stageWords(row.stage)}</span>
                      <span className="block truncate text-[12px] text-muted-foreground">{[row.customer, row.reason, row.hours_open != null && `${num(row.hours_open, 1)} h on hold`].filter(Boolean).join(" · ")}</span>
                    </span>
                    <Pill tone="warn">Decide</Pill>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </ReportPanel>
      </ReportGrid>

      <ReportGrid wide>
        <ReportPanel title="Checks by stage" hint={`Every check in ${period.label}; the rate against the ${TARGET}% target, compared with ${period.compareLabel}.`} state={floorState}>
          <ReportTable
            caption="QC checks by stage"
            columns={stageColumns}
            rows={[...cur.stages].sort((a, b) => STAGE_ORDER.indexOf(a.stage) - STAGE_ORDER.indexOf(b.stage))}
            rowKey={(row) => row.stage}
            rowTone={(row) => (row.first_pass_yield !== null && row.first_pass_yield < TARGET ? "alert" : null)}
            empty={{ title: "No stage checks in this period.", action: { href: "/quality/stage", label: "In-process QC" } }}
          />
        </ReportPanel>
        <ReportPanel title="What fails most" hint="The reading that failed the first check, counted once per job card." state={floorState}>
          <BarList
            unit="cards"
            rows={failing.map((row: any) => ({ key: `${row.stage}:${row.parameter}`, label: `${checkName(row.stage, row.parameter)} · ${stageWords(row.stage)}`, value: Number(row.job_cards || 0), color: CHART.bad }))}
            emptyText="No first-check failures in this period."
          />
        </ReportPanel>
      </ReportGrid>

      {seesGate ? (
        <ReportGrid cols={3}>
          <ReportPanel title="Incoming checks that fail" hint="Counted once per lot, at its first inspection." state={gateState}>
            <BarList unit="lots" rows={asArray(inc.failing_parameters).slice(0, 8).map((row: any) => ({ key: row.parameter, label: row.parameter, value: Number(row.lots || 0), color: CHART.warn }))} emptyText="No incoming check failed first time." />
          </ReportPanel>
          <ReportPanel title="Materials at the gate" hint="Which material fails most often at the incoming check." state={gateState}>
            <BarList
              unit="%"
              max={100}
              rows={asArray(inc.by_material).slice(0, 8).map((row: any) => {
                const words = materialWords(row.material)
                return { key: row.material, label: words.name, value: row.first_pass_rate, color: Number(row.first_pass_rate) < TARGET ? CHART.bad : CHART.good, detail: `${words.code ? `${words.code} · ` : ""}${num(row.lots)} lots · ${pct(row.reject_rate)} rejected` }
              })}
              emptyText="No incoming inspections in this period."
            />
          </ReportPanel>
          <ReportPanel title="Suppliers" hint="Per supplier QC, weight short, on time and rate are on Suppliers & paper." state={gateState} action={{ href: `/reports/loss?${periodQuery(period)}`, label: "Suppliers & paper" }}>
            <BarList
              unit="%"
              max={100}
              rows={asArray(inc.by_supplier).slice(0, 5).map((row: any) => ({ key: row.supplier, label: row.supplier, value: row.first_pass_rate, color: Number(row.first_pass_rate) < TARGET ? CHART.bad : CHART.good, detail: `${num(row.lots)} lots · ${num(row.rejected)} rejected` }))}
              emptyText="No incoming inspections in this period."
            />
          </ReportPanel>
        </ReportGrid>
      ) : null}

      {seesGate ? (
        <ReportPanel
          title="Customer complaints"
          hint="Reasons come from the Customer complaints master."
          state={gateState}
          action={{ href: "/quality/returns", label: "Open register" }}
          tabs={complaintReasons.length || complaintCustomers.length ? [{ key: "reason", label: "By reason", count: complaintReasons.length }, { key: "customer", label: "By customer", count: complaintCustomers.length }] : undefined}
          tab={complaintTab}
          onTabChange={setComplaintTab}
        >
          {!complaintReasons.length && !complaintCustomers.length ? (
            <EmptyState title="No customer complaints in this period." hint={`Compared with ${num(returnsPrev.cases)} in ${period.compareLabel}.`} />
          ) : complaintTab === "reason" ? (
            <BarList unit="cases" rows={complaintReasons.map((row: any) => ({ key: row.reason_code, label: row.label, value: row.cases, color: CHART.c4, detail: `${qty(row.qty, "pcs")} · ${num(row.open)} open` }))} />
          ) : (
            <BarList unit="cases" rows={complaintCustomers.map((row: any) => ({ key: row.customer, label: row.customer, value: row.cases, color: CHART.c4, detail: `${qty(row.qty, "pcs")} · ${num(row.open)} open · ${inrWords(row.cost_impact)}` }))} />
          )}
        </ReportPanel>
      ) : null}

      {holdTrend.length ? (
        <ReportPanel title="Holds by week" hint="Holds opened each week and how many of them are decided." state={floorState}>
          <ReportBarChart
            data={holdTrend.map((row: any) => ({ week: row.week, decided: row.released, open: Math.max(0, row.opened - row.released) }))}
            x="week"
            granularity="week"
            unit="batches"
            height={180}
            series={[{ key: "decided", label: "Decided", color: CHART.good, stack: "h" }, { key: "open", label: "Still open", color: CHART.warn, stack: "h" }]}
            ariaLabel="Holds opened per week, decided and still open"
          />
        </ReportPanel>
      ) : null}

      <ReportPanel title="How these numbers are counted" reveal={false}>
        <p className="text-[12.5px] leading-5 text-muted-foreground">
          Every QC check is saved as an inspection: an incoming lot at the gate, a batch at a stage, a final QC check or a complaint decision.
          Only the <b className="text-foreground">first</b> check of each batch or lot counts toward right first time; a re-check after a fix shows in All checks but never raises the rate.
          Readings that are only recorded (no band set) never count as a failure. The {TARGET}% target is the plant&apos;s first-pass target.
        </p>
      </ReportPanel>
    </ReportPage>
  )
}

export default function QualityReportsPage() {
  return (
    <RoleGate allow={["QC", "InwardQC", "InProcessQC", "PlantManager", "Planner"]}>
      <ReportBoundary>
        <Quality />
      </ReportBoundary>
    </RoleGate>
  )
}
