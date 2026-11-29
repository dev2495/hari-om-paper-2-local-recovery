"use client"

// Small shared pieces of the open PO screens (R2, 29 Nov 2026): kg and ₹ in en-IN words, the status pill,
// the called off / received / balance meter, and the roles that may do what.

import { useMemo } from "react"

import { useAuth } from "@/context/AuthContext"
import { openOrderStatusWord, openOrderTone, type OpenOrderSummary } from "@/lib/api-open-orders"
import { cn } from "@/lib/utils"

/** "1,50,000 kg" (whole kg from 100 up, one decimal below). */
export function kg(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "–"
  const number = Number(value)
  const abs = Math.abs(number)
  const text = abs.toLocaleString("en-IN", { maximumFractionDigits: abs >= 100 ? 0 : 1 })
  return `${number < 0 ? "−" : ""}${text} kg`
}

/** "₹4,24,200.00" */
export function money(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "–"
  return `₹${Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

/** "₹35.35 / kg", or "Rate not agreed" when the open PO has none yet. */
export function rateKg(value: number | null | undefined, empty = "Rate not agreed"): string {
  if (value === null || value === undefined || !(Number(value) > 0)) return empty
  return `₹${Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 4 })} / kg`
}

/** Whole kg rounded up ("short 1,862.4 kg" books 1,863 kg). */
export const roundUpKg = (value: number) => Math.ceil(Math.max(0, Number(value || 0)) - 1e-9)

const TONES = {
  emerald: "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink",
  amber: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink",
  rose: "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink",
  cyan: "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink",
  slate: "border-border bg-muted text-muted-foreground",
} as const

export function Pill({ tone, children, className }: { tone: keyof typeof TONES; children: React.ReactNode; className?: string }) {
  return <span className={cn("inline-flex shrink-0 items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[12px] font-semibold leading-5", TONES[tone], className)}>{children}</span>
}

export function OpenOrderStatusPill({ order, className }: { order: Pick<OpenOrderSummary, "status" | "status_label" | "approval_state" | "expired">; className?: string }) {
  return <Pill tone={openOrderTone(order)} className={className}>{openOrderStatusWord(order)}</Pill>
}

/**
 * Called off / received / balance against the total, in words and as a bar (never colour alone).
 * Received sits inside called off; the bar shows received, called off not yet received, and the balance.
 */
export function CallOffMeter({ total, calledOff, received, pending = 0, balance, compact = false, className }: {
  total: number | null
  calledOff: number
  received: number
  pending?: number
  balance?: number | null
  compact?: boolean
  className?: string
}) {
  const known = total !== null && total !== undefined && total > 0
  const left = balance !== undefined ? balance : known ? (total as number) - calledOff : null
  const over = left !== null && left !== undefined && left < -0.0005 ? -left : 0
  const scale = Math.max(known ? (total as number) : 0, calledOff, 1)
  const part = (value: number) => `${Math.max(0, Math.min(100, (value / scale) * 100))}%`
  const inTransit = Math.max(0, calledOff - received - pending)
  const words = known
    ? `Called off ${kg(calledOff)} · received ${kg(received)} · ${over ? `over by ${kg(over)}` : `balance ${kg(left)}`} of ${kg(total)}`
    : `Called off ${kg(calledOff)} · received ${kg(received)} · no quantity set`
  return (
    <div className={cn("min-w-0", className)}>
      {compact ? null : (
        <p className="text-[12.5px] tabular-nums text-foreground">
          <span className="font-semibold">{over ? <span className="text-signal-rose-ink">Over by {kg(over)}</span> : known ? <>Balance {kg(left)}</> : "No quantity set"}</span>
          {known ? <span className="text-muted-foreground"> of {kg(total)}</span> : null}
        </p>
      )}
      <div className="my-1 flex h-2 overflow-hidden rounded-full bg-muted ring-1 ring-inset ring-border" role="img" aria-label={words}>
        <span className="block h-full bg-signal-teal-ink" style={{ width: part(received) }} />
        <span className="block h-full bg-signal-emerald-line" style={{ width: part(inTransit) }} />
        <span className="block h-full bg-signal-amber-line" style={{ width: part(pending) }} />
      </div>
      <p className="text-[12px] tabular-nums text-muted-foreground">
        Called off {kg(calledOff)} · received {kg(received)}{pending > 0 ? ` · ${kg(pending)} waiting for the Owner` : ""}
      </p>
    </div>
  )
}

export function MeterLegend() {
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted-foreground" aria-hidden="true">
      <span className="inline-flex items-center gap-1.5"><span className="h-2 w-3 rounded-sm bg-signal-teal-ink" />Received</span>
      <span className="inline-flex items-center gap-1.5"><span className="h-2 w-3 rounded-sm bg-signal-emerald-line" />Called off, still to come</span>
      <span className="inline-flex items-center gap-1.5"><span className="h-2 w-3 rounded-sm bg-signal-amber-line" />Dated PO waiting for the Owner</span>
      <span className="inline-flex items-center gap-1.5"><span className="h-2 w-3 rounded-sm bg-muted ring-1 ring-inset ring-border" />Balance</span>
    </p>
  )
}

/** Who may do what with open POs (the server checks the same; Owner and Admin always pass, except where noted). */
export function useOpenOrderRoles() {
  const { user, activeRole } = useAuth()
  return useMemo(() => {
    const roles = new Set([user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[])
    const has = (...names: string[]) => names.some((name) => roles.has(name))
    const privileged = has("Owner", "Admin")
    return {
      roles,
      isOwner: roles.has("Owner"),
      isAdmin: roles.has("Admin"),
      canView: privileged || has("PlantManager", "Planner", "Store", "GRN"),
      canCreate: privileged || has("PlantManager", "Planner", "Store"),
      canDecide: privileged,
      canAmend: privileged,
      canClose: privileged || has("PlantManager"),
      /** Dated POs from an open PO: Owner, Planner, Store, plant head; GRN only unscheduled (at the gate). */
      canCallOff: privileged || has("PlantManager", "Planner", "Store"),
      canCallOffAtGate: privileged || has("PlantManager", "Planner", "Store", "GRN"),
      canReschedule: privileged || has("PlantManager", "Planner", "Store"),
    }
  }, [user, activeRole])
}

/** "28 Nov 2026" from "2026-11-28". */
export { longDate, shortDate, istDateTime, personName } from "@/components/procurement/rm-calendar/format"
