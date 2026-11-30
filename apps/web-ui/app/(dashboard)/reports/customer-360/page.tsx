"use client"

// 30 Nov 2026 Reports R2: Customer 360 redone with the report frame (sample: Hari-Om-ERP-reports-sample-
// customer360-30-Nov-2026.html). Who buys from us, how much, whether we deliver on time, and who needs a call.
// Every customer (no cap), last 3 months by default (decision 2), risk in words (decision 7), a tap opens the
// customer's page in a side panel (its own screen on a phone), kept in the address as ?customer=….
import { useMemo, useState } from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { Search } from "lucide-react"

import {
  CHART,
  DrawerFacts,
  EmptyState,
  KpiRow,
  KpiTile,
  MissingData,
  NotMeasured,
  PartBody,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportDrawer,
  ReportPage,
  ReportPanel,
  ReportTable,
  Segmented,
  Sparkline,
  StackedBar,
  TabStrip,
  CompareLine,
  dateWords,
  days,
  exportReportExcel,
  inr,
  inrWords,
  monthWords,
  num,
  partState,
  pct,
  qty,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
  type ReportPeriod,
} from "@/components/reports/frame"
import { DuePill, OTIF_TARGET, RISK_RULE, RiskBadge } from "@/components/reports/r2-sales"
import { RoleGate } from "@/components/workspace/role-gate"
import { useCustomer360Report, useCustomerView } from "@/hooks/use-report-sales"
import { cn } from "@/lib/utils"

type Chip = "all" | "late_now" | "at_risk" | "quiet" | "new"
type Row = Record<string, any>

const PRESETS = ["this-month", "last-month", "quarter", "3-months", "custom"] as const

function shareColor(index: number) {
  return [CHART.c1, CHART.c2, CHART.c3, CHART.c4, CHART.c8][index] || CHART.neutral
}

function Customer360() {
  const period = useReportPeriod({ defaultPreset: "3-months" })
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const customerId = search?.get("customer") || null
  const [chip, setChip] = useState<Chip>("all")
  const [find, setFind] = useState("")
  const [excelBusy, setExcelBusy] = useState(false)

  const query = useCustomer360Report({ from: period.from, to: period.to })
  const data: any = query.data
  const s: any = data?.summary || {}
  const before: any = data?.compare?.summary || {}
  const meta = data?.meta
  const rows: Row[] = useMemo(() => (Array.isArray(data?.rows) ? data.rows : []), [data?.rows])
  const vs = { label: period.compareLabel }
  const info = (how: string, now = false) => ({ how, period: now ? "Right now" : period.label, calculatedAt: meta?.calculated_at })
  const state = partState(query, "rows")

  const setCustomer = (id: string | null) => {
    const next = new URLSearchParams(search?.toString() || "")
    if (id) next.set("customer", id)
    else next.delete("customer")
    const text = next.toString()
    router.replace(text ? `${pathname}?${text}` : pathname, { scroll: false })
  }

  const shown = useMemo(() => {
    const words = find.trim().toLowerCase()
    return rows.filter((row) => {
      if (chip === "late_now" && !row.late_now) return false
      if (chip === "at_risk" && row.risk !== "critical") return false
      if (chip === "quiet" && !row.quiet) return false
      if (chip === "new" && !row.new) return false
      if (!words) return true
      return [row.customer_name, row.city, row.customer_code, row.state].some((value) => String(value || "").toLowerCase().includes(words))
    })
  }, [rows, chip, find])

  const top = rows.filter((row) => Number(row.dispatched_value) > 0).slice(0, 5)
  const restShare = Math.max(0, 100 - top.reduce((sum, row) => sum + Number(row.share_percent || 0), 0))
  const chips = s.chips || {}

  const columns: Array<ReportColumn<Row>> = [
    {
      key: "customer", header: "Customer", card: "title", sortValue: (row) => row.customer_name, width: "34%",
      cell: (row) => (
        <span className="block min-w-[13rem]">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <span className="font-semibold text-foreground">{row.customer_name}</span>
            {row.risk !== "ok" ? <RiskBadge risk={row.risk} reason={row.risk_reason} /> : null}
            {row.new ? <span className="rounded-full border border-signal-blue-line bg-signal-blue-soft px-1.5 text-[11px] font-semibold text-signal-blue-ink">New</span> : null}
          </span>
          <span className="block text-[11.5px] text-muted-foreground">
            {[row.city, row.customer_code, allPlants ? plantNameOf(row.plant_id) : null].filter(Boolean).join(" · ") || "No city in Masters"}
          </span>
          {Number(row.share_percent) > 0 ? (
            <span className="mt-1 flex items-center gap-2" title={`${pct(row.share_percent)} of dispatch ₹`}>
              <span className="block h-1.5 w-28 overflow-hidden rounded-full bg-muted">
                <span className="rf-bar-x block h-full rounded-full" style={{ width: `${Math.min(100, Number(row.share_percent))}%`, background: CHART.c1 }} />
              </span>
              <span className="text-[11px] tabular-nums text-muted-foreground">{pct(row.share_percent)}</span>
            </span>
          ) : null}
        </span>
      ),
    },
    {
      key: "dispatched", header: "Dispatched", align: "right", card: "value", sortValue: (row) => Number(row.dispatched_value || 0),
      cell: (row) => <span><b className="font-semibold">{inr(row.dispatched_value)}</b><span className="block text-[11.5px] text-muted-foreground">{qty(row.dispatched_qty, "pcs")}</span></span>,
    },
    {
      key: "open", header: "Open now", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.open_value || 0),
      cell: (row) => (
        <span><b className="font-semibold">{inr(row.open_value)}</b>
          <span className="block text-[11.5px] text-muted-foreground">{num(row.orders_open)} {Number(row.orders_open) === 1 ? "order" : "orders"}</span>
          {row.late_now ? <span className="block text-[11.5px] font-semibold text-signal-rose-ink">{num(row.orders_delayed)} late now</span> : null}
        </span>
      ),
    },
    {
      key: "otif", header: "On time", align: "right", card: "fact", sortValue: (row) => row.otif_percent,
      cell: (row) => row.otif_percent === null || row.otif_percent === undefined
        ? <span className="text-[12px] text-muted-foreground">Nothing closed</span>
        : <span><b className={cn("font-semibold", Number(row.otif_percent) < 75 ? "text-signal-rose-ink" : Number(row.otif_percent) < 90 ? "text-signal-amber-ink" : "")}>{pct(row.otif_percent)}</b>
            <span className="block text-[11.5px] text-muted-foreground">{num(row.otif_orders)} of {num(row.otif_measured)}</span></span>,
    },
    {
      key: "trend", header: "6 months", align: "right", hideBelow: "lg",
      cell: (row) => <span className="ml-auto block w-24"><Sparkline values={row.spark || []} label={`${row.customer_name}: dispatched ₹, last 6 months`} color={CHART.c1} height={20} /></span>,
    },
    { key: "last", header: "Last sent", card: "meta", hideBelow: "xl", sortValue: (row) => row.last_dispatch_day, cell: (row) => (row.last_dispatch_day ? dateWords(row.last_dispatch_day) : "Never") },
  ]

  const exportExcel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Customer 360", plant: plantName, from: period.from, to: period.to, periodLabel: period.label,
        sheets: [{ name: "Customers", rows: shown, columns: [
          { head: "Customer", width: 34, value: (r: Row) => r.customer_name }, { head: "Code", width: 12, value: (r: Row) => r.customer_code },
          { head: "City", width: 14, value: (r: Row) => r.city }, ...(allPlants ? [{ head: "Plant", width: 12, value: (r: Row) => plantNameOf(r.plant_id) }] : []),
          { head: "Dispatched (₹)", width: 15, value: (r: Row) => r.dispatched_value, fmt: "#,##0.00" }, { head: "Dispatched (pcs)", width: 15, value: (r: Row) => r.dispatched_qty, fmt: "#,##0" },
          { head: "Share of dispatch %", width: 12, value: (r: Row) => r.share_percent, fmt: "0.0" }, { head: "Booked (₹)", width: 14, value: (r: Row) => r.booked_value, fmt: "#,##0.00" },
          { head: "Open now (₹)", width: 14, value: (r: Row) => r.open_value, fmt: "#,##0.00" }, { head: "Open orders", value: (r: Row) => r.orders_open, fmt: "#,##0" },
          { head: "Late now", value: (r: Row) => r.orders_delayed, fmt: "#,##0" }, { head: "On time %", value: (r: Row) => r.otif_percent, fmt: "0.0" },
          { head: "On time (orders)", value: (r: Row) => r.otif_orders, fmt: "#,##0" }, { head: "Closed with a due date", value: (r: Row) => r.otif_measured, fmt: "#,##0" },
          { head: "Order → dispatch (days)", value: (r: Row) => r.order_to_dispatch_days, fmt: "0.0" }, { head: "Risk", width: 10, value: (r: Row) => r.risk_label },
          { head: "Why", width: 34, value: (r: Row) => r.risk_reason }, { head: "Last dispatch", width: 14, value: (r: Row) => dateWords(r.last_dispatch_day) },
        ] }],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  return (
    <ReportPage
      title="Customer 360"
      purpose="Who buys from us, how much, whether we deliver on time, and who needs a call. Tap a customer for their orders, dispatches, sizes and complaints."
      breadcrumb={[{ label: "Reports", href: "/workspace/reports" }, { label: "Sales", href: "/reports/sales" }]}
      plant={plantName}
      period={period}
      periodPresets={[...PRESETS]}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => void query.refetch()}
      refreshing={query.isFetching}
      onExcel={exportExcel}
      excelBusy={excelBusy}
      testId="reports-customer-360-page"
    >
      <Refreshing busy={query.isPlaceholderData}>
        <KpiRow cols={6}>
          <KpiTile label="Dispatched" scope="period" periodTag={period.tag} format="inr" value={s.dispatched_value} state={state} testId="kpi-c360-dispatched"
            detail={<><b>{qty(s.dispatched_qty, "pcs")}</b> · {num(s.customers_served)} {Number(s.customers_served) === 1 ? "customer" : "customers"}</>} compare={{ ...vs, previous: before.dispatched_value }}
            info={info("Pieces on the dispatch logs of the period × the line's rate, all customers.")} />
          <KpiTile label="Open order book" scope="now" format="inr" value={s.open_value} state={state} testId="kpi-c360-open"
            detail={<>{num(s.open_orders)} {Number(s.open_orders) === 1 ? "order" : "orders"} · {num(s.open_customers)} {Number(s.open_customers) === 1 ? "customer" : "customers"}</>} info={info("Pieces still to send on approved and released orders × rate, as it stands now.", true)} />
          <KpiTile label="On time, in full" scope="period" periodTag={period.tag} format="percent" value={s.otif_percent} state={state} testId="kpi-c360-otif"
            detail={<><b>{num(s.otif_orders)}</b> of {num(s.otif_measured)} closed · target {OTIF_TARGET}%</>} compare={{ ...vs, previous: before.otif_percent }}
            tone={Number(s.otif_percent) < OTIF_TARGET ? "warn" : null}
            notMeasured={data && !Number(s.otif_measured) ? { reason: "No order with a due date closed in this period" } : null}
            info={info("Orders closed in the period that went on or before the earliest due date and in full, out of those closed with a due date.")} />
          <KpiTile label="Order → dispatch" scope="period" periodTag={period.tag} format="number" unit="days" digits={1} value={s.order_to_dispatch_days} state={state}
            testId="kpi-c360-lead" compare={{ ...vs, previous: before.order_to_dispatch_days, good: "down" }}
            detail={s.slowest_customer ? <>average · slowest: <b>{s.slowest_customer}</b></> : "average of closed orders"}
            notMeasured={data && s.order_to_dispatch_days === null ? { reason: "No order closed in this period" } : null}
            info={info("Average days from the order date to its last dispatch, for orders closed in the period.")} />
          <KpiTile label="Late orders" scope="now" format="number" unit="orders" value={s.late_orders} state={state} testId="kpi-c360-late" tone={Number(s.late_orders) > 0 ? "alert" : null}
            detail={<>{inrWords(s.late_value)} · {num(s.late_customers)} {Number(s.late_customers) === 1 ? "customer" : "customers"}</>}
            onOpen={Number(s.late_orders) > 0 ? () => setChip("late_now") : undefined}
            info={info("Open orders with a line past its due date and pieces still to send, as it stands now.", true)} />
          <KpiTile label="Top 3 share" scope="period" periodTag={period.tag} format="percent" value={s.top3_share} state={state} testId="kpi-c360-top3"
            detail={s.top_customer_name ? <>of dispatch ₹ · <b>{s.top_customer_name}</b> alone {pct(s.top_customer_share)}</> : "of dispatch ₹"}
            compare={{ ...vs, previous: before.top3_share, good: "none" }}
            notMeasured={data && s.top3_share === null ? { reason: "Nothing dispatched in this period" } : null}
            info={info("The three largest customers' dispatch ₹ as a share of all dispatch ₹ in the period. High means a few customers carry the plant.")} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />

      <ReportPanel title="Customers" hint={<>Largest dispatch first. The bar under each name is its share of dispatch ₹. Risk: {RISK_RULE}</>} state={state}>
          {top.length ? (
            <div className="mb-3">
              <p className="mb-1.5 text-[12px] font-semibold text-muted-foreground">Share of dispatch ₹ in {period.tag}</p>
              <StackedBar format={(value) => pct(value)} parts={[
                ...top.map((row, index) => ({ label: row.customer_name, value: Number(row.share_percent || 0), color: shareColor(index) })),
                ...(restShare > 0.05 ? [{ label: `${num(Math.max(0, rows.filter((row) => Number(row.dispatched_value) > 0).length - top.length))} others`, value: restShare, color: CHART.neutral }] : []),
              ]} />
            </div>
          ) : null}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Segmented<Chip> wrap ariaLabel="Which customers" value={chip} onChange={setChip} options={[
              { key: "all", label: "All", count: chips.all ?? rows.length },
              { key: "late_now", label: "Late now", count: chips.late_now },
              { key: "at_risk", label: "At risk", count: chips.at_risk },
              { key: "quiet", label: "No order in 60 days", count: chips.quiet },
              { key: "new", label: "New", count: chips.new, title: "First order in this period" },
            ]} />
            <label className="relative ml-auto min-w-[14rem] flex-1 sm:max-w-xs">
              <span className="sr-only">Find a customer, city or code</span>
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <input value={find} onChange={(event) => setFind(event.target.value)} placeholder="Find a customer, city or code…" type="search"
                className="rf-focus h-9 w-full rounded-lg border border-border bg-card pl-8 pr-2 text-[13px] max-sm:h-11" />
            </label>
          </div>
          <ReportTable caption="Customers, largest dispatch first" rows={shown} columns={columns} rowKey={(row) => `${row.plant_id}:${row.customer_id}`}
            onRowClick={(row) => setCustomer(String(row.customer_id))} rowTone={(row) => (row.risk === "critical" ? "alert" : row.risk === "watch" ? "warn" : null)}
            empty={{ title: rows.length ? "No customer matches." : "No customer has ordered in this plant yet.", hint: rows.length ? "Pick All or clear the search." : undefined }}
            testId="customer-table" />
      </ReportPanel>

      <CustomerDrawer customerId={customerId} period={period} onClose={() => setCustomer(null)} listRow={rows.find((row) => String(row.customer_id) === customerId)} />
    </ReportPage>
  )
}

// ── one customer ──────────────────────────────────────────────────────────────────────────────────

type Tab = "open" | "dispatches" | "sizes" | "quality"

function Fact({ label, children, detail, tone }: { label: string; children: React.ReactNode; detail?: React.ReactNode; tone?: "warn" | "alert" | null }) {
  return (
    <div className={cn("min-w-0 rounded-lg border bg-card px-3 py-2", tone === "alert" ? "border-signal-rose-line" : tone === "warn" ? "border-signal-amber-line" : "border-border")}>
      <p className="truncate text-[11.5px] font-semibold text-muted-foreground">{label}</p>
      <div className={cn("text-[17px] font-bold tabular-nums leading-6", tone === "alert" && "text-signal-rose-ink")}>{children}</div>
      {detail ? <div className="text-[11.5px] leading-4 text-muted-foreground">{detail}</div> : null}
    </div>
  )
}

function CustomerDrawer({ customerId, period, onClose, listRow }: { customerId: string | null; period: ReportPeriod; onClose: () => void; listRow?: Row }) {
  const [tab, setTab] = useState<Tab>("open")
  const query = useCustomerView(customerId, { from: period.from, to: period.to })
  const view: any = query.data
  const c: any = view?.customer || {}
  const s: any = view?.summary || {}
  const plant: any = view?.plant
  const before: any = view?.compare?.summary || {}
  const state = partState(query, "summary")
  const openLines: Row[] = view?.open_lines || []
  const dispatches: Row[] = view?.dispatches || []
  const sizes: Row[] = view?.sizes || []
  const complaints: Row[] = view?.complaints || []
  const closures: Row[] = view?.closures || []
  const months: Row[] = (view?.months || []).map((row: Row) => ({ ...row, label: monthWords(`${row.month}-01`, false) }))
  const name = c.name || listRow?.customer_name || "Customer"
  const vs = { label: period.compareLabel }
  const parts = view?.meta?.parts || {}

  const openColumns: Array<ReportColumn<Row>> = [
    { key: "order", header: "Order", card: "title", sortValue: (row) => row.order_no,
      cell: (row) => <span><b className="font-semibold">{row.order_no}</b>{row.po_number ? <span className="block text-[11.5px] text-muted-foreground">PO {row.po_number}</span> : null}</span> },
    { key: "size", header: "Size · colour", card: "meta", cell: (row) => <span>{row.size_label}{row.colour ? <span className="block text-[11.5px] text-muted-foreground">{row.colour}</span> : null}</span> },
    { key: "qty", header: "Qty", align: "right", card: "fact", sortValue: (row) => row.qty, cell: (row) => <span>{num(row.qty)}<span className="block text-[11.5px] text-muted-foreground">sent {num(row.sent_qty)}</span></span> },
    { key: "due", header: "Due", card: "value", sortValue: (row) => row.due_date,
      cell: (row) => <span className="block text-right sm:text-left"><DuePill due={row.due_date} today={period.today} daysLate={row.days_late || (row.days_to_due !== null && row.days_to_due !== undefined ? -row.days_to_due : null)} />
        <span className="block text-[11.5px] text-muted-foreground">{row.stage || row.status_words}</span></span> },
  ]
  const dispatchColumns: Array<ReportColumn<Row>> = [
    { key: "date", header: "Date", card: "title", sortValue: (row) => row.date, cell: (row) => dateWords(row.date) },
    { key: "order", header: "Order · challan", card: "meta", cell: (row) => <span>{row.order_no}<span className="block text-[11.5px] text-muted-foreground">{row.ref || "—"}</span></span> },
    { key: "size", header: "Size", card: "fact", hideBelow: "md", cell: (row) => row.size_label },
    { key: "qty", header: "Pieces", align: "right", card: "value", sortValue: (row) => row.qty, cell: (row) => num(row.qty) },
    { key: "value", header: "Value", align: "right", card: "fact", sortValue: (row) => row.value, cell: (row) => (row.value ? inr(row.value) : "No rate") },
    { key: "ontime", header: "Due", card: "fact", cell: (row) => (row.on_time === null || row.on_time === undefined ? "No due date" : row.on_time ? "On time" : "After due") },
  ]

  return (
    <ReportDrawer open={Boolean(customerId)} onClose={onClose} width={680} testId="customer-drawer"
      title={<span className="flex flex-wrap items-center gap-2">{name}{s.risk ? <RiskBadge risk={s.risk} reason={s.risk_reason} /> : null}</span>}
      subtitle={[c.code, [c.city, c.state].filter(Boolean).join(", "), c.first_order_day ? `first order ${dateWords(c.first_order_day)}` : null, c.payment_terms ? `pays in ${c.payment_terms}` : null].filter(Boolean).join(" · ") || undefined}
      footer={<div className="flex flex-wrap gap-2">
        <Link href={`/sales-orders?customer_id=${encodeURIComponent(customerId || "")}`} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Orders</Link>
        <Link href={`/transport/reports?report=customer-cost&period=custom&from=${period.from}&to=${period.to}`} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Freight ₹/kg</Link>
      </div>}>
      <PartBody state={state} skeletonLines={8}>
        <div className="space-y-4">
          {s.risk && s.risk !== "ok" ? <p className="rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] text-signal-amber-ink"><b>{s.risk_label}:</b> {s.risk_reason}.</p> : null}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Fact label={`Dispatched · ${period.tag}`} detail={<>{qty(s.dispatched_qty, "pcs")}{plant?.share_percent ? ` · ${pct(plant.share_percent)} of plant` : ""}
              <CompareLine current={s.dispatched_value} compare={{ ...vs, previous: before.dispatched_value }} format="inr" /></>}>{inrWords(s.dispatched_value)}</Fact>
            <Fact label="Open now" detail={`${num(s.open_orders)} orders · ${qty(s.open_qty, "pcs")}`}>{inrWords(s.open_value)}</Fact>
            <Fact label={`On time · ${period.tag}`} tone={s.otif_percent !== null && s.otif_percent !== undefined && s.otif_percent < 75 ? "alert" : s.otif_percent < OTIF_TARGET ? "warn" : null}
              detail={s.otif_measured ? `${num(s.otif_orders)} of ${num(s.otif_measured)} · plant ${pct(plant?.otif_percent)}` : "nothing closed with a due date"}>
              {s.otif_measured ? pct(s.otif_percent) : <span className="text-[14px] text-muted-foreground">Not measured</span>}
            </Fact>
            <Fact label="Order → dispatch" detail={plant?.order_to_dispatch_days !== null && plant?.order_to_dispatch_days !== undefined ? `plant average ${days(plant.order_to_dispatch_days)}` : "plant average not measured"}>
              {s.order_to_dispatch_days !== null && s.order_to_dispatch_days !== undefined ? days(s.order_to_dispatch_days) : <span className="text-[14px] text-muted-foreground">Not measured</span>}
            </Fact>
            <Fact label="Average rate" detail={plant?.average_rate ? `plant ₹${num(plant.average_rate, 2)}/pc` : "on pieces sent"}>
              {s.average_rate ? <>₹{num(s.average_rate, 2)}<small className="text-[12px] font-semibold text-muted-foreground">/pc</small></> : <span className="text-[14px] text-muted-foreground">Nothing sent</span>}
            </Fact>
            <Fact label="Freight" detail={view?.freight ? `${num(view.freight.trips)} trips · ${qty(view.freight.kg, "kg")}` : parts.freight && parts.freight.ok === false ? parts.freight.error : "no trips with this customer's challans"}>
              {view?.freight?.cost_per_kg ? <>₹{num(view.freight.cost_per_kg, 2)}<small className="text-[12px] font-semibold text-muted-foreground">/kg</small></> : <span className="text-[14px] text-muted-foreground">{parts.freight && parts.freight.ok === false ? "Couldn't load" : "Not measured"}</span>}
            </Fact>
          </div>

          <section aria-label="Month by month">
            <h3 className="mb-1 text-[13.5px] font-semibold">Month by month</h3>
            <ReportBarChart data={months} x="label" xFormat={(value) => String(value)} unit="₹" height={170}
              series={[{ key: "dispatched_value", label: "Dispatched", color: CHART.c1 }, { key: "booked_value", label: "Booked", color: CHART.c2 }]}
              emptyText="Nothing booked or sent in these six months." ariaLabel={`${name}: booked and dispatched ₹ by month, last 6 months`} />
            <p className="mb-1 mt-3 text-[12px] font-semibold text-muted-foreground">On time, in full, by month (orders closed that month)</p>
            <ReportBarChart data={months.map((row) => ({ ...row, otif: row.otif_percent ?? 0 }))} x="label" xFormat={(value) => String(value)} unit="%" height={120}
              series={[{ key: "otif", label: "On time %", color: CHART.c7 }]} target={{ value: OTIF_TARGET, label: `Target ${OTIF_TARGET}%` }}
              emptyText="No order closed with a due date in these six months." ariaLabel={`${name}: on time percent by month against the ${OTIF_TARGET}% target`} />
            <p className="mt-1 text-[11.5px] text-muted-foreground">A month with no closed order shows no bar.</p>
          </section>

          <div>
            <TabStrip<Tab> ariaLabel="Customer details" value={tab} onChange={setTab} className="mb-3" tabs={[
              { key: "open", label: "Open orders", count: openLines.length }, { key: "dispatches", label: "Dispatches", count: dispatches.length },
              { key: "sizes", label: "Sizes", count: sizes.length }, { key: "quality", label: "Quality and service", count: complaints.length + closures.length },
            ]} />
            {tab === "open" ? (
              <>
                {parts.stages && parts.stages.ok === false ? <p className="mb-2 text-[12px] text-signal-amber-ink">Stages could not be loaded: {parts.stages.error}</p> : null}
                <ReportTable caption="Open order lines, late first" rows={openLines} rowKey={(row) => String(row.line_id)} columns={openColumns} pageSize={10}
                  rowHref={(row) => `/sales-orders/${row.order_id}`} rowTone={(row) => (Number(row.days_late) > 0 ? "alert" : null)}
                  empty={{ title: "No open order.", hint: "Everything ordered has been sent or closed." }} />
              </>
            ) : null}
            {tab === "dispatches" ? (
              <ReportTable caption="Dispatches in the period, newest first" rows={dispatches} rowKey={(row) => `${row.date}-${row.ref}-${row.order_id}-${row.qty}`} columns={dispatchColumns} pageSize={10}
                empty={{ title: "Nothing sent in this period." }} />
            ) : null}
            {tab === "sizes" ? (
              sizes.length ? (
                <ul className="space-y-2">
                  {sizes.map((row) => {
                    const top = Math.max(...sizes.map((entry) => Number(entry.dispatched_qty || 0) + Number(entry.booked_qty || 0)), 1)
                    return (
                      <li key={`${row.size_label}-${row.colour}`} className="rounded-lg border border-border px-3 py-2">
                        <div className="flex items-baseline justify-between gap-3 text-[13px]">
                          <span className="min-w-0"><b className="font-semibold">{row.size_label}</b>{row.colour ? <span className="text-muted-foreground"> · {row.colour}</span> : null}</span>
                          <span className="shrink-0 font-semibold tabular-nums">{qty(row.dispatched_qty, "pcs")} sent</span>
                        </div>
                        <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-muted"><span className="rf-bar-x block h-full rounded-full" style={{ width: `${(Number(row.dispatched_qty || 0) / top) * 100}%`, background: CHART.c1 }} /></span>
                        <span className="mt-0.5 block text-[11.5px] text-muted-foreground">{qty(row.booked_qty, "pcs")} booked{row.dispatched_value ? ` · ${inrWords(row.dispatched_value)} sent` : ""}</span>
                      </li>
                    )
                  })}
                </ul>
              ) : <EmptyState title="No size booked or sent in this period." />
            ) : null}
            {tab === "quality" ? (
              <ul className="space-y-2 text-[13px]">
                {parts.complaints && parts.complaints.ok === false ? <li><NotMeasured label="Complaints couldn't load" reason={parts.complaints.error || "The quality service did not answer."} /></li> : null}
                {complaints.map((row) => (
                  <li key={row.id || `${row.date}-${row.reason}`} className="rounded-lg border border-signal-rose-line bg-signal-rose-soft/40 px-3 py-2">
                    <b className="font-semibold">Complaint: {row.reason || "no reason given"}</b>
                    <span className="block text-[12px] text-muted-foreground">{dateWords(row.date)}{row.size_label ? ` · ${row.size_label}` : ""}{row.qty ? ` · ${qty(row.qty, "pcs")}` : ""}{row.dispatch_ref ? ` · ${row.dispatch_ref}` : ""}{row.status ? ` · ${String(row.status).toLowerCase()}` : ""}</span>
                  </li>
                ))}
                {closures.map((row) => (
                  <li key={`${row.order_id}-${row.kind}`} className="rounded-lg border border-signal-amber-line bg-signal-amber-soft/40 px-3 py-2">
                    <b className="font-semibold">{row.kind === "CANCELLED" ? "Cancelled" : "Short-closed"}: {row.order_no}</b>
                    <span className="block text-[12px] text-muted-foreground">{dateWords(row.date)}{row.reason ? ` · ${row.reason}` : ""}</span>
                  </li>
                ))}
                {!complaints.length && !closures.length && !(parts.complaints && parts.complaints.ok === false) ? (
                  <li className="rounded-lg border border-signal-emerald-line bg-signal-emerald-soft/40 px-3 py-2">No complaint, cancelled or short-closed order in this period.</li>
                ) : null}
                <li className="text-[11.5px] text-muted-foreground">Complaints are matched on the customer&apos;s name. Boxes shipped with a QC flag are not listed here yet.</li>
              </ul>
            ) : null}
          </div>

          <DrawerFacts items={[
            { label: "Last order", value: c.last_order_day ? dateWords(c.last_order_day) : "—" },
            { label: "Last dispatch", value: c.last_dispatch_day ? dateWords(c.last_dispatch_day) : "Never" },
            c.contact ? { label: "Contact", value: `${c.contact}${c.phone ? ` · ${c.phone}` : ""}` } : null,
            c.route_km ? { label: "Route", value: `${num(c.route_km)} km` } : null,
            { label: "Booked in the period", value: `${inrWords(s.booked_value)} · ${qty(s.booked_qty, "pcs")}` },
          ]} />
        </div>
      </PartBody>
    </ReportDrawer>
  )
}

export default function Customer360Page() {
  return (
    <RoleGate allow={["Sales", "SOApprover", "Owner", "Admin", "PlantManager"]}>
      <ReportBoundary>
        <Customer360 />
      </ReportBoundary>
    </RoleGate>
  )
}
