// 30 Nov: Stock balances page state. Every filter lives in the URL query so links, reloads and Back keep it.
import type { RegisterRow } from "@/hooks/use-stock-register"
import type { StockTypeKey } from "@/hooks/use-stock-summary"

export const TYPE_CHIPS: Array<{ key: "ALL" | StockTypeKey; label: string }> = [
  { key: "ALL", label: "All" },
  { key: "PAPER", label: "Paper" },
  { key: "PARCHMENT", label: "Parchment" },
  { key: "ADHESIVE", label: "Adhesive" },
  { key: "PACKAGING", label: "Packaging" },
  { key: "FINISHED_GOODS", label: "Finished goods" },
  { key: "OTHER", label: "Other" },
]

export const STATES = [
  { key: "all", label: "All states" },
  { key: "usable", label: "Usable" },
  { key: "reserved", label: "Reserved" },
  { key: "qc", label: "QC pending" },
  { key: "hold", label: "On hold" },
  { key: "zero", label: "Zero stock" },
] as const
export type StateKey = (typeof STATES)[number]["key"]

export const SORTS = [
  { key: "value", label: "Value", numeric: true },
  { key: "qty", label: "Quantity on hand", numeric: true },
  { key: "name", label: "Name", numeric: false },
  { key: "cover", label: "Days of cover", numeric: true },
  { key: "moved", label: "Last movement", numeric: true },
  { key: "available", label: "Available", numeric: true },
] as const
export type SortKey = (typeof SORTS)[number]["key"]

export const MOVE_GROUPS = [
  { key: "all", label: "All" },
  { key: "receipt", label: "Receipts" },
  { key: "issue", label: "Issues" },
  { key: "return", label: "Returns" },
  { key: "transfer", label: "Transfers" },
  { key: "adjust", label: "Corrections" },
  { key: "dispatch", label: "Dispatch" },
] as const

export type Filters = {
  q: string
  type: "ALL" | StockTypeKey
  state: StateKey
  rack: string
  low: boolean
  /** "Has stock" is on by default; `zero=1` in the URL shows zero-stock rows too. */
  hasStock: boolean
  sort: SortKey
  dir: "asc" | "desc"
  flat: boolean
  item: string
  mtype: string
  mdir: "all" | "in" | "out"
  mfrom: string
  mto: string
  mq: string
}

const TYPE_KEYS = new Set(TYPE_CHIPS.map((chip) => chip.key))
const STATE_KEYS = new Set(STATES.map((s) => s.key))
const SORT_KEYS = new Set(SORTS.map((s) => s.key))
const GROUP_KEYS = new Set(MOVE_GROUPS.map((g) => g.key))
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/

export function readFilters(params: URLSearchParams | null): Filters {
  const get = (key: string) => params?.get(key) || ""
  const type = get("type").toUpperCase()
  const state = get("state").toLowerCase()
  const sort = get("sort").toLowerCase()
  const mtype = get("mtype").toLowerCase()
  const mdir = get("mdir").toLowerCase()
  return {
    q: get("q"),
    type: (TYPE_KEYS.has(type as Filters["type"]) ? type : "ALL") as Filters["type"],
    state: (STATE_KEYS.has(state as StateKey) ? state : "all") as StateKey,
    rack: get("rack"),
    low: get("low") === "1",
    hasStock: get("zero") !== "1" && state !== "zero",
    sort: (SORT_KEYS.has(sort as SortKey) ? sort : "value") as SortKey,
    dir: get("dir") === "asc" ? "asc" : get("dir") === "desc" ? "desc" : sort === "name" ? "asc" : "desc",
    flat: get("view") === "flat",
    item: get("item") || get("item_id"),
    mtype: GROUP_KEYS.has(mtype as (typeof MOVE_GROUPS)[number]["key"]) ? mtype : "all",
    mdir: mdir === "in" || mdir === "out" ? mdir : "all",
    mfrom: ISO_DAY.test(get("mfrom")) ? get("mfrom") : "",
    mto: ISO_DAY.test(get("mto")) ? get("mto") : "",
    mq: get("mq"),
  }
}

/** The query string for a set of filters; defaults are left out so links stay short. */
export function writeFilters(f: Filters): string {
  const out = new URLSearchParams()
  if (f.q.trim()) out.set("q", f.q.trim())
  if (f.type !== "ALL") out.set("type", f.type)
  if (f.state !== "all") out.set("state", f.state)
  if (f.rack) out.set("rack", f.rack)
  if (f.low) out.set("low", "1")
  if (!f.hasStock && f.state !== "zero") out.set("zero", "1")
  if (f.sort !== "value") out.set("sort", f.sort)
  const defaultDir = f.sort === "name" ? "asc" : "desc"
  if (f.dir !== defaultDir) out.set("dir", f.dir)
  if (f.flat) out.set("view", "flat")
  if (f.item) out.set("item", f.item)
  if (f.mtype !== "all") out.set("mtype", f.mtype)
  if (f.mdir !== "all") out.set("mdir", f.mdir)
  if (f.mfrom) out.set("mfrom", f.mfrom)
  if (f.mto) out.set("mto", f.mto)
  if (f.mq.trim()) out.set("mq", f.mq.trim())
  return out.toString()
}

export function activeFilterCount(f: Filters) {
  return [f.q.trim(), f.type !== "ALL", f.state !== "all", f.rack, f.low, !f.hasStock].filter(Boolean).length
}

export function hasAnyStock(row: RegisterRow) {
  return row.on_hand > 0.0005 || row.qc_pending > 0.0005 || row.hold > 0.0005
}

export function rowMatchesSearch(row: RegisterRow, needle: string) {
  const n = needle.trim().toLowerCase()
  if (!n) return true
  const fields = [row.item_code, row.name, row.grade, row.gsm ? `${row.gsm} gsm` : null, row.gsm ? String(row.gsm) : null, row.type_label]
  if (fields.some((field) => String(field || "").toLowerCase().includes(n))) return true
  return row.codes.some((code) => String(code || "").toLowerCase().includes(n))
}

/** Every filter except type: the type chips count what the other filters leave. */
export function rowPassesExceptType(row: RegisterRow, f: Filters) {
  if (!rowMatchesSearch(row, f.q)) return false
  if (f.hasStock && !hasAnyStock(row)) return false
  if (f.rack && !row.location_ids.includes(f.rack)) return false
  if (f.low && !row.low) return false
  switch (f.state) {
    case "usable":
      return row.usable > 0.0005
    case "reserved":
      return row.reserved > 0.0005
    case "qc":
      return row.qc_pending > 0.0005
    case "hold":
      return row.hold > 0.0005
    case "zero":
      return !hasAnyStock(row)
    default:
      return true
  }
}

export function rowPasses(row: RegisterRow, f: Filters) {
  return (f.type === "ALL" || row.type === f.type) && rowPassesExceptType(row, f)
}

function sortValue(row: RegisterRow, key: SortKey): number | string {
  switch (key) {
    case "value":
      return row.value_inr
    case "qty":
      return row.on_hand
    case "available":
      return row.usable
    case "cover":
      return row.cover_days === null ? Number.POSITIVE_INFINITY : row.cover_days
    case "moved":
      return row.last_movement_at ? Date.parse(row.last_movement_at) || 0 : 0
    default:
      return String(row.name || "").toLowerCase()
  }
}

export function sortRows(rows: RegisterRow[], key: SortKey, dir: "asc" | "desc") {
  const sign = dir === "asc" ? 1 : -1
  return [...rows].sort((a, b) => {
    const va = sortValue(a, key)
    const vb = sortValue(b, key)
    if (typeof va === "string" || typeof vb === "string") return String(va).localeCompare(String(vb)) * sign
    if (va === vb) return String(a.name || "").localeCompare(String(b.name || ""))
    return (va < vb ? -1 : 1) * sign
  })
}

export type UnitTotals = { unit: string; on_hand: number; usable: number; reserved: number; qc_pending: number; hold: number }

/** Subtotals kept per unit: kg and pcs are never added together. */
export function totalsByUnit(rows: RegisterRow[]): UnitTotals[] {
  const map = new Map<string, UnitTotals>()
  for (const row of rows) {
    const t = map.get(row.unit) || { unit: row.unit, on_hand: 0, usable: 0, reserved: 0, qc_pending: 0, hold: 0 }
    t.on_hand += row.on_hand
    t.usable += row.usable
    t.reserved += row.reserved
    t.qc_pending += row.qc_pending
    t.hold += row.hold
    map.set(row.unit, t)
  }
  return [...map.values()].sort((a, b) => a.unit.localeCompare(b.unit))
}

export function dayWords(iso?: string | null, withYear = false) {
  if (!iso) return "—"
  const at = new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T00:00:00+05:30` : /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`)
  if (Number.isNaN(at.getTime())) return "—"
  return at.toLocaleDateString("en-IN", { day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}), timeZone: "Asia/Kolkata" })
}

export function daysAgo(iso: string | null | undefined, todayIso: string) {
  if (!iso) return null
  const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`)
  if (Number.isNaN(at.getTime())) return null
  const day = at.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })
  const diff = Math.round((Date.parse(`${todayIso}T00:00:00Z`) - Date.parse(`${day}T00:00:00Z`)) / 86_400_000)
  return Number.isFinite(diff) ? Math.max(0, diff) : null
}
