"use client"

// 30 Nov 2026 Reports R1: the Owner daily pack, redone on the report frame (plan §4, decisions 1, 3, 6, 8, 10, 11).
// Every KPI and panel of the old pack is kept (the list is in the R1 report), regrouped and made honest:
//   Today in one line (HeadlineBand) → the period in one line → KPI tiles in three groups (Orders & money · Floor ·
//   Quality & stock), each marked Now or the period, compared with the period before, with a sparkline and ⓘ →
//   missing data → order flow + needs your decision → operating health + exception streams → the order book →
//   the floor → quality and stock → plants side by side (#plants, absorbs Reports › Plants).
// Every tile and panel opens its rows (a link or a drawer). Motion from the frame kit.
import { useCallback, useEffect, useMemo, useState } from "react"
import { Download, FileText } from "lucide-react"

import {
  HeadlineBand,
  KpiRow,
  KpiTile,
  MissingData,
  Refreshing,
  ReportPage,
  Sparkline,
  CHART,
  inrWords,
  num,
  partState,
  periodQuery,
  qty,
  stageWords,
  usePrefersReducedMotion,
  useReportPeriod,
  useReportPlant,
  type PartState,
} from "@/components/reports/frame"
import { useOwnerPack } from "@/hooks/use-analytics"
import { useJobCardAggregates } from "@/hooks/use-production"
import { useSalesOrderAggregates } from "@/hooks/use-sales"
import { downloadUrl } from "@/lib/api"
import { kpiInfo } from "@/lib/kpi-info-texts"
import { canReadJobCardAggregates } from "@/lib/role-matrix"
import { useAuth } from "@/context/AuthContext"

import { before, figure, machineUse, passRateSeries, periodSentence, sections, seriesOf, TARGETS } from "./owner-data"
import { OwnerDrawer, OwnerPanels, type DrawerKey } from "./owner-panels"

/** The parts of the owner-pack answer a tile or panel reads ("sales.otif_percent"…). */
export type PackState = (key?: string | string[]) => PartState

function KpiGroup({ title, hint, children }: { title: string; hint: string; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="space-y-1.5">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h2 className="text-[12px] font-bold uppercase tracking-[.05em] text-muted-foreground">{title}</h2>
        <p className="text-[12px] text-muted-foreground">{hint}</p>
      </div>
      {children}
    </section>
  )
}

/** The owner-pack query of the pack's period (5 Dec 2026): the Owner desk header asks with exactly these, so the
 * desk and the pack share one request instead of asking the server for the same month twice. */
export function useOwnerPackParams() {
  const period = useReportPeriod()
  const { plantId, allPlants } = useReportPlant()
  const plant = allPlants ? "ALL" : plantId || undefined
  return useMemo(() => ({ ...period.params, compare: "previous", ...(plant ? { plant } : {}) }), [period.params, plant])
}

export function OwnerPack({ embedded = false }: { embedded?: boolean }) {
  const period = useReportPeriod()
  const { plantName, plantId, allPlants } = useReportPlant()
  const { user, activeRole } = useAuth()
  const reduced = usePrefersReducedMotion()
  const [drawer, setDrawer] = useState<DrawerKey | null>(null)
  const closeDrawer = useCallback(() => setDrawer(null), [])

  const plant = allPlants ? "ALL" : plantId || undefined
  const params = useOwnerPackParams()
  const todayParams = useMemo(() => ({ start_date: period.today, end_date: period.today, granularity: "day", compare: "previous", ...(plant ? { plant } : {}) }), [period.today, plant])
  const q = useOwnerPack(params)
  const today = useOwnerPack(todayParams)
  const salesAgg = useSalesOrderAggregates()
  const jobsReadable = canReadJobCardAggregates([user?.role, activeRole, ...(user?.roles || [])])
  const jobsAgg = useJobCardAggregates(jobsReadable)

  const pack: any = q.data
  const s = sections(pack)
  const t = sections(today.data as any)
  const agg: any = salesAgg.data || {}
  const jobs: any = jobsAgg.data || {}
  const vs = period.compareLabel
  const tag = period.tag
  const pq = periodQuery(period)
  const st: PackState = (key) => partState(q, key)
  const aggState = partState(salesAgg)
  const jobsState: PartState = jobsReadable ? partState(jobsAgg) : { loading: false, error: "Your role cannot read the job-card totals.", retry: () => undefined }
  const use = machineUse(pack)
  const notes = s.meta?.data_notes || []

  // /reports/plants and /analytics/plants land here at #plants: scroll there once the panel exists.
  useEffect(() => {
    if (!pack || typeof window === "undefined" || window.location.hash !== "#plants") return
    const timer = window.setTimeout(() => document.getElementById("plants")?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" }), 120)
    return () => window.clearTimeout(timer)
  }, [pack, reduced])

  const refresh = () => {
    void q.refetch()
    void today.refetch()
    void salesAgg.refetch()
    if (jobsReadable) void jobsAgg.refetch()
  }

  // ── Today in one line ─────────────────────────────────────────────────────────────────────────
  const todayStopped: any = (t.production.blocked_rows || [])[0]
  const tPacked = figure(today.data as any, "packed_qty")
  const tValue = figure(today.data as any, "dispatch_value")
  const tPieces = figure(today.data as any, "dispatch_qty")
  const tChallans = figure(today.data as any, "sealed_dispatches")
  const tBooked = figure(today.data as any, "orders_created")
  const tStopped = figure(today.data as any, "blocked_jobs")
  const tLate = figure(today.data as any, "delayed_orders")
  const tPackedBefore = before(today.data as any, "packed_qty")
  const todaySentence = (() => {
    if (!today.data) return null
    const parts: string[] = []
    if (tPacked !== null) parts.push(tPacked > 0 ? `Packed ${qty(tPacked, "pcs")}` : "Nothing packed yet")
    if (tValue !== null) parts.push(tValue > 0 ? `sent ${inrWords(tValue)}${tChallans ? ` in ${qty(tChallans, "challans")}` : ""}` : "nothing dispatched yet")
    if (tStopped) parts.push(`${qty(tStopped, "cards")} stopped${todayStopped ? ` (${todayStopped.job_card_no} at ${stageWords(todayStopped.current_stage)})` : ""}`)
    else if (tStopped === 0) parts.push("no card stopped")
    return parts.length ? `${parts.join("; ")}.` : null
  })()
  const todayDate = new Date(`${period.today}T00:00:00+05:30`)
  const todayWords = todayDate.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" })

  // ── tiles ─────────────────────────────────────────────────────────────────────────────────────
  const dispatchValue = figure(pack, "dispatch_value")
  const dispatchQty = figure(pack, "dispatch_qty")
  const otif = figure(pack, "otif_percent")
  const otifMeasured = Number(s.sales.summary?.otif_measured || 0)
  const lead = figure(pack, "order_to_dispatch_days")
  const packed = figure(pack, "packed_qty")
  const adherence = figure(pack, "adherence_percent")
  const machine = figure(pack, "machine_use_percent")
  const qcPass = figure(pack, "qc_pass_percent")
  const qcChecked = figure(pack, "qc_checked")
  const qcFailed = figure(pack, "qc_failed")
  const stock = figure(pack, "inventory_value")
  const lowStock = figure(pack, "low_stock_items")
  const stopped = figure(pack, "blocked_jobs")
  const noCost = Number(s.inventory.summary?.no_cost_count || 0)
  const salesSeries = s.sales.series || []
  const prodSeries = s.production.series || []
  const meta = (section: string) => s[section as "sales"]?.meta || s.meta
  const info = (key: string, section: string, rowsHref?: string, rowsLabel?: string) => kpiInfo(key, meta(section), rowsHref ? { rowsHref, rowsLabel } : undefined)
  const spark = (values: Array<number | null>, label: string, color: string = CHART.c1) => <Sparkline values={values} color={color} label={label} />
  const aggMeta = { calculated_at: agg?.as_of || (salesAgg.dataUpdatedAt ? new Date(salesAgg.dataUpdatedAt).toISOString() : null) }
  const jobsMeta = { calculated_at: jobs?.as_of || (jobsAgg.dataUpdatedAt ? new Date(jobsAgg.dataUpdatedAt).toISOString() : null) }

  const pdfQuery = `start_date=${period.from}&end_date=${period.to}&granularity=${period.granularity}`
  const actions = (
    <>
      <a href={downloadUrl(`/api/analytics/reports/owner-pack/pdf?download=1&${pdfQuery}`)} className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11" rel="noopener" target="_blank" title="The pack on two A4 pages, as emailed">
        <Download className="h-3.5 w-3.5" aria-hidden="true" />
        PDF
      </a>
      <a href={downloadUrl(`/api/analytics/reports/owner-pack/html?${pdfQuery}`)} className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11" rel="noopener" target="_blank" title="The printable pack (the email body)">
        <FileText className="h-3.5 w-3.5" aria-hidden="true" />
        Printable pack
      </a>
    </>
  )

  return (
    <ReportPage
      title="Owner daily pack"
      purpose="How we are doing this period and today, and what needs a decision: money, orders, the floor, quality and stock. Tap any figure for the rows behind it."
      breadcrumb={embedded ? [{ label: "Home", href: "/landing/owner" }] : [{ label: "Reports", href: "/workspace/reports" }]}
      plant={plantName}
      period={period}
      calculatedAt={s.meta?.calculated_at}
      onRefresh={refresh}
      refreshing={q.isFetching}
      actions={actions}
      testId={embedded ? "owner-desk-pack" : "analytics-owner-pack-page"}
    >
      <HeadlineBand
        title={`Today, ${todayWords} so far`}
        sentence={todaySentence}
        state={partState(today)}
        chips={[
          { label: "Packed", value: tPacked === null ? "—" : num(tPacked), unit: "pcs", detail: tPackedBefore !== null ? `${qty(tPackedBefore, "pcs")} yesterday` : "Boxes packed today", href: `/reports/production?period=today` },
          { label: "Dispatched", value: tValue === null ? "—" : inrWords(tValue), detail: `${qty(tPieces, "pcs")}${tChallans !== null ? ` · ${qty(tChallans, "challans")}` : ""}`, href: "/logistics/dispatch" },
          { label: "Booked", value: tBooked === null ? "—" : num(tBooked), unit: tBooked === 1 ? "order" : "orders", detail: "New orders today", href: "/sales-orders?status=all" },
          { label: "Stopped", value: tStopped === null ? "—" : num(tStopped), unit: tStopped === 1 ? "card" : "cards", tone: tStopped ? "alert" : null, detail: todayStopped ? `${todayStopped.job_card_no} at ${stageWords(todayStopped.current_stage)}` : "Now", href: "/reports/exceptions?kind=stopped" },
          { label: "Late", value: tLate === null ? "—" : num(tLate), unit: tLate === 1 ? "order" : "orders", tone: tLate ? "alert" : null, detail: "Open, past the due date · now", href: "/reports/exceptions?kind=late" },
        ]}
      />

      <Refreshing busy={q.isPlaceholderData}>
        <div className="space-y-3.5">
          <p className="text-[13.5px] leading-6 text-foreground/85" data-testid="owner-period-sentence">
            <b className="font-semibold text-foreground">{period.label} in one line: </b>
            {q.isLoading ? <span className="text-muted-foreground">working it out…</span> : periodSentence(pack, plantName, tag, vs) || <span className="text-muted-foreground">the figures could not be loaded.</span>}
          </p>

          <KpiGroup title="Orders & money" hint={`₹ in lakh and crore; tap for the orders. ${tag} figures compare with ${vs}.`}>
            <KpiRow cols={6} dense>
              <KpiTile testId="kpi-order-book" label="Open order book" scope="now" format="inr" value={agg.open_order_book_value} state={aggState}
                detail={<><b>{num(figure(pack, "open_orders") ?? agg.open_order_count)}</b> open orders · <b>{qty(agg.open_qty, "pcs")}</b></>}
                note={figure(pack, "approval_queue") ? `${num(figure(pack, "approval_queue"))} waiting for approval` : undefined} noteTone="warn"
                info={kpiInfo("open_order_book_value", aggMeta)} href="/sales-orders" />
              <KpiTile testId="kpi-booked" label="Booked to date" scope="now" format="inr" value={agg.booked_value} state={aggState}
                detail={<><b>{num(agg.total_order_count)}</b> orders in all · <b>{num(figure(pack, "orders_created"))}</b> new in {tag}</>}
                info={kpiInfo("booked_value", aggMeta, { how: "Quantity × line rate on every order booked (not cancelled), all orders to date. New orders in the period are counted under it." })}
                href="/sales-orders?status=all" visual={spark(seriesOf(salesSeries, "orders_created"), `Orders booked per ${period.granularity}`, CHART.c2)} />
              <KpiTile testId="kpi-dispatched-value" label="Dispatched value" scope="period" periodTag={tag} format="inr" value={dispatchValue} state={st("dispatch.dispatch_value")}
                detail={<><b>{qty(figure(pack, "sealed_dispatches"), "challans")}</b>{dispatchQty && dispatchValue ? <> · ₹{num(dispatchValue / dispatchQty, 2)}/pc</> : null}</>}
                compare={{ label: vs, previous: before(pack, "dispatch_value") }} info={info("dispatch_qty", "dispatch", "/reports/dispatch", "Dispatch")}
                href={`/reports/dispatch?${pq}`} visual={spark(seriesOf(salesSeries, "dispatch_value"), `Dispatched ₹ per ${period.granularity}`)} />
              <KpiTile testId="kpi-dispatched-qty" label="Dispatched in period" scope="period" periodTag={tag} unit="pcs" value={dispatchQty} state={st("dispatch.dispatch_qty")}
                detail={<><b>{num(figure(pack, "closed_orders"))}</b> orders closed</>} compare={{ label: vs, previous: before(pack, "dispatch_qty") }}
                info={info("dispatch_qty", "dispatch")} href={`/reports/dispatch?${pq}`} visual={spark(seriesOf(salesSeries, "dispatch_qty"), `Dispatched pieces per ${period.granularity}`, CHART.c8)} />
              <KpiTile testId="kpi-otif" label="On time, in full" scope="period" periodTag={tag} format="percent" value={otif} state={st("sales.otif_percent")}
                notMeasured={pack && otif === null ? { reason: s.reasons.otif_percent || `No order with a due date closed in ${tag}` } : null}
                detail={<><b>{num(otifMeasured)}</b> closed orders measured · target {TARGETS.otif}%</>} tone={otif !== null && otif < TARGETS.otif ? "warn" : null}
                compare={{ label: vs, previous: before(pack, "otif_percent") }} info={info("otif_percent", "sales")} href={`/reports/sales?${pq}`} />
              <KpiTile testId="kpi-lead-time" label="Order → last dispatch" scope="period" periodTag={tag} unit="days" digits={1} value={lead} state={st("sales.order_to_dispatch_days")}
                notMeasured={pack && lead === null ? { reason: s.reasons.order_to_dispatch_days || `No order closed in ${tag}` } : null}
                detail="Average days, orders closed in the period" compare={{ label: vs, previous: before(pack, "order_to_dispatch_days"), good: "down" }}
                info={info("order_to_dispatch_days", "sales")} href={`/reports/sales?${pq}`} />
            </KpiRow>
          </KpiGroup>

          <KpiGroup title="Floor" hint="Each stage in its own unit; machine use only from timed runs.">
            <KpiRow cols={6} dense>
              <KpiTile testId="kpi-packed" label="Packed in period" scope="period" periodTag={tag} unit="pcs" value={packed} state={st("production.packed_qty")}
                detail="Boxes packed, plus the packing form on older cards" compare={{ label: vs, previous: before(pack, "packed_qty") }}
                info={info("packed_qty", "production")} href={`/reports/production?${pq}`} visual={spark(seriesOf(prodSeries, "packing_qty"), `Packed pieces per ${period.granularity}`, CHART.c1)} />
              <KpiTile testId="kpi-open-cards" label="Open job cards" scope="now" value={jobs.open_cards} state={jobsState}
                detail={<><b>{num(jobs.due_priority)}</b> due soon · <b>{num(jobs.completed_cards)}</b> completed</>} info={kpiInfo("open_cards", jobsMeta)} href="/production/job-cards" />
              <KpiTile testId="kpi-overdue" label="Overdue job cards" scope="now" value={jobs.due_overdue} state={jobsState} tone={Number(jobs.due_overdue) > 0 ? "alert" : null}
                detail={Number(jobs.due_overdue) > 0 ? "Past their promised date" : "None past the promised date"} info={kpiInfo("due_overdue", jobsMeta)} href="/production/job-cards?due=overdue" />
              <KpiTile testId="kpi-blocked" label="Blocked cards" scope="now" value={stopped} state={st("production.blocked_jobs")} tone={stopped ? "alert" : null}
                detail={stopped ? "On a QC hold, or the stage not started" : "Nothing stopped"} info={info("blocked_jobs", "production")} onOpen={() => setDrawer("stopped")} />
              <KpiTile testId="kpi-adherence" label="Schedule adherence" scope="period" periodTag={tag} format="percent" value={adherence} state={st("production.schedule_adherence_percent")}
                notMeasured={pack && adherence === null ? { reason: s.reasons.adherence_percent || "No planned machine slot finished in this period" } : null}
                detail={<><b>{num(s.production.summary?.planned_slots)}</b> planned slots · target {TARGETS.adherence}%</>} tone={adherence !== null && adherence < TARGETS.adherence ? "warn" : null}
                compare={{ label: vs, previous: before(pack, "adherence_percent") }} info={info("schedule_adherence_percent", "production", `/reports/plan-vs-actual?${pq}`, "Plan vs actual")} href={`/reports/plan-vs-actual?${pq}`} />
              <KpiTile testId="kpi-machine-use" label="Machine use" scope="period" periodTag={tag} format="percent" value={machine} state={st("production.avg_machine_utilization_percent")}
                notMeasured={use.measured === false ? { reason: use.reason || "Floor runs have no start or end time", fix: { href: "/production/entry", label: "Log runs with times" } } : null}
                detail={<><b>{num(s.production.summary?.run_hours, 1)} h</b> of {num(s.production.summary?.available_hours)} h</>}
                compare={use.measured ? { label: vs, previous: before(pack, "machine_use_percent") } : undefined}
                info={info("avg_machine_utilization_percent", "production", `/reports/production?tab=machines&${pq}`, "Machine use per machine")} onOpen={() => setDrawer("machines")} />
            </KpiRow>
          </KpiGroup>

          <KpiGroup title="Quality & stock" hint="QC pass rate against the 95% target; stock in ₹ only, items with no cost named.">
            <KpiRow cols={4} dense>
              <KpiTile testId="kpi-qc-pass" label="QC pass rate" scope="period" periodTag={tag} format="percent" value={qcPass} state={st("quality.pass_rate")}
                notMeasured={pack && qcPass === null ? { reason: s.reasons.qc_pass_percent || `No inspection passed or failed in ${tag}` } : null}
                detail={<><b>{num(qcChecked)}</b> checked · <b>{num(qcFailed)}</b> failed · target {TARGETS.qcPass}%</>} tone={qcPass !== null && qcPass < TARGETS.qcPass ? "warn" : null}
                compare={{ label: vs, previous: before(pack, "qc_pass_percent") }} info={info("pass_rate", "quality")} onOpen={() => setDrawer("quality")}
                visual={spark(passRateSeries(s.quality.series), `Pass rate per ${period.granularity}`, CHART.good)} />
              <KpiTile testId="kpi-qc-holds" label="Open QC holds" scope="now" value={jobs.qc_holds ?? figure(pack, "active_qc_holds")} state={jobsReadable ? jobsState : st("quality.active_holds")}
                tone={Number(jobs.qc_holds ?? figure(pack, "active_qc_holds")) > 0 ? "warn" : null} detail="Job cards stopped for a quality decision" info={kpiInfo("qc_holds", jobsMeta)} href="/quality/results" />
              <KpiTile testId="kpi-stock-value" label="Inventory value" scope="now" format="inr" value={stock} state={st("inventory.total_value")}
                detail={<>Paper <b>{qty(s.inventory.summary?.paper_kg, "kg")}</b> · {qty(s.inventory.summary?.qc_hold_qty, "kg")} waits for QC</>}
                note={noCost ? `${num(noCost)} ${noCost === 1 ? "item has" : "items have"} no cost` : undefined} noteTone="warn" info={info("total_value", "inventory")} onOpen={() => setDrawer("stock")} />
              <KpiTile testId="kpi-low-stock" label="Low-stock materials" scope="now" value={lowStock} state={st("inventory.low_stock_count")} tone={lowStock ? "warn" : null}
                detail={<><b>{num(s.inventory.summary?.low_stock_critical)}</b> critical · usable below the reorder level</>} info={info("low_stock_count", "inventory")} href="/inventory/stock-alerts" />
            </KpiRow>
          </KpiGroup>

          <MissingData notes={notes} />
        </div>
      </Refreshing>

      <OwnerPanels
        pack={pack}
        query={q}
        st={st}
        period={period}
        agg={agg}
        aggState={aggState}
        jobs={jobs}
        jobsState={jobsState}
        allPlants={allPlants}
        plantName={plantName}
        onOpen={setDrawer}
        busy={q.isPlaceholderData}
      />
      <OwnerDrawer which={drawer} onClose={closeDrawer} pack={pack} tag={tag} />
    </ReportPage>
  )
}
