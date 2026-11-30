"use client"

// 30 Nov 2026 Reports R2: small parts shared by the Sales, Customer 360 and Dispatch reports (words for order
// status and customer risk, the due pill). Status is always said in words, never colour alone.
import { cn } from "@/lib/utils"

import { dateWords, num, words } from "@/components/reports/frame"

export const OTIF_TARGET = 95

const ORDER_STATUS: Record<string, string> = {
  DRAFT: "Draft", SUBMITTED: "Waiting for approval", APPROVED: "Not released", RELEASED: "In production", PARTIALLY_RELEASED: "Part released",
  PARTIALLY_DISPATCHED: "Part sent", CLOSED: "Closed", ON_HOLD: "On hold",
}
export const orderStatusWords = (code: unknown) => words(code, ORDER_STATUS)

export type Risk = "ok" | "watch" | "critical"
const RISK: Record<Risk, { label: string; className: string }> = {
  critical: { label: "At risk", className: "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" },
  watch: { label: "Watch", className: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink" },
  ok: { label: "On track", className: "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" },
}

/** "At risk" / "Watch" / "On track" with the reason on hover (decision 7: the rule as it was, said in words). */
export function RiskBadge({ risk, reason, className }: { risk?: string | null; reason?: string | null; className?: string }) {
  const spec = RISK[(risk as Risk) || "ok"] || RISK.ok
  return (
    <span title={reason || undefined} className={cn("inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 text-[11.5px] font-semibold", spec.className, className)}>
      {spec.label}
      {reason && risk !== "ok" ? <span className="sr-only">: {reason}</span> : null}
    </span>
  )
}

/** "6 days late" (rose), "due in 2 days" (amber up to 3 days), "due 12 Dec" (grey). */
export function DuePill({ due, today, daysLate }: { due?: string | null; today: string; daysLate?: number | null }) {
  if (!due) return <span className="text-[12px] text-muted-foreground">No due date</span>
  const late = daysLate ?? Math.round((Date.parse(`${today}T00:00:00Z`) - Date.parse(`${due.slice(0, 10)}T00:00:00Z`)) / 86_400_000)
  if (late > 0)
    return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-rose-ink">{num(late)} {late === 1 ? "day" : "days"} late</span>
  if (late === 0) return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-amber-ink">due today</span>
  if (-late <= 3)
    return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-amber-ink">due in {num(-late)} {late === -1 ? "day" : "days"}</span>
  return <span className="whitespace-nowrap text-[12px] text-muted-foreground">due {dateWords(due)}</span>
}

/** The risk rule in one line, for the ⓘ and the page. */
export const RISK_RULE = "At risk: 3 or more orders late now, or 1 late with on time under 75%. Watch: 1 order late now, or on time under 90%. A customer with nothing closed is judged on late orders only."
