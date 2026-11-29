"use client"

// Purchase planner (R2, plan 29 Nov 2026 step 2; replaces the RM inward calendar as the purchase start page).
// Left: open POs with their balances. Centre: a Week | Month calendar of dated PO chips and red shortage chips.
// Right: what each grade needs over the next 30 days, what is in stock, in QC and coming, from when it is
// short, and the cheapest open PO that carries it. Booking a delivery opens the New delivery drawer.
// The propose-and-approve flow stays on the RM inward calendar (/purchase/scheduler/calendar); old links to
// it (?review=1, ?view=week|month|list) are sent there.

import Link from "next/link"
import { Suspense, useEffect, useMemo, useState } from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { AlertTriangle, CalendarDays, CalendarRange, ChevronLeft, ChevronRight, FileSpreadsheet, Info, PackageCheck, Plus, Rows3, Search } from "lucide-react"

import { NewDeliveryDrawer, type DeliveryPreset } from "@/components/procurement/open-orders/delivery-drawer"
import { CallOffMeter, OpenOrderStatusPill, kg, longDate, rateKg, roundUpKg, useOpenOrderRoles } from "@/components/procurement/open-orders/parts"
import { PlannerCalendar, PlannerLegend, type CalendarMode } from "@/components/procurement/open-orders/planner-calendar"
import { MessageBar, ProcurementShell, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { Segmented } from "@/components/procurement/rm-calendar/atoms"
import type { Notice, Vendor } from "@/components/procurement/rm-calendar/detail-sheet"
import { ExcelSheet } from "@/components/procurement/rm-calendar/excel"
import { addDays, dayLabel, monthLabel, shortDate, weekStart } from "@/components/procurement/rm-calendar/format"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { useVendors } from "@/hooks/use-master-data"
import { usePlanner, useRescheduleDated } from "@/hooks/use-open-orders"
import type { OpenOrderSummary, PlannerData, PlannerDelivery, PlannerGrade, PlannerShortage } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { businessDate } from "@/lib/business-date"
import { cn } from "@/lib/utils"

type Candidate = { id: string; open_po_no: string; supplier_name: string; rate?: number | null; balance_kg?: number | null }
type DrawerState = { preset: DeliveryPreset | null; candidates: Candidate[] } | null

const monthEnd = (day: string) => addDays(`${addDays(`${day.slice(0, 7)}-28`, 4).slice(0, 7)}-01`, -1)

export default function PurchasePlannerPage() {
  return <Suspense fallback={<LoadingState label="Opening the purchase planner…" />}><PurchasePlanner /></Suspense>
}

function PurchasePlanner() {
  const params = useSearchParams(), router = useRouter()
  // Old RM inward calendar links (approvals inbox, reports) open the calendar, which moved.
  const legacy = params.has("review") || ["list", "week", "month"].includes(params.get("view") || "")
  useEffect(() => {
    if (legacy) router.replace(`/purchase/scheduler/calendar?${params.toString()}`)
  }, [legacy, params, router])
  if (legacy) return <LoadingState label="Opening the RM inward calendar…" />
  return <PlannerBody />
}

function PlannerBody() {
  const params = useSearchParams(), router = useRouter(), pathname = usePathname()
  const roles = useOpenOrderRoles()
  const today = businessDate()
  const mode: CalendarMode = params.get("mode") === "month" ? "month" : "week"
  const weeks = [4, 8, 12].includes(Number(params.get("weeks"))) ? Number(params.get("weeks")) : 8
  const anchor = /^\d{4}-\d{2}-\d{2}$/.test(params.get("from") || "") ? params.get("from")! : today
  const setParams = (values: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString())
    Object.entries(values).forEach(([key, value]) => (value ? next.set(key, value) : next.delete(key)))
    router.replace(`${pathname}${next.toString() ? `?${next}` : ""}`, { scroll: false })
  }
  const range = useMemo(() => {
    // Week: a rolling 7 days from the anchor (today by default), so a Sunday opens on the days ahead, not a past week.
    if (mode === "week") return { start: anchor, end: addDays(anchor, 6), month: anchor.slice(0, 7) }
    const first = `${anchor.slice(0, 7)}-01`
    return { start: weekStart(first), end: addDays(weekStart(monthEnd(first)), 6), month: anchor.slice(0, 7) }
  }, [mode, anchor])
  const step = (direction: number) => {
    const next = mode === "week" ? addDays(anchor, direction * 7) : `${addDays(`${anchor.slice(0, 7)}-15`, direction * 30).slice(0, 7)}-01`
    setParams({ from: next })
  }

  const planner = usePlanner({ start: range.start, end: range.end, weeks })
  const data = planner.data
  const vendorsQuery = useVendors()
  const vendors: Vendor[] = useMemo(() => (Array.isArray(vendorsQuery.data) ? vendorsQuery.data : []), [vendorsQuery.data])
  const [notice, setNotice] = useState<Notice | null>(null)
  const [drawer, setDrawer] = useState<DrawerState>(null)
  const [chip, setChip] = useState<PlannerDelivery | null>(null)
  const [move, setMove] = useState<{ delivery: PlannerDelivery; day: string } | null>(null)
  const [excelOpen, setExcelOpen] = useState(false)
  const [search, setSearch] = useState("")
  const needle = search.trim().toLowerCase()
  const match = (code: string, name: string) => !needle || `${code} ${name}`.toLowerCase().includes(needle)

  const grades = useMemo(() => (data?.grades || []).filter((row) => match(row.item_code, row.item_name)), [data, needle]) // eslint-disable-line react-hooks/exhaustive-deps
  const shortages = useMemo(() => (data?.shortages || []).filter((row) => match(row.item_code, row.item_name)), [data, needle]) // eslint-disable-line react-hooks/exhaustive-deps
  const deliveries = useMemo(() => (data?.deliveries || []).filter((row) => !needle || row.lines.some((line) => match(line.item_code, line.item_name)) || row.po_no.toLowerCase().includes(needle) || row.supplier_name.toLowerCase().includes(needle)), [data, needle]) // eslint-disable-line react-hooks/exhaustive-deps
  const openOrders = useMemo(() => (data?.open_orders || []).filter((row) => !needle || row.open_po_no.toLowerCase().includes(needle) || row.supplier_name.toLowerCase().includes(needle) || row.grades.some((code) => code.toLowerCase().includes(needle))), [data, needle]) // eslint-disable-line react-hooks/exhaustive-deps
  const bookable = useMemo(() => (data?.open_orders || []).filter((row) => row.can_call_off), [data])
  const gradeById = useMemo(() => Object.fromEntries((data?.grades || []).map((row) => [row.item_id, row])), [data])

  const carriersOf = (itemId: string): Candidate[] => (gradeById[itemId]?.carriers || []).map((row) => ({ id: row.open_order_id, open_po_no: row.open_order_no, supplier_name: row.supplier_name, rate: row.rate, balance_kg: row.available_kg ?? row.line_balance_kg ?? row.balance_kg }))
  const allCandidates: Candidate[] = bookable.map((row) => ({ id: row.id, open_po_no: row.open_po_no, supplier_name: row.supplier_name, balance_kg: row.balance_kg }))
  const oneOff = (grade?: PlannerGrade | null) => setNotice({ tone: "info", text: `No active open PO carries ${grade ? `${grade.item_code} · ${grade.item_name}` : "this grade"}. Make a one-off PO, or propose an arrival on the RM inward calendar for the Owner to approve.`, href: "/purchase/new", linkText: "Create a one-off PO" })
  const bookGrade = (itemId: string, qtyKg: number | null, date: string | null) => {
    const candidates = carriersOf(itemId)
    if (!candidates.length) { oneOff(gradeById[itemId]); return }
    setDrawer({ preset: { itemId, qtyKg, date: date && date >= today ? date : today }, candidates })
  }
  const bookDay = (day: string) => {
    if (!allCandidates.length) { setNotice({ tone: "info", text: "No active open PO yet. Raise one first, or make a one-off PO.", href: "/purchase/open-orders/new", linkText: "New open PO" }); return }
    setDrawer({ preset: { date: day }, candidates: allCandidates })
  }
  const onShortage = (row: PlannerShortage, day?: string) => bookGrade(row.item_id, roundUpKg(row.qty_kg), day || row.date)

  const canBook = roles.canCallOff
  return (
    <ProcurementShell eyebrow="Purchasing" title="Purchase planner"
      description="Open POs, what each grade needs and the deliveries booked, in one place. Click a day or drop a red shortage on a day to book a dated PO from an open PO."
      actions={<>
        <button type="button" className={secondaryButton} onClick={() => setExcelOpen(true)} disabled={!data?.calendar}><FileSpreadsheet className="h-4 w-4" aria-hidden="true" />Excel</button>
        <Link href="/purchase/scheduler/calendar" className={secondaryButton} data-testid="planner-rm-calendar"><CalendarRange className="h-4 w-4" aria-hidden="true" />RM inward calendar · propose and approve</Link>
        {roles.canCreate ? <Link href="/purchase/open-orders/new" className={primaryButton}><Plus className="h-4 w-4" aria-hidden="true" />New open PO</Link> : null}
      </>}>
      {notice ? (
        <MessageBar tone={notice.tone}>
          <span>{notice.text}</span>
          {notice.href ? <Link data-no-mirror href={notice.href} className="ml-2 inline-flex min-h-[28px] items-center font-semibold underline underline-offset-2">{notice.linkText || "Open"}</Link> : null}
          <button data-no-mirror type="button" className="ml-3 inline-flex min-h-[28px] items-center text-[12px] underline underline-offset-2 opacity-80" onClick={() => setNotice(null)}>Dismiss</button>
        </MessageBar>
      ) : null}

      <section className="erp-panel flex min-w-0 flex-wrap items-center gap-2 rounded-xl p-3 sm:p-4" aria-label="Planner controls">
        <Segmented fill label="Calendar" value={mode} onChange={(value) => setParams({ mode: value === "week" ? null : value })}
          options={[{ id: "week", label: <><Rows3 className="h-4 w-4" aria-hidden="true" />Week</> }, { id: "month", label: <><CalendarDays className="h-4 w-4" aria-hidden="true" />Month</> }]} />
        <div className="flex items-center gap-1.5">
          <button type="button" className={cn(secondaryButton, "w-9 px-0 max-sm:w-11")} onClick={() => step(-1)} aria-label={mode === "week" ? "Previous 7 days" : "Previous month"}><ChevronLeft className="h-4 w-4" aria-hidden="true" /></button>
          <button type="button" className={cn(secondaryButton, "w-9 px-0 max-sm:w-11")} onClick={() => step(1)} aria-label={mode === "week" ? "Next 7 days" : "Next month"}><ChevronRight className="h-4 w-4" aria-hidden="true" /></button>
          <p className="ml-1 text-[13.5px] font-semibold text-foreground">{mode === "week" ? `${shortDate(range.start)} – ${longDate(range.end)}` : monthLabel(`${range.month}-01`)}</p>
          {(mode === "week" ? today !== range.start : today.slice(0, 7) !== range.month) ? <button type="button" className={cn(secondaryButton, "max-sm:h-11")} onClick={() => setParams({ from: null })}>Today</button> : null}
        </div>
        <Segmented label="Need window" value={String(weeks)} onChange={(value) => setParams({ weeks: value === "8" ? null : value })}
          options={[{ id: "4", label: "4 wk" }, { id: "8", label: "8 wk" }, { id: "12", label: "12 wk" }]} className="max-sm:hidden" />
        <label className="relative ml-auto w-full min-w-0 sm:w-60">
          <span className="sr-only">Filter by grade</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <input type="search" className={cn(fieldClass, "pl-9 max-sm:h-11")} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Grade, vendor or PO" aria-label="Filter by grade, vendor or PO" />
        </label>
      </section>

      {planner.isLoading ? <LoadingState label="Working out need, stock, open POs and deliveries…" /> : null}
      {planner.isError ? <ErrorState title="The purchase planner could not be loaded" message={apiErrorText(planner.error)} onRetry={() => planner.refetch()} /> : null}

      {/* Three columns only from 2xl: at 1366 px the week grid had ~450 px and hid Sat / Sun behind a scroll. */}
      {data ? (
        <div className="grid min-w-0 gap-4 lg:grid-cols-[260px_minmax(0,1fr)] 2xl:grid-cols-[260px_minmax(0,1fr)_310px]">
          {/* Phone: need first, then the calendar as a day list, then open POs. */}
          <aside className="order-3 min-w-0 space-y-2 lg:order-1" aria-label="Open POs">
            <OpenOrdersPane rows={openOrders} canCreate={roles.canCreate} />
          </aside>
          <section className="erp-panel order-2 min-w-0 space-y-3 rounded-xl p-3 sm:p-4" aria-label="Deliveries">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[15px] font-semibold tracking-tight text-foreground">Deliveries</h2>
              {canBook ? <button type="button" className={secondaryButton} onClick={() => bookDay(today)}><Plus className="h-4 w-4" aria-hidden="true" />New delivery</button> : null}
            </div>
            <PlannerCalendar mode={mode} start={range.start} end={range.end} today={data.today || today} month={range.month} deliveries={deliveries} shortages={shortages}
              onDay={(day) => (canBook ? bookDay(day) : setNotice({ tone: "info", text: "Booking deliveries is for the Planner, Store, plant head and Owner." }))}
              onDelivery={setChip}
              onShortage={(row, day) => (canBook ? onShortage(row, day) : setNotice({ tone: "info", text: `${row.item_code} is short ${kg(row.qty_kg)} from ${shortDate(row.date)}. The purchase desk books it.` }))}
              onMoveDelivery={(delivery, day) => setMove({ delivery, day })}
              onDropShortage={(row, day) => (canBook ? onShortage(row, day) : undefined)}
              onOpenWeek={(day) => setParams({ mode: null, from: day })} />
            <details className="group rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2">
              <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 text-[12.5px] font-semibold text-muted-foreground sm:min-h-8">
                <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />What the chips mean<span className="ml-auto text-[11.5px] font-normal underline underline-offset-2">Explain</span>
              </summary>
              <PlannerLegend />
              <p className="mt-2 text-[12px] leading-5 text-muted-foreground">A red chip sits on the day a grade first runs short. Click it or drop it on a day to book a delivery from an open PO that carries the grade; the kg are filled from the shortage. A coloured chip is a dated PO: drag it to another day to move a delivery that has not arrived (you say why; the PO is revised). Click any chip for its details.</p>
            </details>
          </section>
          <aside className="order-1 min-w-0 lg:order-3 lg:col-span-2 2xl:col-span-1" aria-label="Need over the next 30 days">
            <NeedPane data={data} grades={grades} canBook={canBook} onSchedule={(grade) => bookGrade(grade.item_id, grade.short_qty ? roundUpKg(grade.short_qty) : null, grade.short_from)} />
          </aside>
        </div>
      ) : null}

      {canBook ? (
        <NewDeliveryDrawer open={Boolean(drawer)} onOpenChange={(open) => { if (!open) setDrawer(null) }} candidates={drawer?.candidates} preset={drawer?.preset || null}
          onDone={(next) => { setNotice(next); setDrawer(null) }} />
      ) : null}
      <DeliverySheet delivery={chip} onOpenChange={(open) => { if (!open) setChip(null) }} canMove={roles.canReschedule} today={data?.today || today}
        onMove={(delivery, day) => { setChip(null); setMove({ delivery, day }) }} />
      <MoveSheet move={move} onClose={() => setMove(null)} canMove={roles.canReschedule} onDone={setNotice} today={data?.today || today} />
      {data?.calendar ? (
        <ExcelSheet open={excelOpen} onOpenChange={setExcelOpen} data={data.calendar} materials={data.calendar.materials} classLabel="All"
          canImport={canBook} vendors={vendors} onDone={setNotice} openOrders={data.excel?.open_orders || []} />
      ) : null}
    </ProcurementShell>
  )
}

function OpenOrdersPane({ rows, canCreate }: { rows: OpenOrderSummary[]; canCreate: boolean }) {
  return (
    <div className="erp-panel space-y-2 rounded-xl p-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold tracking-tight text-foreground">Open POs</h2>
        <Link href="/purchase/open-orders" className="text-[12.5px] font-semibold text-signal-teal-ink underline underline-offset-2 max-sm:inline-flex max-sm:min-h-11 max-sm:items-center">All</Link>
      </div>
      {rows.length ? (
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.id}>
              <Link href={`/purchase/open-orders/${row.id}`} className="block rounded-lg border border-border bg-card p-2.5 hover:bg-muted/60">
                <div className="flex items-start justify-between gap-2">
                  <p className="min-w-0 text-[13px] font-semibold text-foreground"><span className="font-bold">{row.open_po_no}</span> · <span className="break-words">{row.supplier_name}</span></p>
                </div>
                <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
                  <span>{row.line_count} grade{row.line_count === 1 ? "" : "s"} · {row.valid_till ? `valid to ${shortDate(row.valid_till)}` : "no end date"}</span>
                  {row.status !== "ACTIVE" || row.expired ? <OpenOrderStatusPill order={row} className="px-1.5 py-0 text-[11px]" /> : null}
                </p>
                <CallOffMeter className="mt-1.5" total={row.total_qty_kg} calledOff={row.called_off_kg} received={row.received_kg} pending={row.pending_kg} balance={row.balance_kg} />
              </Link>
            </li>
          ))}
        </ul>
      ) : <p className="rounded-lg border border-dashed border-border px-3 py-4 text-center text-[12.5px] text-muted-foreground">No active open PO. Raise one to book dated deliveries from it.</p>}
      {canCreate ? <Link href="/purchase/open-orders/new" className={cn(secondaryButton, "w-full justify-center")}><Plus className="h-4 w-4" aria-hidden="true" />New open PO</Link> : null}
    </div>
  )
}

function NeedPane({ data, grades, canBook, onSchedule }: { data: PlannerData; grades: PlannerGrade[]; canBook: boolean; onSchedule: (grade: PlannerGrade) => void }) {
  const widthNotes = Array.from(new Set(grades.map((row) => row.width_note).filter(Boolean)))
  return (
    <div className="erp-panel space-y-2 rounded-xl p-3">
      <div>
        <h2 className="text-[15px] font-semibold tracking-tight text-foreground">Need · next 30 days</h2>
        <p className="text-[12px] text-muted-foreground">From open orders, call-offs, approved specs and open job cards. Short grades first.</p>
      </div>
      {data.spec_note ? <p className="flex items-start gap-1.5 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-2.5 py-2 text-[12.5px] font-medium text-signal-amber-ink"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />{data.spec_note.text}</p> : null}
      {grades.length ? (
        <ul className="space-y-2 lg:grid lg:grid-cols-2 lg:gap-2 lg:space-y-0 2xl:block 2xl:space-y-2">
          {grades.map((grade) => {
            const short = grade.short_from && Number(grade.short_qty || 0) > 0
            return (
              <li key={grade.item_id} className={cn("rounded-lg border bg-card p-2.5", short ? "border-signal-rose-line" : "border-border")} data-testid="planner-grade">
                <p className="text-[13px] font-semibold text-foreground">{grade.item_code} · {grade.item_name}</p>
                <p className="mt-0.5 text-[12px] tabular-nums text-muted-foreground">need {kg(grade.need_30)} · in stock {kg(grade.stock_now)}{grade.qc_pending > 0 ? ` · QC pending ${kg(grade.qc_pending)}` : ""} · coming {kg(grade.coming_30)}</p>
                {short ? (
                  <p className="mt-1 inline-flex items-center gap-1 rounded-md bg-signal-rose-soft px-1.5 py-0.5 text-[12px] font-semibold text-signal-rose-ink"><AlertTriangle className="h-3 w-3" aria-hidden="true" />Short {kg(grade.short_qty)} from {shortDate(grade.short_from)}</p>
                ) : <p className="mt-1 inline-flex items-center gap-1 text-[12px] font-medium text-signal-emerald-ink"><PackageCheck className="h-3 w-3" aria-hidden="true" />Covered for 30 days</p>}
                {grade.cheapest ? (
                  <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2">
                    <p className="min-w-0 text-[12px] text-muted-foreground">
                      {/* Only open POs with kg left for the grade are offered; a missing rate reads as words, not "@ Rate not agreed". */}
                      {grade.cheapest.rate !== null && grade.cheapest.rate !== undefined
                        ? <>Cheapest open PO: <span className="font-semibold text-foreground">{grade.cheapest.open_order_no}</span> at {rateKg(grade.cheapest.rate)}</>
                        : <>Open PO <span className="font-semibold text-foreground">{grade.cheapest.open_order_no}</span> carries it (rate not agreed yet)</>}
                      {" · "}{kg(grade.cheapest.available_kg ?? grade.cheapest.line_balance_kg ?? grade.cheapest.balance_kg)} left
                      {grade.carriers.length > 1 ? ` · ${grade.carriers.length} carry it` : ""}
                    </p>
                    {canBook ? <button type="button" className={cn(short ? primaryButton : secondaryButton, "!h-8 max-sm:!h-11")} onClick={() => onSchedule(grade)}>Schedule</button> : null}
                  </div>
                ) : short ? (
                  <p className="mt-1.5 text-[12px] text-muted-foreground">
                    No open PO has kg left for this grade → one-off PO.{" "}
                    <Link href="/purchase/new" className="font-semibold text-signal-teal-ink underline underline-offset-2">New PO</Link>{" · "}
                    <Link href="/purchase/scheduler/calendar" className="font-semibold text-signal-teal-ink underline underline-offset-2">RM inward calendar</Link>
                  </p>
                ) : <p className="mt-1.5 text-[12px] text-muted-foreground">No open PO has kg left for this grade.</p>}
              </li>
            )
          })}
        </ul>
      ) : <EmptyQueryState title="Nothing to plan" message="No grade needs anything in the next 30 days, or none matches the filter." />}
      {widthNotes.map((note) => <p key={note} className="text-[12px] text-muted-foreground">{note}</p>)}
    </div>
  )
}

function DeliverySheet({ delivery, onOpenChange, canMove, today, onMove }: { delivery: PlannerDelivery | null; onOpenChange: (open: boolean) => void; canMove: boolean; today: string; onMove: (delivery: PlannerDelivery, day: string) => void }) {
  const [day, setDay] = useState("")
  useEffect(() => { if (delivery) setDay(delivery.date < today ? today : delivery.date) }, [delivery, today])
  return (
    <Sheet open={Boolean(delivery)} onOpenChange={onOpenChange} title={delivery?.po_no || ""} eyebrow={delivery?.open_order_no ? `Against open PO ${delivery.open_order_no}` : "Purchase order"}
      description={delivery ? `${delivery.supplier_name} · ${dayLabel(delivery.date)} · ${delivery.status_label}${delivery.unscheduled ? " · unscheduled" : ""}` : undefined}>
      {delivery ? (
        <div className="space-y-4">
          <dl className="grid grid-cols-3 gap-2 text-[12.5px]">
            <div><dt className="text-muted-foreground">Ordered</dt><dd className="font-semibold tabular-nums">{kg(delivery.qty_kg)}</dd></div>
            <div><dt className="text-muted-foreground">Received</dt><dd className="font-semibold tabular-nums">{kg(delivery.received_kg)}</dd></div>
            <div><dt className="text-muted-foreground">Still to come</dt><dd className="font-semibold tabular-nums">{kg(delivery.open_kg)}</dd></div>
          </dl>
          <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card text-[13px]">
            {delivery.lines.map((line) => <li key={line.schedule_id || line.item_id} className="flex items-center justify-between gap-3 px-3 py-2"><span className="min-w-0 truncate">{line.item_code} · {line.item_name}</span><span className="shrink-0 tabular-nums">{kg(line.qty_kg)}{line.open_kg !== line.qty_kg ? ` · ${kg(line.open_kg)} open` : ""}</span></li>)}
          </ul>
          <div className="flex flex-wrap gap-2">
            <Link href={`/purchase/${delivery.po_id}`} className={secondaryButton}>Open {delivery.po_no}</Link>
            {delivery.open_order_id ? <Link href={`/purchase/open-orders/${delivery.open_order_id}`} className={secondaryButton}>Open {delivery.open_order_no}</Link> : null}
          </div>
          {delivery.movable && canMove ? (
            <div className="space-y-2 rounded-xl border border-border bg-[hsl(var(--surface-2))] p-3">
              <p className="text-[13px] font-semibold text-foreground">Move this delivery</p>
              <div className="flex flex-wrap items-end gap-2">
                <label className="min-w-[160px] flex-1 space-y-1"><span className="block text-[12.5px] font-medium">New date</span>
                  <input type="date" className={cn(fieldClass, "max-sm:h-11")} min={today} value={day} onChange={(event) => setDay(event.target.value)} /></label>
                <button type="button" className={secondaryButton} disabled={!day || day === delivery.date} onClick={() => onMove(delivery, day)}>Move…</button>
              </div>
              <p className="text-[12px] text-muted-foreground">Or drag the chip to another day. You pick why; the PO gets a new revision with the new date.</p>
            </div>
          ) : !delivery.movable ? <p className="text-[12.5px] text-muted-foreground">This delivery is received or closed, so it cannot be moved.</p> : null}
        </div>
      ) : null}
    </Sheet>
  )
}

function MoveSheet({ move, onClose, canMove, onDone, today }: { move: { delivery: PlannerDelivery; day: string } | null; onClose: () => void; canMove: boolean; onDone: (notice: Notice) => void; today: string }) {
  const reason = useReasonChoice("SUPPLIER_SCHEDULE", undefined, { enabled: Boolean(move) })
  const reschedule = useRescheduleDated()
  const [error, setError] = useState("")
  const resetReason = reason.reset
  useEffect(() => { if (move) { resetReason(); setError("") } }, [move, resetReason])
  async function confirm() {
    if (!move || !reason.validate()) return
    try {
      const po = await reschedule.mutateAsync({ poId: move.delivery.po_id, expected_version: move.delivery.po_version, delivery_date: move.day, reason_code: reason.value.code, ...(reason.value.note.trim() ? { reason_note: reason.value.note.trim() } : {}) })
      const sent = ["sent", "confirmed", "partly_received", "overdue"].includes(move.delivery.status)
      onDone({ tone: "success", text: `${po.po_no || move.delivery.po_no} moved to ${dayLabel(move.day)}.${sent ? " The PO has a new revision; send it to the vendor again." : ""}`, href: `/purchase/${move.delivery.po_id}`, linkText: `Open ${move.delivery.po_no}` })
      onClose()
    } catch (failure) { setError(apiErrorText(failure)) }
  }
  return (
    <Sheet open={Boolean(move)} onOpenChange={(open) => { if (!open) onClose() }} title="Move this delivery?" eyebrow={move ? `${move.delivery.po_no} · ${move.delivery.supplier_name}` : undefined}
      description={move ? `From ${dayLabel(move.delivery.date)} to ${dayLabel(move.day)}. The PO is revised with the new date and the reason is kept.` : undefined}
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={onClose}>Keep the date</button><button type="button" className={primaryButton} disabled={!canMove || reschedule.isPending || (move ? move.day < today : true)} onClick={confirm}>{reschedule.isPending ? "Moving…" : "Move delivery"}</button></div>}>
      <div className="space-y-3">
        {!canMove ? <MessageBar tone="info">Moving deliveries is for the purchase desk (Planner, Store, plant head, Owner).</MessageBar> : null}
        <ReasonPicker category="SUPPLIER_SCHEDULE" label="Why it moves" value={reason.value} onChange={reason.setValue} showErrors={reason.touched} compact testIdPrefix="planner:move" />
        {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      </div>
    </Sheet>
  )
}
