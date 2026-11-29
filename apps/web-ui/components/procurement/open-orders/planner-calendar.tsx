"use client"

// The centre pane of the purchase planner: dated PO chips (number, kg, vendor, status in words) and red
// shortage chips on their day, as a Week or Month grid on a computer and a day list on a phone. Click a day
// to book a delivery; drop a shortage on a day to book it there; drag a movable PO chip to another day to
// move it (the page asks why). Every drag has a click path too, for phones and keyboards.

import { useMemo, useRef, useState, type DragEvent } from "react"
import { AlarmClock, AlertTriangle, BadgeCheck, CalendarCheck2, CircleDashed, Clock3, PackageCheck, Plus, Send, Truck } from "lucide-react"

import { addDays, dayLabel, shortDate, weekday } from "@/components/procurement/rm-calendar/format"
import type { PlannerDelivery, PlannerShortage } from "@/lib/api-open-orders"
import { cn } from "@/lib/utils"

import { kg } from "./parts"

export type CalendarMode = "week" | "month"

const DELIVERY_TYPE = "application/x-planner-delivery"
const SHORTAGE_TYPE = "application/x-planner-shortage"

const STATUS_STYLE: Record<PlannerDelivery["status"], { className: string; icon: typeof Truck }> = {
  draft: { className: "border-dashed border-foreground/30 bg-card text-foreground/80", icon: CircleDashed },
  waiting: { className: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink", icon: Clock3 },
  approved: { className: "border-signal-violet-line bg-signal-violet-soft text-signal-violet-ink", icon: BadgeCheck },
  sent: { className: "border-signal-blue-line bg-signal-blue-soft text-signal-blue-ink", icon: Send },
  confirmed: { className: "border-signal-indigo-line bg-signal-indigo-soft text-signal-indigo-ink", icon: CalendarCheck2 },
  partly_received: { className: "border-signal-teal-line bg-signal-teal-soft text-signal-teal-ink", icon: Truck },
  received: { className: "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink", icon: PackageCheck },
  overdue: { className: "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink", icon: AlarmClock },
}

export const PLANNER_LEGEND: Array<{ status: PlannerDelivery["status"]; label: string }> = [
  { status: "draft", label: "Draft" }, { status: "waiting", label: "Waiting for the Owner" }, { status: "approved", label: "Approved" }, { status: "sent", label: "Sent" },
  { status: "confirmed", label: "Confirmed" }, { status: "partly_received", label: "Partly received" }, { status: "received", label: "Received" }, { status: "overdue", label: "Overdue" },
]

export function DeliveryChip({ delivery, dense = false, onOpen, onDragStart }: { delivery: PlannerDelivery; dense?: boolean; onOpen: (delivery: PlannerDelivery) => void; onDragStart?: (event: DragEvent<HTMLButtonElement>) => void }) {
  const style = STATUS_STYLE[delivery.status] || STATUS_STYLE.approved
  const Icon = style.icon
  const amount = delivery.status === "received" ? delivery.received_kg : delivery.received_kg > 0 ? delivery.open_kg : delivery.qty_kg
  const label = `${delivery.po_no}, ${kg(amount)}${delivery.received_kg > 0 && delivery.status !== "received" ? " still to come" : ""}, ${delivery.supplier_name}, ${delivery.status_label}${delivery.unscheduled ? ", unscheduled" : ""}${delivery.movable ? ". Drag to another day to move it." : ""}`
  return (
    <button type="button" draggable={delivery.movable} onDragStart={onDragStart} onClick={(event) => { event.stopPropagation(); onOpen(delivery) }}
      title={label} aria-label={label} data-testid="planner-delivery-chip"
      className={cn("block w-full min-w-0 rounded-md border px-1.5 py-1 text-left text-[11.5px] leading-4 max-sm:min-h-11 max-sm:py-1.5", style.className, delivery.movable && "cursor-grab active:cursor-grabbing")}>
      <span className="flex min-w-0 items-center gap-1 font-semibold">
        <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span className="truncate">{delivery.po_no}</span>
        {dense ? <span className="ml-auto shrink-0 tabular-nums">{kg(amount).replace(" kg", "")}</span> : null}
      </span>
      {/* The kg goes on the second line so a day cell (about 95 px at 1366) still shows the whole PO no. */}
      {dense ? null : <span className="block truncate font-medium opacity-90"><span className="tabular-nums">{kg(amount)}</span> · {delivery.supplier_name} · {delivery.status_label}</span>}
    </button>
  )
}

export function ShortageChip({ shortage, dense = false, onOpen, onDragStart }: { shortage: PlannerShortage; dense?: boolean; onOpen: (shortage: PlannerShortage) => void; onDragStart?: (event: DragEvent<HTMLButtonElement>) => void }) {
  const what = shortage.kind === "BELOW_MIN" ? "below minimum" : "short"
  const label = `${shortage.item_code} ${shortage.item_name} ${what} ${kg(shortage.qty_kg)} from ${shortDate(shortage.date)}. ${shortage.carried_by ? `${shortage.carried_by} open PO${shortage.carried_by === 1 ? "" : "s"} carry it. Drag onto a day, or click, to book a delivery.` : "No open PO carries it."}`
  return (
    <button type="button" draggable onDragStart={onDragStart} onClick={(event) => { event.stopPropagation(); onOpen(shortage) }} title={label} aria-label={label} data-testid="planner-shortage-chip"
      className={cn("block w-full min-w-0 cursor-grab rounded-md border-2 border-signal-rose-line bg-signal-rose-soft px-1.5 py-1 text-left text-[11.5px] font-semibold leading-4 text-signal-rose-ink active:cursor-grabbing max-sm:min-h-11 max-sm:py-1.5", shortage.kind === "BELOW_MIN" && "border-dashed")}>
      <span className="flex min-w-0 items-center gap-1">
        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span className="truncate">{shortage.item_code} {what}</span>
        <span className="ml-auto shrink-0 tabular-nums">{kg(shortage.qty_kg).replace(" kg", dense ? "" : " kg")}</span>
      </span>
      {dense ? null : <span className="block truncate font-medium opacity-90">{shortage.carried_by ? "Book from an open PO" : "No open PO · one-off PO"}</span>}
    </button>
  )
}

/** Days of the range: 7 days from the week's first day, or the month's weeks (Mon–Sun). */
export function rangeDays(start: string, end: string): string[] {
  const out: string[] = []
  for (let day = start; day <= end; day = addDays(day, 1)) out.push(day)
  return out
}

export function PlannerCalendar({ mode, start, end, today, month, deliveries, shortages, onDay, onDelivery, onShortage, onMoveDelivery, onDropShortage, onOpenWeek }: {
  mode: CalendarMode
  start: string
  end: string
  today: string
  /** "2026-12": days outside it are dimmed in the month grid. */
  month: string
  deliveries: PlannerDelivery[]
  shortages: PlannerShortage[]
  onDay: (day: string) => void
  onDelivery: (delivery: PlannerDelivery) => void
  onShortage: (shortage: PlannerShortage, day?: string) => void
  onMoveDelivery: (delivery: PlannerDelivery, day: string) => void
  onDropShortage: (shortage: PlannerShortage, day: string) => void
  /** Month grid: "+3 more" opens that day's week. */
  onOpenWeek?: (day: string) => void
}) {
  const days = useMemo(() => rangeDays(start, end), [start, end])
  const byDay = useMemo(() => {
    const map: Record<string, { deliveries: PlannerDelivery[]; shortages: PlannerShortage[] }> = {}
    for (const day of days) map[day] = { deliveries: [], shortages: [] }
    for (const row of deliveries) if (map[row.date]) map[row.date].deliveries.push(row)
    for (const row of shortages) if (map[row.date]) map[row.date].shortages.push(row)
    return map
  }, [days, deliveries, shortages])
  const dragging = useRef<{ kind: "delivery"; row: PlannerDelivery } | { kind: "shortage"; row: PlannerShortage } | null>(null)
  const [target, setTarget] = useState<string | null>(null)

  const dragDelivery = (row: PlannerDelivery) => (event: DragEvent<HTMLButtonElement>) => {
    dragging.current = { kind: "delivery", row }
    event.dataTransfer.setData(DELIVERY_TYPE, row.key)
    event.dataTransfer.effectAllowed = "move"
  }
  const dragShortage = (row: PlannerShortage) => (event: DragEvent<HTMLButtonElement>) => {
    dragging.current = { kind: "shortage", row }
    event.dataTransfer.setData(SHORTAGE_TYPE, `${row.item_id}:${row.date}`)
    event.dataTransfer.effectAllowed = "copy"
  }
  const dropProps = (day: string) => ({
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (!dragging.current) return
      if (day < today) return
      event.preventDefault()
      event.dataTransfer.dropEffect = dragging.current.kind === "delivery" ? "move" : "copy"
      if (target !== day) setTarget(day)
    },
    onDragLeave: () => setTarget((current) => (current === day ? null : current)),
    onDrop: (event: DragEvent<HTMLElement>) => {
      event.preventDefault()
      const drag = dragging.current
      dragging.current = null
      setTarget(null)
      if (!drag || day < today) return
      if (drag.kind === "delivery") { if (drag.row.date !== day) onMoveDelivery(drag.row, day) }
      else onDropShortage(drag.row, day)
    },
  })

  const dense = mode === "month"
  const limit = dense ? 3 : 8
  const cell = (day: string) => {
    const entry = byDay[day] || { deliveries: [], shortages: [] }
    const past = day < today
    const outside = mode === "month" && day.slice(0, 7) !== month
    const items = [
      ...entry.shortages.map((row) => <ShortageChip key={`s:${row.item_id}`} shortage={row} dense={dense} onOpen={(shortage) => onShortage(shortage, day < today ? today : day)} onDragStart={dragShortage(row)} />),
      ...entry.deliveries.map((row) => <DeliveryChip key={row.key} delivery={row} dense={dense} onOpen={onDelivery} onDragStart={row.movable ? dragDelivery(row) : undefined} />),
    ]
    return (
      <div key={day} role="gridcell" aria-label={`${dayLabel(day)}${day === today ? ", today" : ""}: ${entry.deliveries.length} deliver${entry.deliveries.length === 1 ? "y" : "ies"}, ${entry.shortages.length} short`}
        {...dropProps(day)}
        className={cn("group flex min-h-[120px] min-w-0 flex-col gap-1 border-b border-r border-border p-1.5", dense && "min-h-[96px]", past && "bg-muted/40", outside && "opacity-60",
          target === day && "bg-signal-cyan-soft ring-2 ring-inset ring-signal-cyan-line")}>
        <div className="flex items-center justify-between gap-1">
          <span className={cn("text-[11.5px] font-semibold tabular-nums", day === today ? "rounded bg-primary px-1 text-primary-foreground" : "text-muted-foreground")}>
            {mode === "week" ? `${weekday(day)} ${Number(day.slice(8, 10))}` : Number(day.slice(8, 10))}
          </span>
          {!past ? (
            <button type="button" onClick={() => onDay(day)} aria-label={`Book a delivery on ${dayLabel(day)}`} title="Book a delivery on this day"
              className="grid h-6 w-6 place-items-center rounded text-muted-foreground opacity-60 hover:bg-foreground/[.06] hover:text-foreground hover:opacity-100 focus-visible:opacity-100 group-hover:opacity-100">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </div>
        {items.slice(0, limit)}
        {items.length > limit ? (
          <button type="button" onClick={() => onOpenWeek?.(day)} className="text-left text-[11px] font-semibold text-signal-teal-ink underline underline-offset-2">+{items.length - limit} more · open the week</button>
        ) : null}
      </div>
    )
  }

  // Phone: one row per day (week), or the days that have something (month).
  const listDays = mode === "week" ? days : days.filter((day) => byDay[day]?.deliveries.length || byDay[day]?.shortages.length)
  return (
    <>
      <div className="hidden overflow-x-auto sm:block">
        <div role="grid" aria-label={mode === "week" ? "Deliveries, 7 days" : "Deliveries this month"} className="min-w-[640px] border-l border-t border-border">
          <div role="row" className="grid grid-cols-7 bg-muted text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-foreground">
            {days.slice(0, 7).map((day) => <div key={day} role="columnheader" className="border-b border-r border-border px-1.5 py-1">{weekday(day)}</div>)}
          </div>
          {Array.from({ length: Math.ceil(days.length / 7) }, (_, week) => (
            <div key={week} role="row" className="grid grid-cols-7">{days.slice(week * 7, week * 7 + 7).map(cell)}</div>
          ))}
        </div>
      </div>
      <ul className="space-y-2 sm:hidden" aria-label="Deliveries by day">
        {listDays.map((day) => {
          const entry = byDay[day]
          const past = day < today
          return (
            <li key={day} className={cn("rounded-xl border border-border bg-card p-3", past && "bg-muted/40")}>
              <div className="flex items-center justify-between gap-2">
                <p className="text-[13.5px] font-semibold text-foreground">{dayLabel(day)}{day === today ? <span className="ml-1.5 rounded bg-primary px-1 text-[11px] text-primary-foreground">Today</span> : null}</p>
                {!past ? <button type="button" onClick={() => onDay(day)} className="erp-btn-secondary max-sm:h-11"><Plus className="h-4 w-4" aria-hidden="true" />Book</button> : null}
              </div>
              {entry.shortages.length || entry.deliveries.length ? (
                <div className="mt-2 grid gap-1.5">
                  {entry.shortages.map((row) => <ShortageChip key={`s:${row.item_id}`} shortage={row} onOpen={(shortage) => onShortage(shortage, day < today ? today : day)} />)}
                  {entry.deliveries.map((row) => <DeliveryChip key={row.key} delivery={row} onOpen={onDelivery} />)}
                </div>
              ) : <p className="mt-1 text-[12.5px] text-muted-foreground">Nothing booked</p>}
            </li>
          )
        })}
        {!listDays.length ? <li className="rounded-xl border border-dashed border-border p-4 text-center text-[13px] text-muted-foreground">Nothing booked and nothing short this month.</li> : null}
      </ul>
    </>
  )
}

export function PlannerLegend() {
  return (
    <ul className="flex flex-wrap items-center gap-1.5" aria-label="What the chips mean">
      <li className="inline-flex h-[22px] items-center gap-1 rounded-md border-2 border-signal-rose-line bg-signal-rose-soft px-1.5 text-[11px] font-semibold text-signal-rose-ink"><AlertTriangle className="h-3 w-3" aria-hidden="true" />Short</li>
      {PLANNER_LEGEND.map((row) => {
        const style = STATUS_STYLE[row.status]
        const Icon = style.icon
        return <li key={row.status} className={cn("inline-flex h-[22px] items-center gap-1 rounded-md border px-1.5 text-[11px] font-semibold", style.className)}><Icon className="h-3 w-3" aria-hidden="true" />{row.label}</li>
      })}
    </ul>
  )
}
