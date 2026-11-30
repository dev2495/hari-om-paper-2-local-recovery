// 30 Nov 2026 Reports R0: report periods as pure date maths (no React), shared by the PeriodPicker, the
// useReportPeriod() hook and the tests. Days are "YYYY-MM-DD" in IST. The compare rule is the same as the
// analytics service's previous_period() (src/report_builder.py), so a tile's "vs Oct" names what the server
// actually compared with:
//   - a period that starts on the 1st: the same number of months before (a whole month → the whole month
//     before; 1–15 Dec → 1–15 Nov; 1 Oct–30 Nov → 1 Aug–30 Sep);
//   - any other period: the same number of days immediately before (7 days → the 7 days before).
import { todayIst } from "./format"

export type PeriodPreset = "today" | "7d" | "30d" | "this-month" | "last-month" | "quarter" | "3-months" | "custom"

export const PERIOD_PRESETS: Array<{ key: PeriodPreset; label: string; short: string }> = [
  { key: "today", label: "Today", short: "Today" },
  { key: "7d", label: "7 days", short: "7 d" },
  { key: "30d", label: "30 days", short: "30 d" },
  { key: "this-month", label: "This month", short: "Month" },
  { key: "last-month", label: "Last month", short: "Last mo" },
  { key: "quarter", label: "Quarter", short: "Qtr" },
  { key: "3-months", label: "3 months", short: "3 mo" },
  { key: "custom", label: "Custom", short: "Custom" },
]

/** The picker's buttons on every report (decision 2). "3-months" is offered where a page asks for it (Customer 360). */
export const DEFAULT_PRESETS: PeriodPreset[] = ["today", "7d", "30d", "this-month", "last-month", "quarter", "custom"]
export const DEFAULT_PRESET: PeriodPreset = "this-month"

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/
export const isDay = (value: unknown): value is string => typeof value === "string" && DAY_RE.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`))

const parts = (day: string) => {
  const [y, m, d] = day.split("-").map(Number)
  return { y, m, d }
}
const make = (y: number, m: number, d: number) => {
  const at = new Date(Date.UTC(y, m - 1, d))
  return at.toISOString().slice(0, 10)
}
export const lastDayOfMonth = (y: number, m: number) => new Date(Date.UTC(y, m, 0)).getUTCDate()
export function addDays(day: string, n: number): string {
  const { y, m, d } = parts(day)
  return make(y, m, d + n)
}
/** Same day n months away, clamped to the month's last day (31 Mar − 1 month → 28/29 Feb). */
export function addMonths(day: string, n: number): string {
  const { y, m, d } = parts(day)
  const index = y * 12 + (m - 1) + n
  const ny = Math.floor(index / 12)
  const nm = (index % 12) + 1
  return make(ny, nm, Math.min(d, lastDayOfMonth(ny, nm)))
}
export const daysBetween = (from: string, to: string) => Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000)
const isMonthEnd = (day: string) => {
  const { y, m, d } = parts(day)
  return d === lastDayOfMonth(y, m)
}

/** The dates of a preset on a given day (IST). */
export function presetRange(preset: PeriodPreset, today = todayIst()): { from: string; to: string } {
  const { y, m } = parts(today)
  switch (preset) {
    case "today":
      return { from: today, to: today }
    case "7d":
      return { from: addDays(today, -6), to: today }
    case "30d":
      return { from: addDays(today, -29), to: today }
    case "last-month": {
      const start = addMonths(make(y, m, 1), -1)
      const { y: py, m: pm } = parts(start)
      return { from: start, to: make(py, pm, lastDayOfMonth(py, pm)) }
    }
    case "quarter": {
      const firstMonth = Math.floor((m - 1) / 3) * 3 + 1
      return { from: make(y, firstMonth, 1), to: today }
    }
    case "3-months":
      return { from: addMonths(make(y, m, 1), -2), to: today }
    case "this-month":
    case "custom":
    default:
      return { from: make(y, m, 1), to: today }
  }
}

/** The period compared with (same rule as the server's previous_period). */
export function previousPeriod(from: string, to: string): { from: string; to: string } {
  const a = parts(from)
  if (a.d === 1) {
    const b = parts(to)
    const months = (b.y - a.y) * 12 + (b.m - a.m) + 1
    const start = addMonths(from, -months)
    const end = isMonthEnd(to) ? addDays(from, -1) : addMonths(to, -months)
    return { from: start, to: end < start ? start : end }
  }
  const length = daysBetween(from, to) + 1
  const end = addDays(from, -1)
  return { from: addDays(end, -(length - 1)), to: end }
}

const monthOf = (day: string) => MONTHS[parts(day).m - 1]
const isWholeMonth = (from: string, to: string) => {
  const a = parts(from)
  const b = parts(to)
  return a.d === 1 && a.y === b.y && a.m === b.m && isMonthEnd(to)
}

/** Short words for a range on a tile: "Oct", "29 Nov", "1–15 Oct", "24 Oct – 2 Nov", "Jul–Sep". */
export function shortRange(from: string, to: string, today = todayIst()): string {
  if (from === to) {
    if (to === addDays(today, -1)) return "yesterday"
    if (to === today) return "today"
    return `${parts(from).d} ${monthOf(from)}`
  }
  if (isWholeMonth(from, to)) return monthOf(from)
  const a = parts(from)
  const b = parts(to)
  if (a.d === 1 && isMonthEnd(to) && a.y === b.y) return `${monthOf(from)}–${monthOf(to)}`
  if (a.y === b.y && a.m === b.m) return `${a.d}–${b.d} ${monthOf(to)}`
  return `${a.d} ${monthOf(from)} – ${b.d} ${monthOf(to)}`
}

/** The tag a period figure carries ("Nov", "Today", "7 d", "Q3", "Period"). */
export function scopeTagLabel(preset: PeriodPreset, from: string, to: string, today = todayIst()): string {
  if (preset === "today" || (from === to && to === today)) return "Today"
  if (preset === "7d") return "7 d"
  if (preset === "30d") return "30 d"
  const a = parts(from)
  const b = parts(to)
  if (a.d === 1 && a.y === b.y && a.m === b.m) return monthOf(from)
  if (preset === "quarter") {
    // Indian financial year: Apr–Jun is Q1, so Oct–Dec is Q3.
    const fyQuarter = ((Math.floor((a.m - 1) / 3) + 3) % 4) + 1
    return `Q${fyQuarter}`
  }
  if (preset === "3-months") return "3 mo"
  return "Period"
}

export type ResolvedPeriod = {
  preset: PeriodPreset
  from: string
  to: string
  compareFrom: string
  compareTo: string
  /** "1–30 Nov 2026" style words are formatted by the frame (rangeWords); this is the preset name. */
  presetLabel: string
  /** The tag on period figures: "Nov", "Today", "7 d". */
  tag: string
  /** Words for the compare period on a tile: "Oct", "yesterday", "1–15 Oct". */
  compareLabel: string
  days: number
}

/** A period from the address (?period=&from=&to=), falling back to the page's default preset. */
export function resolvePeriod(query: { period?: string | null; from?: string | null; to?: string | null }, defaultPreset: PeriodPreset = DEFAULT_PRESET, today = todayIst()): ResolvedPeriod {
  const asked = String(query.period || "") as PeriodPreset
  let preset: PeriodPreset = PERIOD_PRESETS.some((entry) => entry.key === asked) ? asked : defaultPreset
  let from: string
  let to: string
  if (preset === "custom" || (!query.period && isDay(query.from) && isDay(query.to))) {
    if (isDay(query.from) && isDay(query.to)) {
      preset = "custom"
      ;[from, to] = query.from <= query.to ? [query.from, query.to] : [query.to, query.from]
    } else {
      preset = defaultPreset === "custom" ? DEFAULT_PRESET : defaultPreset
      ;({ from, to } = presetRange(preset, today))
    }
  } else {
    ;({ from, to } = presetRange(preset, today))
  }
  const previous = previousPeriod(from, to)
  return {
    preset,
    from,
    to,
    compareFrom: previous.from,
    compareTo: previous.to,
    presetLabel: PERIOD_PRESETS.find((entry) => entry.key === preset)?.label || "Custom",
    tag: scopeTagLabel(preset, from, to, today),
    compareLabel: shortRange(previous.from, previous.to, today),
    days: daysBetween(from, to) + 1,
  }
}

/** Bars per day up to 2 weeks, per week up to 3 months, per month beyond (plan: the report frame, Charts). */
export function granularityFor(from: string, to: string): "day" | "week" | "month" {
  const length = daysBetween(from, to) + 1
  if (length <= 14) return "day"
  if (length <= 92) return "week"
  return "month"
}
