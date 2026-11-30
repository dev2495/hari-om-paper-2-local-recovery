"use client"

// 30 Nov 2026 Reports R1: the panels and drawers of the Owner daily pack (see owner-pack.tsx for the order).
// One unit per chart: ₹, pieces, bamboos, orders, cards and checks never share an axis or a total.
import { useMemo, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { AlertTriangle, ArrowRight, CheckCircle2, ChevronRight } from "lucide-react"

import {
  BarList,
  CHART,
  CountUp,
  DrawerFacts,
  EmptyState,
  NotMeasured,
  ReportBarChart,
  ReportDrawer,
  ReportGrid,
  ReportPanel,
  ReportTable,
  STAGE_COLORS,
  ScopeTag,
  Segmented,
  StackedBar,
  dateWords,
  inr,
  inrExact,
  inrWords,
  num,
  pct,
  periodQuery,
  qty,
  stageWords,
  type PartState,
  type ReportPeriod,
} from "@/components/reports/frame"
import { useCustomers } from "@/hooks/use-master-data"
import { cn } from "@/lib/utils"

import { before, figure, machineUse, needsOf, orderSteps, sections, TARGETS, type NeedItem } from "./owner-data"
import type { PackState } from "./owner-pack"
import { TargetGauge } from "./target-gauge"

export type DrawerKey = "stopped" | "machines" | "quality" | "stock"

type Props = {
  pack: any
  query: { refetch: () => unknown }
  st: PackState
  period: ReportPeriod
  agg: any
  aggState: PartState
  jobs: any
  jobsState: PartState
  allPlants: boolean
  plantName: string
  onOpen: (key: DrawerKey) => void
  busy?: boolean
}

const FLOW_STAGES = [
  { key: "SLITTING", label: "Slitting" },
  { key: "WINDER", label: "Winding" },
  { key: "OVEN", label: "Oven" },
  { key: "PROCESS", label: "Process" },
  { key: "DISPATCH", label: "At the gate" },
]

const OUTPUT_STAGES = [
  { key: "winder_qty", label: "Winding", unit: "bamboos", color: STAGE_COLORS.WINDER },
  { key: "oven_qty", label: "Oven", unit: "bamboos", color: STAGE_COLORS.OVEN },
  { key: "process_qty", label: "Process", unit: "pcs", color: STAGE_COLORS.PROCESS },
  { key: "packing_qty", label: "Packing", unit: "pcs", color: STAGE_COLORS.PACKING },
]

const TYPE_COLORS = [CHART.c1, CHART.c2, CHART.c3, CHART.c4, CHART.c8, CHART.c6]

function NeedLine({ item }: { item: NeedItem }) {
  return (
    <li>
      <Link href={item.href} className="rf-row rf-focus group flex min-h-11 items-start gap-3 rounded-lg px-2 py-2">
        <span className={cn("mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-md ring-1 ring-inset", item.tone === "alert" ? "bg-signal-rose-soft text-signal-rose-ink ring-signal-rose-line" : "bg-signal-amber-soft text-signal-amber-ink ring-signal-amber-line")}>
          <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="sr-only">{item.tone === "alert" ? "Urgent" : "Needs a look"}</span>
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[13px] font-semibold text-foreground group-hover:text-primary">{item.title}</span>
          <span className="block text-[12px] leading-5 text-muted-foreground">{item.detail}</span>
          <span className="block text-[11.5px] text-muted-foreground">Who acts: {item.who}</span>
        </span>
        <span className="mt-1 inline-flex shrink-0 items-center gap-0.5 text-[12px] font-semibold text-primary">
          {item.action}
          <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
        </span>
      </Link>
    </li>
  )
}

export function OwnerPanels({ pack, st, period, agg, aggState, jobs, jobsState, allPlants, plantName, onOpen, busy }: Props) {
  const router = useRouter()
  const s = sections(pack)
  const tag = period.tag
  const pq = periodQuery(period)
  const [flow, setFlow] = useState<"value" | "pieces" | "orders">("value")
  const customersQuery = useCustomers()
  const customerNames = useMemo(
    () => new Map((Array.isArray(customersQuery.data) ? customersQuery.data : []).map((row: any) => [String(row.id), String(row.name || row.customer_name || row.customer_code || "")])),
    [customersQuery.data],
  )
  const needs = needsOf(pack)
  const use = machineUse(pack)
  const salesSeries: any[] = s.sales.series || []
  const prodSeries: any[] = s.production.series || []
  const qualitySeries: any[] = s.quality.series || []
  const dispatchValue = figure(pack, "dispatch_value")
  const dispatchQty = figure(pack, "dispatch_qty")

  // ── order flow: one unit per view ─────────────────────────────────────────────────────────────
  const flowChart =
    flow === "value" ? (
      <ReportBarChart data={salesSeries} x="bucket" granularity={period.granularity} unit="₹" series={[{ key: "dispatch_value", label: "Dispatched ₹", color: CHART.c1 }]}
        ariaLabel={`Dispatched ₹ per ${period.granularity}, ${period.label}`} emptyText={`Nothing dispatched in ${period.label}.`} height={230} />
    ) : flow === "pieces" ? (
      <ReportBarChart data={salesSeries} x="bucket" granularity={period.granularity} unit="pcs" series={[{ key: "dispatch_qty", label: "Dispatched pieces", color: CHART.c8 }]}
        ariaLabel={`Dispatched pieces per ${period.granularity}, ${period.label}`} emptyText={`Nothing dispatched in ${period.label}.`} height={230} />
    ) : (
      <ReportBarChart data={salesSeries} x="bucket" granularity={period.granularity} unit="orders"
        series={[{ key: "orders_created", label: "Orders booked", color: CHART.c2 }, { key: "orders_closed", label: "Orders closed", color: CHART.c7 }]}
        ariaLabel={`Orders booked and closed per ${period.granularity}, ${period.label}`} emptyText={`No order booked or closed in ${period.label}.`} height={230} />
    )

  // ── exception streams (counts, each opens its list) ───────────────────────────────────────────
  const streams: Array<{ key: string; label: string; value: number | null; href: string; state: PartState }> = [
    { key: "late", label: "Late customer orders", value: figure(pack, "delayed_orders"), href: "/reports/exceptions?kind=late", state: st("sales.delayed_orders") },
    { key: "stopped", label: "Stopped job cards", value: figure(pack, "blocked_jobs"), href: "/reports/exceptions?kind=stopped", state: st("production.blocked_jobs") },
    { key: "held", label: "Active QC holds", value: figure(pack, "active_qc_holds"), href: "/reports/exceptions?kind=held", state: st("quality.active_holds") },
    { key: "short", label: "Materials below reorder", value: figure(pack, "low_stock_items"), href: "/reports/exceptions?kind=short", state: st("inventory.low_stock_count") },
    { key: "review", label: "Floor entries to review", value: figure(pack, "floor_entries_to_review"), href: "/reports/exceptions?kind=review", state: st("exceptions.floor_entries_to_review") },
    { key: "expired", label: "Expired sales orders", value: aggState.loading || aggState.error ? null : Number(agg.expired_open_count || 0), href: "/sales-orders?expired=1", state: aggState },
  ]

  // ── order book (sales aggregates: all orders to date and now) ────────────────────────────────
  const booked = Number(agg.booked_value || 0)
  const steps = orderSteps(agg)
  const customers = (Array.isArray(agg.open_value_by_customer) ? agg.open_value_by_customer : []) as any[]
  const topCustomers = customers.slice(0, 6)
  const restCustomers = customers.slice(6)
  const restValue = restCustomers.reduce((sum, row) => sum + Number(row.open_value || 0), 0)

  // ── the floor ─────────────────────────────────────────────────────────────────────────────────
  const pipeline = new Map<string, number>()
  for (const row of s.production.stage_pipeline || []) {
    const raw = String(row.stage_type || "").toUpperCase()
    const stage = raw === "PACKING" || raw === "QC" ? "PROCESS" : raw
    pipeline.set(stage, (pipeline.get(stage) || 0) + Number(row.count || 0))
  }
  const atGate = figure(pack, "ready_job_count")
  const stageCounts = (Array.isArray(jobs.stage_counts) ? jobs.stage_counts : []).filter((row: any) => Number(row.count) > 0)
  const openCards = Number(jobs.open_cards || 0)
  const machines: any[] = s.production.machine_utilization || []
  const failByStage: any[] = s.quality.fail_by_stage || []

  // ── stock ─────────────────────────────────────────────────────────────────────────────────────
  const byType: any[] = (s.inventory.summary?.value_by_type || s.inventory.value_by_type || []).filter((row: any) => Number(row.value_inr) > 0)
  const noCost = Number(s.inventory.summary?.no_cost_count || 0)

  // ── material check (the month of the period's end) ───────────────────────────────────────────
  const v = s.variance.summary || {}
  // 30 Nov Reports R4: `materials` carries one honest status per material (Count needed until counted; general
  // codes matched to the item issued). Older answers only have `items` and the month-wide `actual_entered`.
  const hasMaterials = Array.isArray(s.variance.materials)
  const items: any[] = hasMaterials
    ? s.variance.materials.filter((row: any) => row.status !== "MATCHED" && row.status !== "NO_USE").map((row: any) => ({
        key: `${row.plant_id}-${row.code}`, name: row.name || row.code, unit: row.unit || "kg", issued: row.issued, recipe: row.recipe,
        counted: !!row.counted, label: row.status_label || "Count needed", tone: !row.counted ? "muted" : row.status === "WITHIN" ? "good" : "alert",
      }))
    : (s.variance.items || []).map((row: any) => {
        const isCounted = row.actual !== null && row.actual !== undefined && v.actual_entered !== false
        return {
          key: `${row.plant_id}-${row.item_code}`, name: row.name || row.item_code, unit: ["pcs", "nos", "pc", "no"].includes(String(row.uom || "").toLowerCase()) ? "pcs" : "kg",
          issued: row.ledger, recipe: row.theoretical, counted: isCounted, label: !isCounted ? "Count needed" : row.over_tolerance ? "Over the limit" : "Within the limit",
          tone: !isCounted ? "muted" : row.over_tolerance ? "alert" : "good",
        }
      })
  const counted = hasMaterials ? Number(v.counted_items ?? items.filter((row) => row.counted).length) : items.filter((row) => row.counted).length
  const active = hasMaterials ? Number(v.active_items ?? items.length) : items.length
  const allCounted = hasMaterials ? v.all_counted === true : v.actual_entered !== false && counted === items.length

  // ── plants side by side ───────────────────────────────────────────────────────────────────────
  const plantRows = s.plants

  // ── phone section headers: one line each (the panels fold below sm) ──────────────────────────
  const known = (state: PartState, text: string) => (state.loading ? "Loading…" : state.error ? "Couldn't load" : text)
  const packState = st()
  const streamTotal = streams.reduce((total, row) => total + (row.value || 0), 0)
  const outputPacked = prodSeries.reduce((total, row) => total + Number(row.packing_qty || 0), 0)
  const pipelineCards = FLOW_STAGES.reduce((total, stage) => total + (stage.key === "DISPATCH" ? atGate ?? pipeline.get("DISPATCH") ?? 0 : pipeline.get(stage.key) || 0), 0)
  const otifNow = figure(pack, "otif_percent")
  const qcNow = figure(pack, "qc_pass_percent")
  const stockNow = figure(pack, "inventory_value")
  const sum = {
    flow: known(packState, dispatchValue === null ? `Nothing dispatched in ${tag}` : `${inrWords(dispatchValue)} dispatched in ${tag}`),
    needs: known(packState, needs.length ? `${num(needs.length)} to decide · ${needs[0].title}` : "Nothing waits for you"),
    health: known(packState, `On time ${otifNow === null ? "not measured" : pct(otifNow)} · QC pass ${qcNow === null ? "not measured" : pct(qcNow)}`),
    streams: known(packState, streamTotal ? `${num(streamTotal)} open across ${num(streams.length)} lists` : "None open"),
    book: known(aggState, booked ? `${inrWords(booked)} booked · ${inrWords(Number(agg.dispatched_value || 0))} dispatched` : "Nothing booked yet"),
    bookStatus: known(aggState, `${qty(agg.total_order_count, "orders")} by where they are`),
    customers: known(aggState, topCustomers.length ? `${customerNames.get(String(topCustomers[0].customer_id)) || topCustomers[0].customer_name || "Customer"} · ${inrWords(Number(topCustomers[0].open_value || 0))}` : "No open order value"),
    output: known(packState, `${qty(outputPacked, "pcs")} packed in ${tag}`),
    openWork: known(packState, `${qty(pipelineCards, "cards")} on the route${figure(pack, "blocked_jobs") ? ` · ${num(figure(pack, "blocked_jobs"))} stopped` : ""}`),
    cards: known(jobsState, `${num(openCards)} open · ${num(jobs.completed_cards)} completed`),
    machines: known(packState, use.measured === false ? "Not measured" : figure(pack, "machine_use_percent") === null ? "Not measured" : `${pct(figure(pack, "machine_use_percent"))} of shift hours`),
    inspection: known(packState, `${qty(figure(pack, "qc_checked"), "checks")} · ${num(figure(pack, "qc_failed"))} failed`),
    stock: known(packState, stockNow === null ? "No stock with a cost" : `${inrWords(stockNow)} in stock`),
    material: known(packState, !items.length ? "Nothing issued this month yet" : allCounted ? `All ${num(active)} counted` : `Count needed for ${num(Math.max(0, active - counted))} of ${num(active)}`),
    plants: known(packState, plantRows.length > 1 ? `${num(plantRows.length)} plants` : plantName || "This plant"),
  }

  return (
    <>
      <ReportGrid wide>
        <ReportPanel
          title="Order flow"
          collapse={{ key: "owner-order-flow", defaultOpen: true, summary: sum.flow }}
          hint={<><ScopeTag scope="period" label={tag} className="mr-1.5 align-[1px]" />Per {period.granularity}. One unit at a time: switch between ₹, pieces and orders.</>}
          action={{ href: `/reports/sales?${pq}`, label: "Sales" }}
          state={st("sales.series")}
          skeletonHeight={250}
          extra={<Segmented size="sm" ariaLabel="What the chart shows" value={flow} onChange={setFlow} options={[{ key: "value", label: "₹" }, { key: "pieces", label: "Pieces" }, { key: "orders", label: "Orders" }]} />}
        >
          <div className={cn("transition-opacity duration-200", busy && "opacity-60")}>{flowChart}</div>
          <dl className="mt-3 grid grid-cols-3 divide-x divide-border overflow-hidden rounded-lg border border-border text-center">
            {[
              ["Booked", `${qty(figure(pack, "orders_created"), "orders")}`],
              ["Dispatched", dispatchValue === null ? "—" : inrWords(dispatchValue)],
              ["Average rate", dispatchValue && dispatchQty ? `₹${num(dispatchValue / dispatchQty, 2)}/pc` : "—"],
            ].map(([label, value]) => (
              <div key={label} className="px-2 py-2"><dt className="text-[11px] text-muted-foreground">{label} in {tag}</dt><dd className="text-[14px] font-semibold tabular-nums">{value}</dd></div>
            ))}
          </dl>
        </ReportPanel>

        <ReportPanel title="Needs your decision" collapse={{ key: "owner-needs", defaultOpen: true, summary: sum.needs }} hint="Most urgent first. Each line opens its list." action={{ href: `/reports/exceptions?${pq}`, label: "All exceptions" }} state={st()} skeletonHeight={250}>
          {needs.length ? (
            <ul className="-mx-2 space-y-0.5" data-testid="owner-needs">{needs.map((item) => <NeedLine key={item.kind} item={item} />)}</ul>
          ) : (
            <div className="flex items-center gap-3 rounded-lg border border-signal-emerald-line bg-signal-emerald-soft px-4 py-4 text-[13px] text-signal-emerald-ink">
              <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" />
              Nothing is late, stopped, held or short right now.
            </div>
          )}
        </ReportPanel>
      </ReportGrid>

      <ReportGrid wide>
        <ReportPanel title="Operating health" collapse={{ key: "owner-health", summary: sum.health }} hint={<><ScopeTag scope="period" label={tag} className="mr-1.5 align-[1px]" />Against the targets (the tick on each ring); vs {period.compareLabel} under each.</>}>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <TargetGauge label="On time, in full" value={figure(pack, "otif_percent")} target={TARGETS.otif} color={CHART.c3} state={st("sales.otif_percent")}
              notMeasured={pack && figure(pack, "otif_percent") === null ? { reason: s.reasons.otif_percent || "No order closed" } : null}
              detail={`${num(s.sales.summary?.otif_measured)} closed orders`} compareLabel={period.compareLabel} previous={before(pack, "otif_percent")} href={`/reports/sales?${pq}`} />
            <TargetGauge label="Schedule adherence" value={figure(pack, "adherence_percent")} target={TARGETS.adherence} color={CHART.c6} state={st("production.schedule_adherence_percent")}
              notMeasured={pack && figure(pack, "adherence_percent") === null ? { reason: s.reasons.adherence_percent || "No planned slot finished" } : null}
              detail="Slots done in their own slot" compareLabel={period.compareLabel} previous={before(pack, "adherence_percent")} href={`/reports/plan-vs-actual?${pq}`} />
            <TargetGauge label="QC pass rate" value={figure(pack, "qc_pass_percent")} target={TARGETS.qcPass} color={CHART.c7} state={st("quality.pass_rate")}
              notMeasured={pack && figure(pack, "qc_pass_percent") === null ? { reason: s.reasons.qc_pass_percent || "No inspection" } : null}
              detail={`${num(figure(pack, "qc_checked"))} inspections`} compareLabel={period.compareLabel} previous={before(pack, "qc_pass_percent")} href={`/reports/quality?${pq}`} />
            <TargetGauge label="Order book delivered" value={booked > 0 ? (Number(agg.dispatched_value || 0) / booked) * 100 : null} color={CHART.c1} state={aggState}
              notMeasured={!aggState.loading && !aggState.error && booked <= 0 ? { reason: "No order with a rate booked yet" } : null}
              detail="Dispatched ÷ booked, all orders to date" href="/sales-orders?status=all" />
          </div>
        </ReportPanel>

        <ReportPanel title="Exception streams" collapse={{ key: "owner-streams", summary: sum.streams }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />Live counts behind Needs your decision.</>} action={{ href: "/reports/exceptions", label: "Exceptions" }}>
          <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border text-[13px]" data-testid="owner-streams">
            {streams.map((row) => (
              <li key={row.key}>
                <Link href={row.href} className="rf-row rf-focus flex min-h-11 items-center justify-between gap-3 px-3 py-2">
                  <span className="text-foreground/85">{row.label}</span>
                  {row.state.loading ? (
                    <span className="text-[12px] text-muted-foreground">Loading…</span>
                  ) : row.state.error || row.value === null ? (
                    <span className="text-[12px] font-medium text-signal-rose-ink" title={row.state.error || undefined}>Couldn&apos;t load</span>
                  ) : (
                    <span className={cn("rounded-full px-2 py-0.5 text-[12px] font-semibold tabular-nums", row.value ? "bg-signal-amber-soft text-signal-amber-ink" : "bg-signal-emerald-soft text-signal-emerald-ink")}>
                      {row.value ? num(row.value) : "None"}
                    </span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </ReportPanel>
      </ReportGrid>

      <ReportGrid cols={3}>
        <ReportPanel title="Where the order book stands" collapse={{ key: "owner-book", summary: sum.book }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />{booked ? `${inrWords(booked)} booked across all orders to date` : "All orders to date, in ₹"}</>}
          action={{ href: "/sales-orders", label: "Orders" }} state={aggState} skeletonHeight={150}>
          <StackedBar format={(value) => inrWords(value)} parts={[
            { label: "Dispatched", value: Number(agg.dispatched_value || 0), color: CHART.c7 },
            { label: "Released, in production", value: Number(agg.released_open_value || 0), color: CHART.c1 },
            { label: "Not yet released", value: Math.max(0, Number(agg.open_order_book_value || 0) - Number(agg.released_open_value || 0)), color: CHART.c6 },
          ]} />
          <div className="mt-4 grid grid-cols-3 divide-x divide-border overflow-hidden rounded-lg border border-border text-center">
            {([
              ["Open qty", qty(agg.open_qty, "pcs"), "/sales-orders"],
              ["On hold", qty(agg.hold_qty, "pcs"), "/sales-orders?status=closed"],
              ["Expired orders", num(agg.expired_open_count), "/sales-orders?expired=1"],
            ] as const).map(([label, value, href]) => (
              <Link key={label} href={href} className="rf-row rf-focus px-2 py-2.5"><span className="block text-[11px] text-muted-foreground">{label}</span><span className="block text-[14px] font-semibold tabular-nums">{value}</span></Link>
            ))}
          </div>
        </ReportPanel>

        <ReportPanel title="Order book by status" collapse={{ key: "owner-book-status", summary: sum.bookStatus }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />{num(agg.total_order_count)} sales orders, by where they are. Tap a step.</>}
          action={{ href: "/sales-orders?status=all", label: "Orders" }} state={aggState} skeletonHeight={150}>
          <StackedBar legend={false} format={(value) => qty(value, "orders")} parts={steps.map((step, index) => ({ label: step.label, value: step.value, color: [CHART.c6, CHART.c2, CHART.c1, CHART.c7, CHART.c5][index] }))} />
          <BarList className="mt-3" unit="orders" onRowClick={(key) => router.push(steps.find((step) => step.key === key)?.href || "/sales-orders")}
            rows={steps.map((step, index) => ({ key: step.key, label: step.label, value: step.value, color: [CHART.c6, CHART.c2, CHART.c1, CHART.c7, CHART.c5][index] }))} />
        </ReportPanel>

        <ReportPanel title="Largest open orders by customer" collapse={{ key: "owner-customers", summary: sum.customers }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />Open order value. Tap a customer for Customer 360.</>}
          action={{ href: "/reports/customer-360", label: "Customer 360" }} state={aggState} skeletonHeight={150}>
          <BarList unit="₹" emptyText="No open order value." onRowClick={(id) => router.push(`/reports/customer-360?customer=${encodeURIComponent(id)}`)}
            rows={topCustomers.map((row) => ({ key: String(row.customer_id), label: customerNames.get(String(row.customer_id)) || row.customer_name || "Customer", value: Number(row.open_value || 0) }))} />
          {restCustomers.length ? <p className="mt-2 px-1.5 text-[12px] text-muted-foreground">{num(restCustomers.length)} more customers · {inrWords(restValue)}</p> : null}
        </ReportPanel>
      </ReportGrid>

      <ReportGrid wide>
        <ReportPanel title="Production output by stage" collapse={{ key: "owner-output", summary: sum.output }} hint={<><ScopeTag scope="period" label={tag} className="mr-1.5 align-[1px]" />Good output per {period.granularity}, each stage in its own unit (never added together).</>}
          action={{ href: `/reports/production?${pq}`, label: "Production" }} state={st("production.series")} skeletonHeight={260}>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {OUTPUT_STAGES.map((stage) => {
              const total = prodSeries.reduce((sum, row) => sum + Number(row[stage.key] || 0), 0)
              return (
                <div key={stage.key} className="min-w-0 rounded-lg border border-border p-2.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <p className="text-[12px] font-semibold text-muted-foreground">{stage.label} <span className="font-normal">· {stage.unit}</span></p>
                    <p className="text-[16px] font-bold tabular-nums"><CountUp value={total} format={(value) => num(value)} /><small className="ml-1 text-[11.5px] font-semibold text-muted-foreground">{stage.unit}</small></p>
                  </div>
                  <ReportBarChart data={prodSeries} x="bucket" granularity={period.granularity} unit={stage.unit} height={110}
                    series={[{ key: stage.key, label: stage.label, color: stage.color }]} ariaLabel={`${stage.label} ${stage.unit} per ${period.granularity}, ${period.label}`}
                    emptyText={`No ${stage.label.toLowerCase()} output in ${tag}.`} />
                </div>
              )
            })}
          </div>
        </ReportPanel>

        <ReportPanel title="Where open work is" collapse={{ key: "owner-open-work", summary: sum.openWork }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />Open job cards along the route. Tap a stage for its cards.</>}
          action={{ href: "/production/job-cards", label: "Job cards" }} state={st("production.active_job_cards")} skeletonHeight={260}>
          <ol className="space-y-1.5" data-testid="owner-flow">
            {FLOW_STAGES.map((stage, index) => {
              const count = stage.key === "DISPATCH" ? atGate ?? pipeline.get("DISPATCH") ?? 0 : pipeline.get(stage.key) || 0
              const top = Math.max(1, ...FLOW_STAGES.map((entry) => (entry.key === "DISPATCH" ? atGate ?? pipeline.get("DISPATCH") ?? 0 : pipeline.get(entry.key) || 0)))
              return (
                <li key={stage.key}>
                  <Link href={stage.key === "DISPATCH" ? "/logistics/dispatch" : `/production/job-cards?stage=${stage.key}`} className="rf-row rf-focus flex min-h-11 items-center gap-3 rounded-lg px-2 py-1.5">
                    <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full text-[11.5px] font-bold text-white" style={{ background: STAGE_COLORS[stage.key] || CHART.c1 }} aria-hidden="true">{index + 1}</span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline justify-between gap-2 text-[13px]"><span className="font-semibold">{stage.label}</span><span className="font-bold tabular-nums">{qty(count, "cards")}</span></span>
                      <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-muted"><span className="rf-bar-x block h-full rounded-full" style={{ width: `${(count / top) * 100}%`, background: STAGE_COLORS[stage.key] || CHART.c1, ["--rf-delay" as string]: `${index * 60}ms` }} /></span>
                    </span>
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                  </Link>
                </li>
              )
            })}
          </ol>
          {figure(pack, "blocked_jobs") ? (
            <button type="button" onClick={() => onOpen("stopped")} className="rf-focus mt-2 inline-flex min-h-9 items-center gap-1 rounded-md px-2 text-[12.5px] font-semibold text-signal-rose-ink hover:underline max-sm:min-h-11">
              {qty(figure(pack, "blocked_jobs"), "cards")} stopped along the way <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : <p className="mt-2 px-2 text-[12px] text-muted-foreground">No card is stopped.</p>}
        </ReportPanel>
      </ReportGrid>

      <ReportGrid cols={3}>
        <ReportPanel title="Open job cards by stage" collapse={{ key: "owner-cards", summary: sum.cards }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />{num(openCards)} open · {num(jobs.completed_cards)} completed. Tap a stage.</>}
          action={{ href: "/production/job-cards", label: "Job cards" }} state={jobsState} skeletonHeight={170}>
          <BarList unit="cards" emptyText="No open job cards." onRowClick={(stage) => router.push(`/production/job-cards?stage=${stage}`)}
            rows={stageCounts.map((row: any) => ({ key: String(row.stage), label: stageWords(row.stage), value: Number(row.count), color: STAGE_COLORS[String(row.stage).toUpperCase()] || CHART.c1, detail: openCards ? `${pct((Number(row.count) / openCards) * 100, 0)} of open cards` : undefined }))} />
        </ReportPanel>

        <ReportPanel title="Machine use" collapse={{ key: "owner-machine-use", summary: sum.machines }} hint={<><ScopeTag scope="period" label={tag} className="mr-1.5 align-[1px]" />Run hours ÷ available shift hours (24 h a day), per machine.</>}
          action={{ onClick: () => onOpen("machines"), label: "Per machine" }} state={st("production.avg_machine_utilization_percent")} skeletonHeight={170}>
          {use.measured === false ? (
            <div className="space-y-3">
              <NotMeasured reason={use.reason || "Floor runs have no start or end time"} fix={{ href: "/production/entry", label: "Log runs with start and end times" }} />
              {machines.some((row) => Number(row.runs) > 0) ? (
                <>
                  <p className="text-[12px] text-muted-foreground">Runs logged on each machine (counted, not timed):</p>
                  <BarList unit="runs" rows={machines.filter((row) => Number(row.runs) > 0).slice(0, 6).map((row) => ({ key: String(row.machine_id), label: row.machine_name || row.machine_code, value: Number(row.runs), color: CHART.neutral }))} />
                </>
              ) : null}
            </div>
          ) : (
            <BarList unit="%" max={100} emptyText="No active machines for this plant." onRowClick={() => onOpen("machines")}
              rows={machines.slice(0, 8).map((row) => ({ key: String(row.machine_id), label: row.machine_name || row.machine_code, value: row.utilization_percent, color: Number(row.utilization_percent) > 100 ? CHART.bad : CHART.c1, detail: `${num(row.run_hours, 1)} h of ${num(row.available_hours)} h · ${num(row.runs)} runs` }))} />
          )}
        </ReportPanel>

        <ReportPanel title="Inspection results" collapse={{ key: "owner-inspection", summary: sum.inspection }} hint={<><ScopeTag scope="period" label={tag} className="mr-1.5 align-[1px]" />Checks passed and failed per {period.granularity}.</>}
          action={{ href: `/reports/quality?${pq}`, label: "Quality" }} state={st("quality.series")} skeletonHeight={170}>
          <ReportBarChart data={qualitySeries} x="bucket" granularity={period.granularity} unit="checks" height={150}
            series={[{ key: "passed", label: "Passed", color: CHART.good, stack: "q" }, { key: "failed", label: "Failed", color: CHART.bad, stack: "q" }]}
            ariaLabel={`Checks passed and failed per ${period.granularity}, ${period.label}`} emptyText={`No inspection in ${tag}.`} />
          {failByStage.length ? (
            <button type="button" onClick={() => onOpen("quality")} className="rf-focus mt-2 flex w-full flex-wrap gap-1.5 rounded-md text-left" aria-label="Open where checks failed">
              {failByStage.slice(0, 5).map((row) => (
                <span key={row.stage_type} className="rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11.5px] font-medium text-signal-rose-ink">{stageWords(row.stage_type)} · {num(row.count)} failed</span>
              ))}
            </button>
          ) : null}
        </ReportPanel>
      </ReportGrid>

      <ReportGrid cols={2}>
        <ReportPanel title="Inventory mix" collapse={{ key: "owner-stock-mix", summary: sum.stock }} hint={<><ScopeTag scope="now" className="mr-1.5 align-[1px]" />{figure(pack, "inventory_value") !== null ? `${inrWords(figure(pack, "inventory_value"))} by material type, ₹ only` : "Stock value by material type, ₹ only"}</>}
          action={{ onClick: () => onOpen("stock"), label: "Details" }} state={st("inventory.total_value")} skeletonHeight={140}>
          {byType.length ? (
            <StackedBar format={(value) => inrWords(value)} parts={byType.map((row, index) => ({ label: row.label || row.type, value: Number(row.value_inr), color: TYPE_COLORS[index % TYPE_COLORS.length] }))} />
          ) : <EmptyState title="No stock with a cost" hint={noCost ? `${num(noCost)} items have no cost.` : undefined} action={noCost ? { href: "/inventory/rm-costing", label: "Set the costs" } : undefined} />}
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-t border-border pt-2 text-[12px] text-muted-foreground">
            <span>Usable paper <b className="text-foreground">{qty(s.inventory.summary?.usable_kg, "kg")}</b></span>
            <span>Waiting for QC <b className="text-foreground">{qty(s.inventory.summary?.qc_hold_qty, "kg")}</b></span>
            <span>On hold <b className="text-foreground">{qty(s.inventory.summary?.blocked_qty, "kg")}</b></span>
            {noCost ? <Link href="/inventory/rm-costing" className="font-semibold text-signal-amber-ink underline decoration-dotted underline-offset-2">{num(noCost)} {noCost === 1 ? "item has" : "items have"} no cost</Link> : null}
          </div>
        </ReportPanel>

        <ReportPanel collapse={{ key: "owner-material-check", summary: sum.material }} title={`Material check${v.month ? `, ${new Date(`${v.month}-01T00:00:00+05:30`).toLocaleDateString("en-IN", { month: "long", year: "numeric", timeZone: "Asia/Kolkata" })}` : ""}`}
          hint="Issued from stores vs what the recipes say vs the month-end count. A gap is judged only once the count is in." action={{ href: `/reports/variance?${pq}`, label: "Material check" }}
          state={st("variance.ledger_kg")} skeletonHeight={140}>
          {items.length && !allCounted ? (
            <p className="mb-2 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] text-signal-amber-ink">
              {counted ? `Actual use is counted for ${num(counted)} of ${num(active)} materials; the rest say "Count needed".` : "The month is not closed: actual use is not counted, so no gap is judged yet."}{" "}
              <Link href={v.close_href || "/production/reconciliation"} className="font-semibold underline underline-offset-2">Month-end close</Link>
            </p>
          ) : null}
          {items.length ? (
            <ul className="divide-y divide-border text-[12.5px]">
              {items.slice(0, 4).map((row) => (
                <li key={row.key} className="flex items-center justify-between gap-3 py-1.5">
                  <span className="min-w-0"><span className="block truncate font-semibold">{row.name}</span><span className="block text-[11.5px] text-muted-foreground tabular-nums">Issued {qty(row.issued, row.unit)} · recipe {qty(row.recipe, row.unit)}</span></span>
                  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11.5px] font-semibold", row.tone === "muted" ? "bg-muted text-muted-foreground" : row.tone === "alert" ? "bg-signal-rose-soft text-signal-rose-ink" : "bg-signal-emerald-soft text-signal-emerald-ink")}>
                    {row.label}
                  </span>
                </li>
              ))}
            </ul>
          ) : <EmptyState title="Nothing issued this month yet" />}
        </ReportPanel>
      </ReportGrid>

      <ReportPanel id="plants" collapse={{ key: "owner-plants", summary: sum.plants }} title="Plants side by side" hint={allPlants ? "Every plant you can see. Stock and orders are now; dispatched and on time follow the period. A blank is a part that could not be loaded, never 0." : `${plantName || "This plant"} only. Pick All plants at the top to compare plants.`}
        state={st()} skeletonHeight={160}>
        {plantRows.length > 1 ? (
          <div className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <div><p className="mb-1.5 text-[12px] font-semibold text-muted-foreground">Stock value (₹, now)</p>
                <BarList unit="₹" rows={plantRows.map((row) => ({ key: row.plant_id, label: row.plant_name, value: row.inventory_value, color: CHART.c1 }))} /></div>
              <div><p className="mb-1.5 text-[12px] font-semibold text-muted-foreground">Late orders (now)</p>
                <BarList unit="orders" rows={plantRows.map((row) => ({ key: row.plant_id, label: row.plant_name, value: row.delayed_orders, color: CHART.bad }))} /></div>
            </div>
            <ReportTable caption="Plants side by side" rows={plantRows} rowKey={(row: any) => row.plant_id} initialSort={{ key: "plant", dir: "asc" }}
              drawer={{ title: (row: any) => row.plant_name, subtitle: () => `Now, and ${period.label} for dispatched and on time`, body: (row: any) => (
                <DrawerFacts items={[
                  { label: "Dispatched", value: qty(row.dispatch_qty, "pcs") }, { label: "On time, in full", value: row.otif_percent === null ? "No order closed" : pct(row.otif_percent) },
                  { label: "Open job cards", value: num(row.job_cards) }, { label: "Stopped", value: num(row.blocked_jobs) }, { label: "Ready at the gate", value: num(row.ready_job_count) },
                  { label: "Late orders", value: num(row.delayed_orders) }, { label: "Stock value", value: inrExact(row.inventory_value) }, { label: "Items with no cost", value: num(row.no_cost_count) },
                  { label: "Low stock", value: num(row.low_stock) }, { label: "Waiting for QC", value: qty(row.qc_pending_kg, "kg") }, { label: "Paper on hold", value: qty(row.blocked_qty, "kg") },
                ]} />
              ) }}
              columns={[
                { key: "plant", header: "Plant", card: "title", cell: (row: any) => row.plant_name, sortValue: (row: any) => row.plant_name },
                { key: "dispatch", header: "Dispatched", align: "right", card: "value", cell: (row: any) => qty(row.dispatch_qty, "pcs"), sortValue: (row: any) => row.dispatch_qty },
                { key: "otif", header: "On time", align: "right", card: "fact", cell: (row: any) => (row.otif_percent === null || row.otif_percent === undefined ? "—" : pct(row.otif_percent)), sortValue: (row: any) => row.otif_percent },
                { key: "cards", header: "Open cards", align: "right", card: "fact", cell: (row: any) => num(row.job_cards), sortValue: (row: any) => row.job_cards },
                { key: "stopped", header: "Stopped", align: "right", card: "fact", cell: (row: any) => num(row.blocked_jobs), sortValue: (row: any) => row.blocked_jobs },
                { key: "gate", header: "At the gate", align: "right", hideBelow: "lg", cell: (row: any) => num(row.ready_job_count), sortValue: (row: any) => row.ready_job_count },
                { key: "late", header: "Late", align: "right", card: "fact", cell: (row: any) => num(row.delayed_orders), sortValue: (row: any) => row.delayed_orders },
                { key: "stock", header: "Stock value", align: "right", hideBelow: "md", cell: (row: any) => inr(row.inventory_value), sortValue: (row: any) => row.inventory_value },
                { key: "low", header: "Low stock", align: "right", hideBelow: "lg", cell: (row: any) => num(row.low_stock), sortValue: (row: any) => row.low_stock },
                { key: "qc", header: "Waiting for QC", align: "right", hideBelow: "xl", cell: (row: any) => qty(row.qc_pending_kg, "kg"), sortValue: (row: any) => row.qc_pending_kg },
              ]} />
          </div>
        ) : plantRows.length === 1 ? (
          <DrawerFacts className="max-w-xl" items={[
            { label: "Plant", value: plantRows[0].plant_name }, { label: "Dispatched", value: qty(plantRows[0].dispatch_qty, "pcs") },
            { label: "Open job cards", value: num(plantRows[0].job_cards) }, { label: "Late orders", value: num(plantRows[0].delayed_orders) },
            { label: "Stock value", value: inrWords(plantRows[0].inventory_value) }, { label: "Low stock", value: num(plantRows[0].low_stock) },
          ]} />
        ) : <EmptyState title="No plant figures" hint="Pick All plants at the top to compare plants." />}
      </ReportPanel>
    </>
  )
}

// ── drawers ─────────────────────────────────────────────────────────────────────────────────────

export function OwnerDrawer({ which, onClose, pack, tag }: { which: DrawerKey | null; onClose: () => void; pack: any; tag: string }) {
  const s = sections(pack)
  const titles: Record<DrawerKey, [string, string]> = {
    stopped: ["Stopped job cards", "Now: on a QC hold, or the current stage planned but not started"],
    machines: ["Machine use per machine", `${tag}: run hours ÷ available shift hours`],
    quality: ["Where checks failed", `${tag}: failed checks by check point, and holds now`],
    stock: ["Stock value", "Now: ₹ by material type, items with no cost, and what is short"],
  }
  const [title, subtitle] = which ? titles[which] : ["", ""]
  const stopped: any[] = s.production.blocked_rows || []
  const machines: any[] = s.production.machine_utilization || []
  const use = machineUse(pack)
  return (
    <ReportDrawer open={which !== null} onClose={onClose} title={title} subtitle={subtitle} testId="owner-drawer"
      footer={which === "stopped" ? <Link href="/reports/exceptions?kind=stopped" className="erp-btn-primary">All exceptions</Link>
        : which === "machines" ? <Link href="/reports/production?tab=machines" className="erp-btn-primary">Production › Machines</Link>
          : which === "quality" ? <Link href="/reports/quality" className="erp-btn-primary">Quality report</Link>
            : which === "stock" ? <Link href="/inventory" className="erp-btn-primary">Stock overview</Link> : null}>
      {which === "stopped" ? (
        stopped.length ? (
          <ul className="space-y-2">
            {stopped.map((row) => (
              <li key={row.job_card_id || row.job_card_no}>
                <Link href={`/production/job-cards/${row.job_card_id}`} className="rf-lift rf-focus block rounded-lg border border-border p-3">
                  <span className="flex items-baseline justify-between gap-2"><b>{row.job_card_no}</b><span className="text-[12px] text-muted-foreground">{stageWords(row.current_stage)}</span></span>
                  <span className="block text-[12.5px] text-muted-foreground">{row.customer_name || "—"} · {row.reason || "needs a decision"}{row.planned_qty ? ` · ${qty(row.planned_qty, "pcs")}` : ""}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : <EmptyState title="No card is stopped" />
      ) : which === "machines" ? (
        <div className="space-y-3">
          {use.measured === false ? <NotMeasured reason={use.reason || "Floor runs have no start or end time"} fix={{ href: "/production/entry", label: "Log runs with start and end times" }} /> : null}
          {machines.length ? (
            <table className="w-full text-[12.5px]">
              <thead><tr className="text-left text-[11px] uppercase tracking-[.03em] text-muted-foreground"><th className="py-1">Machine</th><th className="py-1 text-right">Runs</th><th className="py-1 text-right">No times</th><th className="py-1 text-right">Hours</th><th className="py-1 text-right">Use</th></tr></thead>
              <tbody>
                {machines.map((row) => (
                  <tr key={row.machine_id} className="border-t border-border">
                    <td className="py-1.5"><b className="font-semibold">{row.machine_name || row.machine_code}</b><span className="block text-[11.5px] text-muted-foreground">{stageWords(row.stage)}</span></td>
                    <td className="py-1.5 text-right tabular-nums">{num(row.runs)}</td>
                    <td className="py-1.5 text-right tabular-nums">{num(row.untimed_runs)}</td>
                    <td className="py-1.5 text-right tabular-nums">{num(row.run_hours, 1)} h</td>
                    <td className="py-1.5 text-right font-semibold tabular-nums">{use.measured === false ? "—" : pct(row.utilization_percent)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <EmptyState title="No active machines for this plant" />}
        </div>
      ) : which === "quality" ? (
        <div className="space-y-4">
          <DrawerFacts items={[
            { label: "Pass rate", value: figure(pack, "qc_pass_percent") === null ? "Not measured" : pct(figure(pack, "qc_pass_percent")) },
            { label: "Checks", value: num(figure(pack, "qc_checked")) }, { label: "Failed", value: num(figure(pack, "qc_failed")) },
            { label: "On hold now", value: num(figure(pack, "active_qc_holds")) },
          ]} />
          <BarList unit="checks" emptyText="No failed check in this period." rows={(s.quality.fail_by_stage || []).map((row: any) => ({ key: String(row.stage_type), label: stageWords(row.stage_type), value: Number(row.count), color: CHART.bad }))} />
          {(s.quality.hold_rows || []).length ? (
            <div>
              <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Holds now</p>
              <ul className="divide-y divide-border">{(s.quality.hold_rows as any[]).map((row, index) => <li key={row.id || index} className="py-1.5"><b>{row.job_card_no || "Card"}</b> · {stageWords(row.stage_type)} · {row.reason || row.hold_reason || "quality hold"}</li>)}</ul>
            </div>
          ) : null}
        </div>
      ) : which === "stock" ? (
        <div className="space-y-4">
          <DrawerFacts items={(s.inventory.summary?.value_by_type || []).map((row: any) => ({ label: row.label || row.type, value: <>{inrExact(row.value_inr)} <span className="font-normal text-muted-foreground">· {num(row.items)} items</span></> }))} />
          {(s.inventory.no_cost_items || []).length ? (
            <div>
              <p className="mb-1 text-[12px] font-semibold text-signal-amber-ink">No cost (left out of the value)</p>
              <ul className="divide-y divide-border text-[12.5px]">{(s.inventory.no_cost_items as any[]).map((row) => <li key={`${row.plant_id}-${row.item_id}`} className="py-1.5"><b>{row.name || row.item_code}</b> · {qty(row.qty, String(row.unit || row.uom || "").toLowerCase())}</li>)}</ul>
              <Link href="/inventory/rm-costing" className="mt-1 inline-flex min-h-9 items-center text-[12.5px] font-semibold text-primary hover:underline">Set the costs ›</Link>
            </div>
          ) : null}
          <div>
            <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Below the reorder level</p>
            {(s.inventory.risk_items?.low_stock || []).length ? (
              <ul className="divide-y divide-border text-[12.5px]">{(s.inventory.risk_items.low_stock as any[]).map((row) => <li key={`${row.plant_id}-${row.item_id || row.id}`} className="py-1.5"><b>{row.name || row.item_code}</b> · {qty(row.usable_qty ?? row.available_qty, String(row.unit || "").toLowerCase())} usable, reorder at {qty(row.reorder_level, String(row.unit || "").toLowerCase())}{row.severity === "CRITICAL" ? " · critical" : ""}</li>)}</ul>
            ) : <p className="text-[12.5px] text-muted-foreground">No material is below its reorder level.</p>}
          </div>
          <p className="text-[12px] text-muted-foreground">Figures of {dateWords(s.meta?.calculated_at)}.</p>
        </div>
      ) : null}
    </ReportDrawer>
  )
}
