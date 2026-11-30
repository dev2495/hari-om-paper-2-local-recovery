// 30 Nov 2026 Reports R1: what the Owner daily pack reads from the owner-pack answer, in one place (pure, no React).
// The server sends every headline figure (headline.*), why any of them is empty (headline_reasons) and the
// "needs your decision" list (needs_decision); older answers without those keys still work from the sections.
import { inrWords, isMeasured, num, qty, stageWords } from "@/components/reports/frame"

export type Pack = Record<string, any>
export type NeedItem = { kind: string; tone: "alert" | "warn"; count: number; title: string; detail: string; who: string; href: string; action: string; oldest?: string | null }

export const TARGETS = { otif: 95, adherence: 92, qcPass: 95 } as const // decision 6

const n = (value: unknown): number | null => (isMeasured(value) ? Number(value) : null)

/** The pack's sections, never undefined. */
export function sections(pack: Pack | undefined) {
  const p = pack || {}
  return {
    headline: (p.headline || {}) as Record<string, any>,
    reasons: (p.headline_reasons || {}) as Record<string, string>,
    production: p.production || {},
    sales: p.sales || {},
    quality: p.quality || {},
    dispatch: p.dispatch || {},
    inventory: p.inventory || {},
    exceptions: p.exceptions || {},
    variance: p.variance || p.reconciliation || {},
    plants: (Array.isArray(p.plant_compare) ? p.plant_compare : []) as any[],
    compare: p.compare || null,
    meta: p.meta || null,
  }
}

/** A headline figure with a fallback to its section (answers from before 30 Nov R1). */
export function figure(pack: Pack | undefined, key: string): number | null {
  const s = sections(pack)
  if (key in s.headline) return n(s.headline[key])
  const fallback: Record<string, unknown> = {
    packed_qty: s.production.summary?.packed_qty, orders_created: s.sales.summary?.orders_created, closed_orders: s.sales.summary?.closed_orders,
    order_to_dispatch_days: s.sales.summary?.order_to_dispatch_days, open_value: s.sales.summary?.open_value, open_orders: s.sales.summary?.open_orders,
    approval_queue: s.sales.summary?.approval_queue, delayed_orders: s.sales.summary?.delayed_orders, sealed_dispatches: s.dispatch.summary?.sealed_dispatches,
    ready_job_count: s.dispatch.summary?.ready_job_count, qc_pass_percent: s.quality.summary?.pass_rate, qc_checked: s.quality.summary?.checked,
    qc_failed: s.quality.summary?.failed, floor_entries_to_review: s.exceptions.summary?.floor_entries_to_review, runs: s.production.summary?.runs,
    untimed_runs: s.production.summary?.untimed_runs,
  }
  return n(fallback[key])
}

const SECTION_OF: Record<string, [string, string]> = {
  packed_qty: ["production", "packed_qty"], orders_created: ["sales", "orders_created"], closed_orders: ["sales", "closed_orders"],
  order_to_dispatch_days: ["sales", "order_to_dispatch_days"], qc_pass_percent: ["quality", "pass_rate"], qc_checked: ["quality", "checked"],
  sealed_dispatches: ["dispatch", "sealed_dispatches"],
}

/** The same figure for the period before (null: not measured then, or no compare). Never for a "Now" figure. */
export function before(pack: Pack | undefined, key: string): number | null {
  const compare = sections(pack).compare
  if (!compare) return null
  if (compare.summary && key in compare.summary) return n(compare.summary[key])
  const [section, sectionKey] = SECTION_OF[key] || []
  return section ? n(compare.sections?.[section]?.summary?.[sectionKey]) : null
}

/** Machine use is a measurement only when some floor run in the period has a start and end time (decision 10). */
export function machineUse(pack: Pack | undefined): { measured: boolean | null; reason: string | null } {
  const s = sections(pack)
  if (typeof s.headline.machine_use_measured === "boolean") {
    return { measured: s.headline.machine_use_measured, reason: s.reasons.machine_use_percent || null }
  }
  const runs = n(s.production.summary?.runs)
  const untimed = n(s.production.summary?.untimed_runs)
  if (runs === null || untimed === null) return { measured: null, reason: null }
  if (runs === 0) return { measured: false, reason: "No floor run was logged in this period" }
  return untimed >= runs ? { measured: false, reason: `${num(untimed)} of ${num(runs)} floor runs have no start or end time` } : { measured: true, reason: null }
}

/** Series values for a sparkline. */
export function seriesOf(rows: any[] | undefined, key: string): number[] {
  return (Array.isArray(rows) ? rows : []).map((row) => Number(row?.[key] || 0))
}

/** Pass rate per bucket (null where nothing was passed or failed: no false 0). */
export function passRateSeries(rows: any[] | undefined): Array<number | null> {
  return (Array.isArray(rows) ? rows : []).map((row) => {
    const passed = Number(row?.passed || 0)
    const failed = Number(row?.failed || 0)
    return passed + failed > 0 ? (passed * 100) / (passed + failed) : null
  })
}

/** "Needs your decision": the server's list, else the same lines worked out from the sections. */
export function needsOf(pack: Pack | undefined): NeedItem[] {
  if (Array.isArray(pack?.needs_decision)) return pack!.needs_decision as NeedItem[]
  const s = sections(pack)
  const out: NeedItem[] = []
  const late: any[] = s.sales.delayed_rows || []
  if (late.length) out.push({ kind: "late_orders", tone: "alert", count: late.length, title: `${qty(late.length, "orders")} late`, detail: `Oldest due ${late[0]?.due_date || "—"} · ${late[0]?.order_no || ""}`, who: "Sales and plant head", href: "/reports/exceptions?kind=late", action: "Late orders" })
  const stopped: any[] = s.production.blocked_rows || []
  if (stopped.length) out.push({ kind: "stopped_cards", tone: "alert", count: stopped.length, title: `${qty(stopped.length, "cards")} stopped`, detail: `${stopped[0]?.job_card_no || "Card"} at ${stageWords(stopped[0]?.current_stage)} · ${stopped[0]?.reason || "needs a decision"}`, who: "Plant head", href: "/reports/exceptions?kind=stopped", action: "Stopped cards" })
  const holds: any[] = s.quality.hold_rows || []
  if (holds.length) out.push({ kind: "qc_holds", tone: "warn", count: holds.length, title: `${num(holds.length)} on QC hold`, detail: holds[0]?.reason || "Quality hold", who: "QC and plant head", href: "/reports/exceptions?kind=held", action: "Holds" })
  const low: any[] = s.inventory.risk_items?.low_stock || []
  if (low.length) out.push({ kind: "low_stock", tone: "warn", count: low.length, title: `${num(low.length)} below the reorder level`, detail: low[0]?.name || "Material", who: "Store and purchase", href: "/reports/exceptions?kind=short", action: "Low stock" })
  return out.slice(0, 7)
}

/** "Plant A dispatched ₹3.86 lakh (7,250 pcs) in Nov, ▲ 12% vs Oct; packed 12,500 pcs; 1 card stopped." */
export function periodSentence(pack: Pack | undefined, plant: string, tag: string, compareLabel: string): string | null {
  if (!pack) return null
  const value = figure(pack, "dispatch_value")
  const pieces = figure(pack, "dispatch_qty")
  const parts: string[] = []
  if (value !== null) {
    const was = before(pack, "dispatch_value")
    const change = was && was > 0 ? ((value - was) / was) * 100 : null
    const trend = change === null ? "" : Math.abs(change) < 0.5 ? `, the same as ${compareLabel}` : `, ${change > 0 ? "up" : "down"} ${num(Math.abs(change), Math.abs(change) >= 10 ? 0 : 1)}% on ${compareLabel}`
    parts.push(`${plant || "We"} dispatched ${inrWords(value)}${pieces !== null ? ` (${qty(pieces, "pcs")})` : ""} in ${tag}${trend}`)
  }
  const packed = figure(pack, "packed_qty")
  if (packed !== null) parts.push(`packed ${qty(packed, "pcs")}`)
  const worries: string[] = []
  const late = figure(pack, "delayed_orders")
  const stopped = figure(pack, "blocked_jobs")
  const holds = figure(pack, "active_qc_holds")
  if (late) worries.push(`${qty(late, "orders")} late`)
  if (stopped) worries.push(`${qty(stopped, "cards")} stopped`)
  if (holds) worries.push(`${num(holds)} on QC hold`)
  if (worries.length) parts.push(worries.join(", "))
  else if (late !== null && stopped !== null) parts.push("nothing late or stopped")
  return parts.length ? `${parts.join("; ")}.` : null
}

/** Order-book steps from the sales aggregates (counts of orders; one unit). */
export function orderSteps(agg: Record<string, any> | undefined) {
  const a = agg || {}
  const total = Number(a.total_order_count || 0)
  const open = Number(a.open_order_count || 0)
  const held = Number(a.held_order_count || 0)
  return [
    { key: "draft", label: "Draft or waiting approval", value: Number(a.draft_count || 0), href: "/sales-orders?status=draft" },
    { key: "approved", label: "Approved, not released", value: Number(a.approved_count || 0), href: "/sales-orders?status=approved" },
    { key: "open", label: "Released, in work or dispatching", value: Math.max(0, Number(a.ready_count || 0) - Number(a.approved_count || 0)), href: "/sales-orders?status=open" },
    { key: "closed", label: "Closed", value: Math.max(0, total - open - held), href: "/sales-orders?status=closed" },
    { key: "held", label: "Customer hold", value: held, href: "/sales-orders?status=closed" },
  ]
}
