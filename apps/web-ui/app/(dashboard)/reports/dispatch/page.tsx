"use client"

// 30 Nov 2026 Reports R2: the Dispatch report redone with the report frame (was the generic template: a thin
// spike chart, a ring that added challans to job cards, codes like NORMAL). Answers first: what did we send,
// was it on time, and what is waiting at the gate. /analytics/dispatch redirects here.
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
  dateWords,
  exportReportExcel,
  inrWords,
  num,
  partState,
  periodQuery,
  priorityWords,
  qty,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { DuePill, OTIF_TARGET } from "@/components/reports/r2-sales"
import { RoleGate } from "@/components/workspace/role-gate"
import { useCustomer360Report, useDispatchReportR2, useTripsR2 } from "@/hooks/use-report-sales"

type Waiting = { id: string; job_card_no?: string; plant_id?: string; customer_name?: string; sales_order_no?: string; customer_po?: string; size_label?: string; colour?: string;
  due_date?: string; priority?: string; packed_qty?: number; dispatched_qty?: number; remaining_qty?: number }
type VehicleRow = { key: string; vehicle: string; kind: string; trips: number; challans: number; kg: number }

const MODE_WORDS: Record<string, string> = { COMPANY: "Own vehicle", TRANSPORTER: "Transporter", CUSTOMER_PICKUP: "Customer pickup", TWO_FOUR_WHEELER: "Two / four wheeler" }
const percentOf = (part: unknown, whole: unknown) => (Number(whole) > 0 ? (Number(part || 0) * 100) / Number(whole) : null)

function Dispatch() {
  const period = useReportPeriod()
  const router = useRouter()
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const [unit, setUnit] = useState<"pcs" | "inr">("pcs")
  const [excelBusy, setExcelBusy] = useState(false)
  const query = useDispatchReportR2({ from: period.from, to: period.to, granularity: period.granularity })
  const customers = useCustomer360Report({ from: period.from, to: period.to, compare: "none" })
  const trips = useTripsR2({ from: period.from, to: period.to })

  const data: any = query.data
  const s: any = data?.summary || {}
  const before: any = data?.compare?.summary || {}
  const meta = data?.meta
  const vs = { label: period.compareLabel }
  const info = (how: string, now = false) => ({ how, period: now ? "Right now" : period.label, calculatedAt: meta?.calculated_at })
  const series: any[] = useMemo(() => (Array.isArray(data?.series) ? data.series.map((row: any) => ({ ...row, date: row.bucket })) : []), [data?.series])
  const waiting: Waiting[] = useMemo(() => (Array.isArray(data?.ready_jobs) ? [...data.ready_jobs].sort((a: Waiting, b: Waiting) => String(a.due_date || "9999").localeCompare(String(b.due_date || "9999"))) : []), [data?.ready_jobs])
  const onTime = percentOf(s.on_time_orders, s.otif_measured)
  const onTimeBefore = percentOf(before.on_time_orders, before.otif_measured)

  const byCustomer: any[] = (Array.isArray(customers.data?.rows) ? customers.data.rows : []).filter((row: any) => Number(row.dispatched_qty) > 0)
    .sort((a: any, b: any) => Number(b.dispatched_qty) - Number(a.dispatched_qty)).slice(0, 10)
  const tripItems: any[] = useMemo(() => (Array.isArray(trips.data?.items) ? trips.data.items : []), [trips.data])
  const tripTotal = Number(trips.data?.total ?? tripItems.length)
  const vehicles: VehicleRow[] = useMemo(() => {
    const map = new Map<string, VehicleRow>()
    for (const trip of tripItems) {
      if (String(trip.status || "").toUpperCase() === "VOID") continue
      const kind = MODE_WORDS[String(trip.mode || "")] || "Vehicle"
      const name = trip.vehicle_no || trip.transporter_name || kind
      const key = `${name}|${kind}`
      const row = map.get(key) || { key, vehicle: name, kind, trips: 0, challans: 0, kg: 0 }
      row.trips += 1
      row.challans += Number(trip.challan_count || 0)
      row.kg += Number(trip.total_kg || 0)
      map.set(key, row)
    }
    return Array.from(map.values()).filter((row) => row.challans > 0 || row.kg > 0).sort((a, b) => b.challans - a.challans || b.kg - a.kg)
  }, [tripItems])

  const waitingColumns: Array<ReportColumn<Waiting>> = [
    {
      key: "customer", header: "Customer", card: "title", sortValue: (row) => row.customer_name,
      cell: (row) => (
        <span className="block min-w-[12rem]">
          <span className="font-semibold">{row.customer_name || "Customer not named"}</span>
          <span className="block text-[11.5px] text-muted-foreground">Card {row.job_card_no}{row.sales_order_no ? ` · ${row.sales_order_no}` : ""}{row.customer_po ? ` · PO ${row.customer_po}` : ""}{allPlants && row.plant_id ? ` · ${plantNameOf(row.plant_id)}` : ""}</span>
        </span>
      ),
    },
    { key: "size", header: "Size · colour", card: "meta", hideBelow: "md", sortValue: (row) => row.size_label, cell: (row) => <span>{row.size_label || "—"}{row.colour ? <span className="block text-[11.5px] text-muted-foreground">{row.colour.toLowerCase().replace(/(^|[\s/])\S/g, (c) => c.toUpperCase())}</span> : null}</span> },
    { key: "waiting", header: "Waiting", align: "right", card: "value", sortValue: (row) => Number(row.remaining_qty || 0),
      cell: (row) => <span><b className="font-semibold">{qty(row.remaining_qty, "pcs")}</b><span className="block text-[11.5px] text-muted-foreground">{num(row.dispatched_qty)} of {num(row.packed_qty)} sent</span></span> },
    { key: "due", header: "Due", card: "fact", sortValue: (row) => row.due_date, cell: (row) => <DuePill due={row.due_date} today={period.today} /> },
    { key: "priority", header: "Priority", card: "fact", hideBelow: "lg", sortValue: (row) => row.priority, cell: (row) => priorityWords(row.priority) },
  ]

  const exportExcel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Dispatch", plant: plantName, from: period.from, to: period.to, periodLabel: period.label,
        sheets: [
          { name: `By ${period.granularity}`, rows: series, columns: [
            { head: period.granularity === "week" ? "Week of" : period.granularity === "month" ? "Month" : "Day", width: 14, value: (r: any) => dateWords(r.date) },
            { head: "Dispatched (pcs)", width: 16, value: (r: any) => r.dispatch_qty, fmt: "#,##0" }, { head: "Dispatched (₹)", width: 16, value: (r: any) => r.dispatch_value, fmt: "#,##0.00" },
            { head: "Orders closed", width: 14, value: (r: any) => r.orders_closed, fmt: "#,##0" },
          ] },
          { name: "Waiting at the gate", rows: waiting, columns: [
            { head: "Customer", width: 32, value: (r: Waiting) => r.customer_name }, { head: "Job card", width: 12, value: (r: Waiting) => r.job_card_no },
            { head: "Order", width: 14, value: (r: Waiting) => r.sales_order_no }, { head: "PO", width: 16, value: (r: Waiting) => r.customer_po },
            { head: "Size", width: 18, value: (r: Waiting) => r.size_label }, { head: "Colour", width: 18, value: (r: Waiting) => r.colour },
            { head: "Waiting (pcs)", width: 14, value: (r: Waiting) => r.remaining_qty, fmt: "#,##0" }, { head: "Due", width: 14, value: (r: Waiting) => dateWords(r.due_date) },
            { head: "Priority", width: 10, value: (r: Waiting) => priorityWords(r.priority) },
          ] },
          { name: "By vehicle", rows: vehicles, columns: [
            { head: "Vehicle", width: 18, value: (r: VehicleRow) => r.vehicle }, { head: "Kind", width: 16, value: (r: VehicleRow) => r.kind },
            { head: "Trips", value: (r: VehicleRow) => r.trips, fmt: "#,##0" }, { head: "Challans", value: (r: VehicleRow) => r.challans, fmt: "#,##0" },
            { head: "Kg", value: (r: VehicleRow) => r.kg, fmt: "#,##0.0" },
          ] },
        ],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const tile = (key: string) => partState(query, key)
  return (
    <ReportPage
      title="Dispatch"
      purpose="What we sent, whether it went on time, and what is waiting at the gate."
      plant={plantName}
      period={period}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => { void query.refetch(); void customers.refetch(); void trips.refetch() }}
      refreshing={query.isFetching}
      onExcel={exportExcel}
      excelBusy={excelBusy}
      testId="reports-dispatch-page"
    >
      <Refreshing busy={query.isPlaceholderData}>
        <KpiRow cols={6}>
          <KpiTile label="Dispatched" scope="period" periodTag={period.tag} format="number" unit="pcs" value={s.dispatch_qty} state={tile("dispatch_qty")} testId="kpi-dispatch-pcs"
            detail={<b>{inrWords(s.dispatch_value)}</b>} compare={{ ...vs, previous: before.dispatch_qty }}
            info={info("Pieces on the dispatch logs (challans) of the period; ₹ = pieces × the order line's rate.")} />
          <KpiTile label="Challans" scope="period" periodTag={period.tag} format="number" value={s.sealed_dispatches} state={tile("sealed_dispatches")} testId="kpi-dispatch-challans"
            detail={`${num(s.closed_orders)} orders closed`} compare={{ ...vs, previous: before.sealed_dispatches }} href="/logistics/dispatch"
            info={info("Sealed challans made in the period (a card can go out in several challans; each counts once).")} />
          <KpiTile label="On time" scope="period" periodTag={period.tag} format="percent" value={onTime} state={tile("otif_percent")} testId="kpi-dispatch-ontime"
            detail={<><b>{num(s.on_time_orders)}</b> of {num(s.otif_measured)} orders · target {OTIF_TARGET}%</>} compare={{ ...vs, previous: onTimeBefore }}
            tone={onTime !== null && onTime < OTIF_TARGET ? "warn" : null}
            notMeasured={data && !Number(s.otif_measured) ? { reason: "No order with a due date closed in this period" } : null}
            info={info("Orders closed in the period whose last dispatch was on or before the earliest due date, out of those closed with a due date.")} />
          <KpiTile label="Waiting at the gate" scope="now" format="number" unit="pcs" value={s.waiting_qty} state={tile("ready_job_count")} testId="kpi-dispatch-waiting"
            detail={<><b>{num(s.ready_job_count)}</b> {Number(s.ready_job_count) === 1 ? "card" : "cards"} packed, not yet sent</>}
            onOpen={waiting.length ? () => document.getElementById("waiting")?.scrollIntoView({ behavior: "smooth" }) : undefined}
            info={info("Packed pieces on the dispatch register that are not yet on a sealed challan, as it stands now.", true)} />
          <KpiTile label="Late at the gate" scope="now" format="number" unit="cards" value={s.late_at_gate} state={tile("late_at_gate")} testId="kpi-dispatch-late"
            tone={Number(s.late_at_gate) > 0 ? "alert" : null}
            detail={Number(s.late_at_gate) > 0 ? <>oldest <b>{num(s.oldest_late_days)} {Number(s.oldest_late_days) === 1 ? "day" : "days"}</b> past due</> : "nothing waiting is past due"}
            info={info("Cards waiting at the gate whose due date has passed. The day a box was packed is not recorded, so waiting is counted from the due date.", true)} />
          <KpiTile label="Vehicles" scope="period" periodTag={period.tag} format="number" value={trips.data ? vehicles.length : null} testId="kpi-dispatch-vehicles"
            state={partState(trips)} detail={`${num(vehicles.reduce((sum, row) => sum + row.trips, 0))} trips with challans`}
            href={`/transport/reports?report=km&${periodQuery(period)}`}
            info={info("Vehicles, transporters and customer pickups that carried at least one challan in the period (Transport trips).")} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={[...(meta?.data_notes || []), tripTotal > tripItems.length ? { key: "trip_cap", text: `By vehicle counts the newest ${num(tripItems.length)} of ${num(tripTotal)} trips`, href: "/transport/trips" } : null]} />

      <ReportGrid wide>
        <ReportPanel title={`Dispatched by ${period.granularity}`} hint={`${unit === "pcs" ? "Pieces" : "₹"} on challans each ${period.granularity}. Tap a bar for its figures.`} state={partState(query, "series")}
          extra={<Segmented size="sm" ariaLabel="Unit" value={unit} onChange={setUnit} options={[{ key: "pcs", label: "pcs" }, { key: "inr", label: "₹" }]} />}>
          <ReportBarChart data={series} x="date" granularity={period.granularity} unit={unit === "pcs" ? "pcs" : "₹"} height={250}
            series={[{ key: unit === "pcs" ? "dispatch_qty" : "dispatch_value", label: "Dispatched", color: CHART.c1 }]}
            emptyText="Nothing dispatched in this period." ariaLabel={`Dispatched ${unit === "pcs" ? "pieces" : "₹"} per ${period.granularity}, ${period.label}`} />
        </ReportPanel>
        <ReportPanel title="By customer" hint={`Pieces sent in ${period.tag}, largest first.`} state={partState(customers, "rows")}
          action={{ href: `/transport/reports?report=customer-cost&${periodQuery(period)}`, label: "Freight ₹/kg" }}>
          <BarList unit="pcs" emptyText="Nothing sent in this period." rows={byCustomer.map((row) => ({
            key: String(row.customer_id), label: row.customer_name, value: row.dispatched_qty, color: CHART.c1,
            detail: `${inrWords(row.dispatched_value)}${row.otif_percent !== null && row.otif_percent !== undefined ? ` · on time ${num(row.otif_percent)}%` : ""}`,
          }))} onRowClick={(key) => router.push(`/reports/customer-360?${periodQuery(period)}&customer=${encodeURIComponent(key)}`)} />
        </ReportPanel>
      </ReportGrid>

      <ReportPanel id="waiting" title="Waiting at the gate" hint="Packed and not yet sent, earliest due first. Right now, whatever the period." state={partState(query, "ready_job_count")}
        action={{ href: "/logistics/dispatch", label: "Dispatch register" }}>
        <ReportTable caption="Cards waiting at the gate, earliest due first" rows={waiting} rowKey={(row) => row.id} columns={waitingColumns}
          rowHref={() => "/logistics/dispatch"} rowTone={(row) => (row.due_date && row.due_date < period.today ? "alert" : null)}
          empty={{ title: "Nothing is waiting at the gate.", hint: "Packed boxes show here until they go out on a challan." }} testId="waiting-at-gate" />
      </ReportPanel>

      <ReportPanel title="By vehicle" hint={`Trips in ${period.tag} that carried challans: own vehicles, transporters and customer pickups.`} state={partState(trips)}
        action={{ href: `/transport/reports?report=km&${periodQuery(period)}`, label: "Transport reports" }}>
        <ReportTable caption="Vehicles by challans carried" rows={vehicles} rowKey={(row) => row.key} pageSize={10}
          empty={{ title: "No trip carried a challan in this period.", hint: "Trips link to challans when the challan is sealed with a vehicle number." }}
          columns={[
            { key: "vehicle", header: "Vehicle", card: "title", sortValue: (row) => row.vehicle, cell: (row) => <span><b className="font-semibold">{row.vehicle}</b><span className="block text-[11.5px] text-muted-foreground">{row.kind}</span></span> },
            { key: "trips", header: "Trips", align: "right", card: "fact", sortValue: (row) => row.trips, cell: (row) => num(row.trips) },
            { key: "challans", header: "Challans", align: "right", card: "value", sortValue: (row) => row.challans, cell: (row) => num(row.challans) },
            { key: "kg", header: "Weight", align: "right", card: "fact", sortValue: (row) => row.kg, cell: (row) => qty(row.kg, "kg", 1) },
          ]} />
      </ReportPanel>
    </ReportPage>
  )
}

export default function DispatchReportPage() {
  return (
    <RoleGate allow={["Dispatch", "Sales", "Owner", "Admin", "PlantManager"]}>
      <ReportBoundary>
        <Dispatch />
      </ReportBoundary>
    </RoleGate>
  )
}
