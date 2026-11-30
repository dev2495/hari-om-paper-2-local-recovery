// 30 Nov 2026 Reports R0: one set of number, money, date and code words for every report page.
// en-IN grouping (1,50,000), ₹ in lakh / crore on tiles and charts (never "K"), exact rupees in tables and
// tooltips, dates like "30 Nov 2026" in IST, and names instead of codes. Pure functions: no React here.

const IST = "Asia/Kolkata"

const finite = (value: unknown): number | null => {
  if (value === null || value === undefined || value === "") return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

/** True when the value is a real number (null, undefined, "" and NaN are "not measured", never 0). */
export const isMeasured = (value: unknown): value is number => finite(value) !== null

// ── numbers ─────────────────────────────────────────────────────────────────────────────────────

/** 150000 → "1,50,000"; digits = most decimals shown. Not measured → "—". */
export function num(value: unknown, digits = 0): string {
  const n = finite(value)
  if (n === null) return "—"
  return n.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: 0 })
}

/** The usual decimals per unit: kg and pcs whole, hours one, ₹/kg two. */
const UNIT_DIGITS: Record<string, number> = { kg: 0, pcs: 0, bamboos: 0, reels: 0, boxes: 0, orders: 0, cards: 0, challans: 0, h: 1, d: 1, "₹/kg": 2, "₹/pc": 2, "%": 1 }

/** One unit word, singular when the value is 1 ("1 order", "3 orders"; kg and pcs never change). */
export function unitWord(unit: string, value?: number | null): string {
  if (value !== 1) return unit
  const singular: Record<string, string> = { orders: "order", cards: "card", reels: "reel", boxes: "box", challans: "challan", bamboos: "bamboo", lots: "lot", items: "item", runs: "run", days: "day", customers: "customer", trips: "trip", vehicles: "vehicle", materials: "material", coils: "coil", operators: "operator", machines: "machine", checks: "check", holds: "hold", tools: "tool", suppliers: "supplier", entries: "entry", people: "person", cases: "case", batches: "batch", slots: "slot", readings: "reading", bills: "bill", POs: "PO" }
  return singular[unit] || unit
}

/** 134400, "pcs" → "1,34,400 pcs". Not measured → "—". */
export function qty(value: unknown, unit = "", digits?: number): string {
  const n = finite(value)
  if (n === null) return "—"
  const text = num(n, digits ?? UNIT_DIGITS[unit] ?? 2)
  return unit ? `${text} ${unitWord(unit, n)}` : text
}

/** Compact numbers for chart ticks: 1,50,000 → "1.5 L", 12,000 → "12,000". */
export function numTick(value: unknown): string {
  const n = finite(value) ?? 0
  const abs = Math.abs(n)
  if (abs >= 1_00_00_000) return `${num(n / 1_00_00_000, 1)} Cr`
  if (abs >= 1_00_000) return `${num(n / 1_00_000, 1)} L`
  return num(n, abs < 10 && abs % 1 ? 1 : 0)
}

// ── money ───────────────────────────────────────────────────────────────────────────────────────

/** ₹ for a tile: {main: "₹1.26", unit: "crore"} / {main: "₹83.9", unit: "lakh"} / {main: "₹48,200", unit: ""}. */
export function inrShort(value: unknown): { main: string; unit: "crore" | "lakh" | "" } {
  const n = finite(value)
  if (n === null) return { main: "—", unit: "" }
  const abs = Math.abs(n)
  if (abs >= 1_00_00_000) return { main: `₹${num(n / 1_00_00_000, 2)}`, unit: "crore" }
  if (abs >= 1_00_000) return { main: `₹${num(n / 1_00_000, abs >= 10_00_000 ? 1 : 2)}`, unit: "lakh" }
  return { main: `₹${num(n)}`, unit: "" }
}

/** "₹1.26 crore", "₹38.6 lakh", "₹48,200". */
export function inrWords(value: unknown): string {
  const short = inrShort(value)
  return short.unit ? `${short.main} ${short.unit}` : short.main
}

/** Exact rupees for tables and Excel: "₹1,26,29,916" (digits = paise shown). */
export function inr(value: unknown, digits = 0): string {
  const n = finite(value)
  if (n === null) return "—"
  return `₹${n.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`
}

/** Exact rupees with paise, for the ⓘ and tooltips: "₹1,26,29,915.75". */
export const inrExact = (value: unknown) => inr(value, 2)

/** Chart axis ticks in ₹: "₹1.2 Cr", "₹38 L", "₹40,000". */
export function inrTick(value: unknown): string {
  const n = finite(value) ?? 0
  const abs = Math.abs(n)
  if (abs >= 1_00_00_000) return `₹${num(n / 1_00_00_000, 1)} Cr`
  if (abs >= 1_00_000) return `₹${num(n / 1_00_000, abs >= 10_00_000 ? 0 : 1)} L`
  return `₹${num(n)}`
}

// ── percentages ─────────────────────────────────────────────────────────────────────────────────

/** 86 → "86%", 92.44 → "92.4%". Not measured → "—". */
export function pct(value: unknown, digits = 1): string {
  const n = finite(value)
  if (n === null) return "—"
  return `${num(n, Math.abs(n) >= 100 ? 0 : digits)}%`
}

/** part of whole as a percentage number (null when the whole is 0 or missing: never a false 0%). */
export function share(part: unknown, whole: unknown): number | null {
  const a = finite(part)
  const b = finite(whole)
  if (a === null || b === null || b === 0) return null
  return (a / b) * 100
}

// ── durations ───────────────────────────────────────────────────────────────────────────────────

/** 2.44 → "2.4 days", 1 → "1 day", 0.4 → "10 h". */
export function days(value: unknown, digits = 1): string {
  const n = finite(value)
  if (n === null) return "—"
  if (Math.abs(n) < 1 && n !== 0) return hours(n * 24)
  return `${num(n, digits)} ${n === 1 ? "day" : "days"}`
}

/** 3.33 → "3 h 20 min", 0.5 → "30 min", 26 → "26 h". */
export function hours(value: unknown): string {
  const n = finite(value)
  if (n === null) return "—"
  const totalMinutes = Math.round(Math.abs(n) * 60)
  const h = Math.floor(totalMinutes / 60)
  const m = totalMinutes % 60
  const sign = n < 0 ? "−" : ""
  if (!h) return `${sign}${m} min`
  return m && h < 10 ? `${sign}${h} h ${m} min` : `${sign}${num(h)} h`
}

// ── dates (IST) ─────────────────────────────────────────────────────────────────────────────────

/** A date-only text ("2026-11-30") or an ISO time as a Date at IST midnight / its instant. */
export function toDate(value?: string | Date | null): Date | null {
  if (!value) return null
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value
  const text = String(value)
  const at = /^\d{4}-\d{2}-\d{2}$/.test(text)
    ? new Date(`${text}T00:00:00+05:30`)
    : new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`)
  return Number.isNaN(at.getTime()) ? null : at
}

// Three-letter months everywhere ("Sep", not en-IN's "Sept").
const MONTH_WORDS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

/** Day, month (0-11) and year of a moment in IST. */
function istParts(at: Date): { d: number; m: number; y: number } {
  const [y, m, d] = at.toLocaleDateString("en-CA", { timeZone: IST }).split("-").map(Number)
  return { d, m: m - 1, y }
}

/** "30 Nov 2026". */
export function dateWords(value?: string | Date | null): string {
  const at = toDate(value)
  if (!at) return "—"
  const { d, m, y } = istParts(at)
  return `${d} ${MONTH_WORDS[m]} ${y}`
}

/** "30 Nov" (chart ticks, tables in the current year). */
export function dateShort(value?: string | Date | null): string {
  const at = toDate(value)
  if (!at) return "—"
  const { d, m } = istParts(at)
  return `${d} ${MONTH_WORDS[m]}`
}

/** "Nov 2026" / "Nov" (month buckets). */
export function monthWords(value?: string | Date | null, withYear = true): string {
  const at = toDate(typeof value === "string" && /^\d{4}-\d{2}$/.test(value) ? `${value}-01` : value)
  if (!at) return "—"
  const { m, y } = istParts(at)
  return withYear ? `${MONTH_WORDS[m]} ${y}` : MONTH_WORDS[m]
}

/** "18:42" (IST, 24 h). */
export function timeIst(value?: string | Date | null): string {
  const at = toDate(value)
  return at ? at.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: IST }) : ""
}

/** "18:42" today, "29 Nov, 17:05" on another day. */
export function whenIst(value?: string | Date | null, todayIso = todayIst()): string {
  const at = toDate(value)
  if (!at) return "—"
  const day = at.toLocaleDateString("en-CA", { timeZone: IST })
  return day === todayIso ? timeIst(at) : `${dateShort(at)}, ${timeIst(at)}`
}

/** Today in IST as "2026-11-30". */
export function todayIst(at = new Date()): string {
  return at.toLocaleDateString("en-CA", { timeZone: IST })
}

/** "1–30 Nov 2026", "28 Oct – 3 Nov 2026", "30 Nov 2026", "1 Dec 2025 – 5 Jan 2026". */
export function rangeWords(from?: string | null, to?: string | null): string {
  const a = toDate(from)
  const b = toDate(to)
  if (!a || !b) return dateWords(from || to)
  const pa = istParts(a)
  const pb = istParts(b)
  if (from === to || a.getTime() === b.getTime()) return dateWords(a)
  if (pa.y === pb.y && pa.m === pb.m) return `${pa.d}–${dateWords(b)}`
  if (pa.y === pb.y) return `${dateShort(a)} – ${dateWords(b)}`
  return `${dateWords(a)} – ${dateWords(b)}`
}

// ── codes → words ───────────────────────────────────────────────────────────────────────────────

export const STAGE_WORDS: Record<string, string> = {
  SLITTING: "Slitting", WINDER: "Winding", WINDING: "Winding", OVEN: "Oven", PROCESS: "Process", PACKING: "Packing", QC: "Final QC",
  DISPATCH: "Dispatch", DONE: "Done", RELEASED: "Released", INWARD: "Incoming", INCOMING: "Incoming", FINAL: "Final QC",
}

export const STATUS_WORDS: Record<string, string> = {
  DRAFT: "Draft", OPEN: "Open", PENDING: "Pending", PENDING_APPROVAL: "Waiting approval", SUBMITTED: "Waiting approval", APPROVED: "Approved",
  REJECTED: "Rejected", RELEASED: "Released", PLANNED: "Planned", NOT_STARTED: "Not started", IN_PROGRESS: "In production", RUNNING: "Running",
  ON_HOLD: "On hold", HOLD: "On hold", BLOCKED: "Stopped", PAUSED: "Paused", COMPLETED: "Completed", DONE: "Done", CLOSED: "Closed",
  SHORT_CLOSED: "Short closed", CANCELLED: "Cancelled", CANCELED: "Cancelled", READY: "Ready", READY_FOR_DISPATCH: "Ready for dispatch",
  PARTIALLY_DISPATCHED: "Part dispatched", DISPATCHED: "Dispatched", SEALED: "Sealed", DELIVERED: "Delivered", PASS: "Passed", PASSED: "Passed",
  FAIL: "Failed", FAILED: "Failed", QC_PENDING: "Waiting for QC", QC_HOLD: "On QC hold", LATE: "Late", ON_TIME: "On time",
}

export const PRIORITY_WORDS: Record<string, string> = { LOW: "Low", NORMAL: "Normal", MEDIUM: "Normal", HIGH: "High", URGENT: "Urgent", CRITICAL: "Urgent" }

export const MATERIAL_TYPE_WORDS: Record<string, string> = {
  PAPER: "Paper", RAW_PAPER: "Paper", KRAFT: "Paper", PARCHMENT: "Parchment", ADHESIVE: "Adhesive", GLUE: "Adhesive", PACKAGING: "Packaging",
  PACKING: "Packaging", BOX: "Boxes", BOXES: "Boxes", BAG: "Bags", FINISHED_GOOD: "Finished goods", FINISHED_GOODS: "Finished goods", FG: "Finished goods",
  WIP: "Work in progress", CONSUMABLE: "Consumables", CONSUMABLES: "Consumables", SPARES: "Spares", SPARE: "Spares", TOOL: "Tools", COIL: "Coils",
}

export const STOCK_STATUS_WORDS: Record<string, string> = {
  UNRESTRICTED: "Usable", AVAILABLE: "Usable", RESERVED: "Reserved", QC_PENDING: "Waiting for QC", QUALITY: "Waiting for QC", BLOCKED: "On hold",
  HOLD: "On hold", QC_HOLD: "On QC hold", REJECTED: "Rejected", CONSUMED: "Used",
}

/** Kinds of job card / order / entry that show up as codes. */
export const TYPE_WORDS: Record<string, string> = {
  NORMAL: "Normal", REGULAR: "Regular", SAMPLE: "Sample", REWORK: "Rework", REDO: "Redo", EMERGENCY: "Emergency", SPLIT: "Split",
  STOCK: "For stock", MAKE_TO_STOCK: "For stock", MAKE_TO_ORDER: "For an order", PROCESS: "Process", CUSTOMER: "Customer", CHOICE: "Choice",
}

/** A code as words: the map's word, else "SHORT_CLOSED" → "Short closed". Empty → "—". */
export function words(code: unknown, map: Record<string, string> = { ...STATUS_WORDS, ...STAGE_WORDS }): string {
  const text = String(code ?? "").trim()
  if (!text) return "—"
  const key = text.toUpperCase()
  if (map[key]) return map[key]
  if (!/^[A-Z0-9_\-]+$/.test(text)) return text
  const spaced = text.replace(/[_-]+/g, " ").toLowerCase()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

export const stageWords = (code: unknown) => words(code, STAGE_WORDS)
export const statusWords = (code: unknown) => words(code, STATUS_WORDS)
export const priorityWords = (code: unknown) => words(code, PRIORITY_WORDS)
export const materialTypeWords = (code: unknown) => words(code, MATERIAL_TYPE_WORDS)
export const stockStatusWords = (code: unknown) => words(code, STOCK_STATUS_WORDS)
export const typeWords = (code: unknown) => words(code, TYPE_WORDS)

// ── compare words ───────────────────────────────────────────────────────────────────────────────

export type CompareKind = "relative" | "points"
export type CompareWords = { direction: "up" | "down" | "flat"; text: string; previousText: string } | null

/**
 * "▲ 12% vs Oct" (relative change) or "▼ 4 points vs Oct" (a percentage figure). Null when either side is not
 * measured or the previous value is 0 for a relative change (a % of nothing means nothing).
 */
export function compareWords(current: unknown, previous: unknown, label: string, kind: CompareKind = "relative", format: (value: number) => string = (v) => num(v)): CompareWords {
  const a = finite(current)
  const b = finite(previous)
  if (a === null || b === null) return null
  const previousText = format(b)
  if (kind === "points") {
    const diff = a - b
    if (Math.abs(diff) < 0.05) return { direction: "flat", text: `Same as ${label}`, previousText }
    const size = num(Math.abs(diff), Math.abs(diff) >= 10 ? 0 : 1)
    return { direction: diff > 0 ? "up" : "down", text: `${diff > 0 ? "▲" : "▼"} ${size} ${size === "1" ? "point" : "points"} vs ${label}`, previousText }
  }
  if (b === 0) return a === 0 ? { direction: "flat", text: `Same as ${label}`, previousText } : null
  const change = ((a - b) / Math.abs(b)) * 100
  if (Math.abs(change) < 0.5) return { direction: "flat", text: `Same as ${label}`, previousText }
  const size = Math.abs(change) >= 10 ? num(Math.abs(change)) : num(Math.abs(change), 1)
  return { direction: change > 0 ? "up" : "down", text: `${change > 0 ? "▲" : "▼"} ${size}% vs ${label}`, previousText }
}
