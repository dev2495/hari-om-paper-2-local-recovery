// 30 Nov Stream E: number and date words for the Stock overview (en-IN, ₹ in lakh / crore, IST).

export const STOCK_COLORS = {
  usable: "hsl(var(--chart-1))",
  reserved: "hsl(var(--chart-1) / 0.42)",
  qc: "hsl(var(--chart-6))",
  hold: "hsl(var(--chart-5))",
  received: "hsl(var(--chart-2))",
  issued: "hsl(var(--chart-1))",
  expected: "hsl(var(--chart-2) / 0.35)",
  overdue: "hsl(var(--chart-5))",
} as const

export function num(value: unknown, digits = 0) {
  const n = Number(value)
  return (Number.isFinite(n) ? n : 0).toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: 0 })
}

export function kg(value: unknown) {
  return `${num(value)} kg`
}

export function qty(value: unknown, unit: string) {
  return `${num(value, unit === "kg" || unit === "pcs" ? 0 : 2)} ${unit}`.trim()
}

/** ₹ for a tile: ₹1.25 crore, ₹78.4 lakh, else ₹ with en-IN grouping. */
export function inrShort(value: unknown) {
  const n = Number(value) || 0
  if (Math.abs(n) >= 1_00_00_000) return { main: `₹${num(n / 1_00_00_000, 2)}`, unit: "crore" }
  if (Math.abs(n) >= 1_00_000) return { main: `₹${num(n / 1_00_000, 1)}`, unit: "lakh" }
  return { main: `₹${num(n)}`, unit: "" }
}

export function inrWords(value: unknown) {
  const short = inrShort(value)
  return `${short.main}${short.unit ? ` ${short.unit}` : ""}`
}

/** ₹ with 2 decimals, for tooltips and tables. */
export function inrExact(value: unknown) {
  const n = Number(value) || 0
  return `₹${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export function timeIst(iso?: string | null) {
  if (!iso) return ""
  const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`)
  if (Number.isNaN(at.getTime())) return ""
  return at.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" })
}

/** "18:31" today, "29 Nov, 17:05" on another day (IST). */
export function whenIst(iso?: string | null, todayIso?: string) {
  if (!iso) return "—"
  const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`)
  if (Number.isNaN(at.getTime())) return "—"
  const day = at.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })
  const time = timeIst(iso)
  if (todayIso && day === todayIso) return time
  return `${at.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" })}, ${time}`
}

export const TYPE_FILTERS = [
  { key: "ALL", label: "All" },
  { key: "PAPER", label: "Paper" },
  { key: "PARCHMENT", label: "Parchment" },
  { key: "ADHESIVE", label: "Adhesive" },
  { key: "PACKAGING", label: "Packaging" },
  { key: "FINISHED_GOODS", label: "Finished goods" },
] as const

export type TypeFilter = (typeof TYPE_FILTERS)[number]["key"]

export function matches(text: string, ...fields: Array<string | null | undefined>) {
  const needle = text.trim().toLowerCase()
  if (!needle) return true
  return fields.some((field) => String(field || "").toLowerCase().includes(needle))
}
