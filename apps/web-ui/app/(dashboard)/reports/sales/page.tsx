"use client"

// 30 Nov 2026 Reports R2: one Sales report (Sales pulse and Sales analytics merged; /analytics/sales redirects
// here). Answers first: are we booking and sending enough, are we on time, and what is late. Built with the
// report frame (components/reports/frame): period in the address, compare with the period before, honest
// states, motion from the kit.
import { useMemo, useState } from "react"
import { useRouter } from "next/navigation"

import {
  BarList,
  CHART,
  KpiRow,
  KpiTile,
  MissingData,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Segmented,
  StackedBar,
  StatBlock,
  dateWords,
  days,
  exportReportExcel,
  inr,
  inrWords,
  num,
  partState,
  pct,
  periodQuery,
  qty,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { DuePill, OTIF_TARGET, RiskBadge, orderStatusWords } from "@/components/reports/r2-sales"
import { RoleGate } from "@/components/workspace/role-gate"
import { useClosuresR2, useCustomer360Report, useLeadtimeR2, useSalesReportR2 } from "@/hooks/use-report-sales"

type LateRow = { order_id: string; order_no?: string; customer_name?: string; po_number?: string; due_date?: string; days_late?: number; status?: string; plant_id?: string; open_value?: number | null; open_qty?: number | null }

const stageLabel = (label: unknown) => String(label || "Stage").replace(/^\d+\.\s*/, "")
const FLOW_STAGE = /order → released|released → last dispatch/i

function Sales() {
  const period = useReportPeriod()
  const router = useRouter()
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const [unit, setUnit] = useState<"inr" | "pcs">("inr")
  const [excelBusy, setExcelBusy] = useState(false)
  const query = useSalesReportR2({ from: period.from, to: period.to, granularity: period.granularity })
  const lead = useLeadtimeR2({ from: period.from, to: period.to })
  const customers = useCustomer360Report({ from: period.from, to: period.to, compare: "none" })
  const closures = useClosuresR2({ from: period.from, to: period.to })

  const data: any = query.data
  const s: any = data?.summary || {}
  const before: any = data?.compare?.summary || {}
  const meta = data?.meta
  const vs = { label: period.compareLabel }
  const series: any[] = useMemo(() => (Array.isArray(data?.series) ? data.series.map((row: any) => ({ ...row, date: row.bucket })) : []), [data?.series])
  const lateRows: LateRow[] = Array.isArray(data?.delayed_rows) ? data.delayed_rows : []
  const otifMeasured = Number(s.otif_measured || 0)
  const info = (how: string, now = false) => ({ how, period: now ? "Right now" : period.label, calculatedAt: meta?.calculated_at })

  const flow: any[] = (Array.isArray(lead.data?.stages) ? lead.data.stages : []).filter((row: any) => !FLOW_STAGE.test(String(row.label || "")))
  const customerRows: any[] = Array.isArray(customers.data?.rows) ? customers.data.rows : []
  const topCustomers = customerRows.filter((row) => Number(row.dispatched_value || 0) > 0 || Number(row.open_value || 0) > 0).slice(0, 8)
  const closureData: any = closures.data
  const reasons: any[] = Array.isArray(closureData?.by_reason) ? closureData.by_reason : []

  const lateColumns: Array<ReportColumn<LateRow>> = [
    {
      key: "customer", header: "Customer", card: "title", sortValue: (row) => row.customer_name,
      cell: (row) => (
        <span className="block min-w-[12rem]">
          <span className="font-semibold">{row.customer_name || "Customer not in Masters"}</span>
          <span className="block text-[11.5px] text-muted-foreground">{row.order_no}{row.po_number ? ` · PO ${row.po_number}` : ""}{allPlants && row.plant_id ? ` · ${plantNameOf(row.plant_id)}` : ""}</span>
        </span>
      ),
    },
    { key: "late", header: "Late", card: "value", align: "right", sortValue: (row) => row.days_late, cell: (row) => <DuePill due={row.due_date} today={period.today} daysLate={row.days_late} /> },
    { key: "due", header: "Due", card: "meta", hideBelow: "md", sortValue: (row) => row.due_date, cell: (row) => dateWords(row.due_date) },
    { key: "status", header: "Where it is", card: "fact", sortValue: (row) => row.status, cell: (row) => orderStatusWords(row.status) },
    { key: "pcs", header: "Still to send", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => row.open_qty, cell: (row) => qty(row.open_qty, "pcs") },
    { key: "value", header: "Value", align: "right", card: "fact", sortValue: (row) => row.open_value, cell: (row) => (row.open_value ? inr(row.open_value) : "No rate") },
  ]

  const exportExcel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Sales", plant: plantName, from: period.from, to: period.to, periodLabel: period.label,
        sheets: [
          { name: "Late orders", rows: lateRows, columns: [
            { head: "Customer", width: 32, value: (r: LateRow) => r.customer_name }, { head: "Order", width: 16, value: (r: LateRow) => r.order_no },
            { head: "PO", width: 16, value: (r: LateRow) => r.po_number }, { head: "Due", width: 14, value: (r: LateRow) => dateWords(r.due_date) },
            { head: "Days late", value: (r: LateRow) => r.days_late, fmt: "#,##0" }, { head: "Where it is", width: 18, value: (r: LateRow) => orderStatusWords(r.status) },
            { head: "Still to send (pcs)", width: 18, value: (r: LateRow) => r.open_qty, fmt: "#,##0" }, { head: "Value (₹)", width: 14, value: (r: LateRow) => r.open_value, fmt: "#,##0.00" },
          ] },
          { name: `By ${period.granularity}`, rows: series, columns: [
            { head: period.granularity === "week" ? "Week of" : period.granularity === "month" ? "Month" : "Day", width: 14, value: (r: any) => dateWords(r.date) },
            { head: "Booked (₹)", width: 14, value: (r: any) => r.booked_value, fmt: "#,##0.00" }, { head: "Booked (pcs)", width: 14, value: (r: any) => r.booked_qty, fmt: "#,##0" },
            { head: "Dispatched (₹)", width: 15, value: (r: any) => r.dispatch_value, fmt: "#,##0.00" }, { head: "Dispatched (pcs)", width: 15, value: (r: any) => r.dispatch_qty, fmt: "#,##0" },
            { head: "Orders closed", width: 14, value: (r: any) => r.orders_closed, fmt: "#,##0" },
          ] },
          { name: "Top customers", rows: customerRows, columns: [
            { head: "Customer", width: 32, value: (r: any) => r.customer_name }, { head: "City", width: 14, value: (r: any) => r.city },
            { head: "Dispatched (₹)", width: 15, value: (r: any) => r.dispatched_value, fmt: "#,##0.00" }, { head: "Dispatched (pcs)", width: 15, value: (r: any) => r.dispatched_qty, fmt: "#,##0" },
            { head: "Open now (₹)", width: 14, value: (r: any) => r.open_value, fmt: "#,##0.00" }, { head: "On time %", value: (r: any) => r.otif_percent, fmt: "0.0" },
            { head: "Late now", value: (r: any) => r.orders_delayed, fmt: "#,##0" },
          ] },
        ],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const tile = (key: string) => partState(query, key)
  const p50 = s.order_to_dispatch_p50_days
  const p90 = s.order_to_dispatch_p90_days
  const toRelease = Number(s.order_to_release_days)
  const releaseToDispatch = Number(s.release_to_dispatch_days)
  const flowKnown = Number.isFinite(toRelease) && Number.isFinite(releaseToDispatch) && s.order_to_release_days !== null && s.release_to_dispatch_days !== null

  return (
    <ReportPage
      title="Sales"
      purpose="What we booked, what we sent, whether it went on time, and what is late."
      plant={plantName}
      period={period}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => { void query.refetch(); void lead.refetch(); void customers.refetch() }}
      refreshing={query.isFetching}
      onExcel={exportExcel}
      excelBusy={excelBusy}
      testId="reports-sales-page"
    >
      <Refreshing busy={query.isPlaceholderData}>
        <KpiRow cols={6}>
          <KpiTile label="Booked" scope="period" periodTag={period.tag} format="inr" value={s.booked_value} state={tile("booked_value")} testId="kpi-booked"
            detail={<><b>{qty(s.booked_qty, "pcs")}</b> · {num(s.booked_orders)} {Number(s.booked_orders) === 1 ? "order" : "orders"}</>}
            compare={{ ...vs, previous: before.booked_value }}
            info={info("Orders dated in the period (PO date, else order date), not cancelled. ₹ = pieces × rate; a line with no rate adds its pieces only.")}
            notMeasured={s.booked_value === null && !tile("booked_value").loading && data ? { label: "Not sent yet", reason: "The sales service needs the 30 Nov update for booked ₹" } : null} />
          <KpiTile label="Dispatched" scope="period" periodTag={period.tag} format="inr" value={s.dispatch_value} state={tile("dispatch_value")} testId="kpi-dispatched"
            detail={<b>{qty(s.dispatch_qty, "pcs")}</b>} compare={{ ...vs, previous: before.dispatch_value }} href={`/reports/dispatch?${periodQuery(period)}`}
            info={info("Pieces on dispatch logs (challans) in the period × the line's rate.", false)} />
          <KpiTile label="Order book" scope="now" format="inr" value={s.open_value} state={tile("open_value")} testId="kpi-order-book"
            detail={<>{num(s.open_orders)} open orders · {num(s.approval_queue)} waiting approval</>} href="/sales-orders"
            info={info("Pieces still to send on approved and released orders × rate, as it stands now.", true)} />
          <KpiTile label="On time, in full" scope="period" periodTag={period.tag} format="percent" value={s.otif_percent} state={tile("otif_percent")} testId="kpi-otif"
            detail={<><b>{num(s.otif_orders)}</b> of {num(otifMeasured)} closed · target {OTIF_TARGET}%</>}
            compare={{ ...vs, previous: before.otif_percent }} tone={Number(s.otif_percent) < OTIF_TARGET ? "warn" : null}
            notMeasured={data && otifMeasured === 0 ? { reason: "No order with a due date closed in this period" } : null}
            info={info("Orders closed in the period whose last dispatch was on or before the earliest due date, and sent in full, out of those closed with a due date.")} />
          <KpiTile label="Late now" scope="now" format="inr" value={s.late_value} state={tile("delayed_orders")} testId="kpi-late"
            detail={<><b>{num(s.delayed_orders)}</b> {Number(s.delayed_orders) === 1 ? "order" : "orders"} past due</>}
            tone={Number(s.delayed_orders) > 0 ? "alert" : null} onOpen={lateRows.length ? () => document.getElementById("late-orders")?.scrollIntoView({ behavior: "smooth" }) : undefined}
            info={info("Open orders with a line still to send whose due date has passed, and the ₹ still to send on them.", true)} />
          <KpiTile label="Order → dispatch" scope="period" periodTag={period.tag} format="number" unit="days" digits={1} value={s.order_to_dispatch_days} state={tile("order_to_dispatch_days")}
            testId="kpi-lead" compare={{ ...vs, previous: before.order_to_dispatch_days, good: "down" }}
            detail={p50 !== null && p50 !== undefined ? <>half in <b>{days(p50, 0)}</b>, slowest tenth over <b>{days(p90, 0)}</b></> : "average of orders closed"}
            notMeasured={data && !Number(s.closed_orders) ? { reason: "No order closed in this period" } : null}
            info={info("Average days from the order date to its last dispatch, for orders closed in the period. Half took the first figure or fewer; a tenth took longer than the second.")} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />

      <ReportGrid wide>
        <ReportPanel title="Booked and dispatched" hint={`${unit === "inr" ? "₹" : "Pieces"} per ${period.granularity}. Tap a bar for its figures.`} state={partState(query, "series")}
          extra={<Segmented size="sm" ariaLabel="Unit" value={unit} onChange={setUnit} options={[{ key: "inr", label: "₹" }, { key: "pcs", label: "pcs" }]} />}>
          <ReportBarChart data={series} x="date" granularity={period.granularity} unit={unit === "inr" ? "₹" : "pcs"} height={260}
            series={unit === "inr"
              ? [{ key: "booked_value", label: "Booked", color: CHART.c2 }, { key: "dispatch_value", label: "Dispatched", color: CHART.c1 }]
              : [{ key: "booked_qty", label: "Booked", color: CHART.c2 }, { key: "dispatch_qty", label: "Dispatched", color: CHART.c1 }]}
            emptyText="Nothing booked or dispatched in this period."
            ariaLabel={`Booked and dispatched ${unit === "inr" ? "₹" : "pieces"} per ${period.granularity}, ${period.label}`} />
        </ReportPanel>
        <ReportPanel title="On time against the target" hint={`Orders closed in ${period.tag}: on time and in full, against ${OTIF_TARGET}%.`} state={tile("otif_percent")}>
          {otifMeasured ? (
            <div className="space-y-3">
              <StatBlock value={pct(s.otif_percent)} label={Number(s.otif_percent) >= OTIF_TARGET ? `At or above the ${OTIF_TARGET}% target` : `${num(OTIF_TARGET - Number(s.otif_percent), 1)} points under the ${OTIF_TARGET}% target`}
                detail={`${num(s.otif_orders)} of ${num(otifMeasured)} closed orders`} />
              <div className="relative">
                <StackedBar format={(v) => `${num(v)} orders`} parts={[
                  { label: "On time, in full", value: s.otif_orders, color: CHART.good },
                  { label: "On time, short", value: Math.max(0, Number(s.on_time_orders || 0) - Number(s.otif_orders || 0)), color: CHART.warn },
                  { label: "Late", value: Math.max(0, otifMeasured - Number(s.on_time_orders || 0)), color: CHART.bad },
                ]} />
                <span aria-hidden="true" className="pointer-events-none absolute top-0 h-3 border-l-2 border-dashed border-foreground/70" style={{ left: `${OTIF_TARGET}%` }} title={`Target ${OTIF_TARGET}%`} />
              </div>
              <p className="text-[12px] text-muted-foreground">The dashed mark is the {OTIF_TARGET}% target. {num(s.closed_orders)} orders closed in all{Number(s.closed_without_due) ? `; ${num(s.closed_without_due)} had no due date and are left out` : ""}.</p>
            </div>
          ) : <StatBlock value="Not measured" label="No order with a due date closed in this period" detail="On time is worked out on closed orders only." />}
        </ReportPanel>
      </ReportGrid>

      <ReportPanel id="late-orders" title="Late orders" hint="Open orders past their due date, oldest first. Right now, whatever the period. Tap a row for the order."
        action={{ href: "/sales-orders", label: "All orders" }}>
        <ReportTable caption="Late orders, oldest first" rows={lateRows} rowKey={(row) => row.order_id} columns={lateColumns} state={partState(query, "delayed_orders")}
          initialSort={{ key: "late", dir: "desc" }} rowHref={(row) => `/sales-orders/${row.order_id}`} rowTone={(row) => (Number(row.days_late) >= 7 ? "alert" : "warn")}
          empty={{ title: "No open order is past its due date.", hint: "Late orders show here the day after their due date." }} testId="late-orders" />
      </ReportPanel>

      <ReportGrid>
        <ReportPanel title="Order → dispatch, step by step" hint={`Orders closed in ${period.tag}. The two steps add up to the whole.`} state={partState(query, "order_to_dispatch_days")}>
          {flowKnown && Number(s.closed_orders) > 0 ? (
            <div className="space-y-3">
              {Number(toRelease) + Number(releaseToDispatch) > 0 ? (
                <StackedBar format={(v) => days(v)} parts={[
                  { label: "Order → released", value: toRelease, color: CHART.c2 },
                  { label: "Released → last dispatch", value: releaseToDispatch, color: CHART.c1 },
                ]} />
              ) : null}
              <p className="text-[12.5px] text-muted-foreground">
                On average <b className="text-foreground">{days(s.order_to_dispatch_days)}</b> from order to last dispatch over {num(s.closed_orders)} closed orders
                {p50 !== null && p50 !== undefined ? <>; half the orders in <b className="text-foreground">{days(p50, 0)}</b> or less, the slowest tenth over <b className="text-foreground">{days(p90, 0)}</b></> : null}.
                {" "}Orders released before they were dated count 0 days for the first step.
              </p>
              {flow.length ? (
                <div>
                  <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Inside “released → last dispatch”: average days a job card spends at each stage</p>
                  <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12.5px] md:grid-cols-3">
                    {flow.map((row: any) => (
                      <li key={row.label} className="flex justify-between gap-2">
                        <span className="text-muted-foreground">{stageLabel(row.label)} <span className="text-[11px]">({num(row.samples)} cards)</span></span>
                        <b className="font-semibold tabular-nums">{days(row.days)}</b>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          ) : <StatBlock value="Not measured" label="No order closed in this period" detail="Lead time is worked out on closed orders." />}
        </ReportPanel>
        <ReportPanel title="Top customers" hint={`Dispatched ₹ in ${period.tag}. Tap one for their page in Customer 360.`} state={partState(customers, "rows")}
          action={{ href: `/reports/customer-360?${periodQuery(period)}`, label: "Customer 360" }}>
          <BarList unit="₹" emptyText="No customer was sent anything in this period."
            rows={topCustomers.map((row) => ({
              key: String(row.customer_id), label: <span className="inline-flex items-center gap-2">{row.customer_name}<RiskBadge risk={row.risk} reason={row.risk_reason} /></span>,
              value: row.dispatched_value, color: CHART.c1,
              detail: `${qty(row.dispatched_qty, "pcs")} · open ${inrWords(row.open_value)}${row.otif_percent !== null && row.otif_percent !== undefined ? ` · on time ${pct(row.otif_percent)}` : ""}${row.orders_delayed ? ` · ${num(row.orders_delayed)} late now` : ""}`,
            }))}
            onRowClick={(key) => router.push(`/reports/customer-360?${periodQuery(period)}&customer=${encodeURIComponent(key)}`)} />
        </ReportPanel>
      </ReportGrid>

      <ReportPanel title="Cancelled and short-closed" hint={`Orders closed early in ${period.tag}, by reason. Pieces lost: the whole order for a cancel, the dropped balance for a short close.`}
        state={partState(closures)} action={{ href: "/sales-orders", label: "Orders" }}>
        {Number(closureData?.totals?.orders || 0) ? (
          <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
            <StatBlock value={`${num(closureData.totals.orders)} orders`} label={`${num(closureData.totals.cancelled)} cancelled · ${num(closureData.totals.short_closed)} short-closed`}
              detail={`${qty(closureData.totals.qty, "pcs")} not sent${Number(closureData.totals.value) ? ` · ${inrWords(closureData.totals.value)}` : ""}`} />
            <BarList unit="pcs" rows={reasons.map((row: any, index: number) => ({
              key: String(row.reason_code || index), label: row.reason_label || "No reason given", value: row.qty, color: CHART.c6,
              detail: `${num(row.orders)} ${Number(row.orders) === 1 ? "order" : "orders"} · ${num(row.cancelled)} cancelled, ${num(row.short_closed)} short-closed`,
            }))} />
          </div>
        ) : <p className="py-4 text-center text-[13px] text-muted-foreground">No order was cancelled or short-closed in this period.</p>}
      </ReportPanel>
    </ReportPage>
  )
}

export default function SalesReportPage() {
  return (
    <RoleGate allow={["Sales", "SOApprover", "Owner", "Admin", "PlantManager"]}>
      <ReportBoundary>
        <Sales />
      </ReportBoundary>
    </RoleGate>
  )
}
