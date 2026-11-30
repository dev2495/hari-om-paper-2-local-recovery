// 30 Nov 2026 Reports R3 (Floor): small pure helpers shared by Production, Plan vs actual and Employee
// performance. One unit per figure: Winding and Oven count bamboos, Slitting, Process and Packing count pcs;
// wound and baked bamboos are never added together and bamboos never meet pcs.

export type FloorStage = "SLITTING" | "WINDER" | "OVEN" | "PROCESS" | "PACKING"

export const BAMBOO_STAGES = new Set(["WINDER", "OVEN"])

/** The unit word of a stage's output ("bamboos" at Winding and Oven, else "pcs"). */
export const stageUnit = (stage: unknown): "bamboos" | "pcs" => (BAMBOO_STAGES.has(String(stage || "").toUpperCase()) ? "bamboos" : "pcs")

/** The server's unit code ("bamboo" / "pcs") as a unit word. */
export const unitOf = (unit: unknown, stage?: unknown): "bamboos" | "pcs" => {
  const text = String(unit || "").toLowerCase()
  if (text.startsWith("bamboo")) return "bamboos"
  if (text === "pcs" || text === "pc") return "pcs"
  return stageUnit(stage)
}

const finite = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value)) ? Number(value) : null)

/** Sum of one key over rows (null when no row carries it: not measured, never 0). */
export function sumKey(rows: Array<Record<string, any>> | null | undefined, key: string): number | null {
  if (!Array.isArray(rows)) return null
  let seen = false
  let total = 0
  for (const row of rows) {
    const value = finite(row?.[key])
    if (value === null) continue
    seen = true
    total += value
  }
  return seen ? Math.round(total * 100) / 100 : null
}

/** a ÷ b as a percent with one decimal, null when b is 0 or missing. */
export function percentOf(part: unknown, whole: unknown): number | null {
  const a = finite(part)
  const b = finite(whole)
  if (a === null || b === null || b === 0) return null
  return Math.round((a * 1000) / b) / 10
}

/** The first figure that was measured (server key first, then a fallback worked out here). */
export function firstMeasured(...values: unknown[]): number | null {
  for (const value of values) {
    const n = finite(value)
    if (n !== null) return n
  }
  return null
}

/**
 * Bars per day that would be a thin spike: when only a few buckets carry anything (≤ 3 of 8 or more), the page
 * lists those days instead of drawing a mostly empty chart.
 */
export function fewActiveBuckets(rows: Array<Record<string, any>>, keys: string[], limit = 3): boolean {
  if (rows.length < 8) return false
  const active = rows.filter((row) => keys.some((key) => Number(row?.[key] || 0) !== 0)).length
  return active > 0 && active <= limit
}

/** Machine use's honest state (decision 10) when the server does not say it itself. */
export function machineUseState(runs: unknown, untimed: unknown): { measured: boolean | null; reason: string | null; hourGrid: boolean; timed: number | null } {
  const total = finite(runs)
  const without = finite(untimed)
  if (total === null || without === null) return { measured: null, reason: null, hourGrid: false, timed: null }
  const timed = Math.max(0, total - Math.min(without, total))
  if (total === 0) return { measured: false, reason: "No floor run in this period", hourGrid: false, timed: 0 }
  if (timed === 0) return { measured: false, reason: total === 1 ? "1 run has no start or end time" : `${total.toLocaleString("en-IN")} runs have no start or end time`, hourGrid: false, timed: 0 }
  return {
    measured: true,
    reason: without ? `${without.toLocaleString("en-IN")} of ${total.toLocaleString("en-IN")} runs have no times and are left out` : null,
    hourGrid: timed * 2 >= total,
    timed,
  }
}

/** "Not started at Process", "On a QC hold at Oven": a stopped card's reason in words with its stage. */
export function stoppedReason(reason: unknown, stageWord: string): string {
  const text = String(reason || "").trim()
  if (!text) return stageWord ? `Waiting at ${stageWord}` : "Waiting"
  if (/not started/i.test(text)) return stageWord ? `Not started at ${stageWord}` : "Not started"
  if (/hold/i.test(text)) return stageWord ? `On a QC hold at ${stageWord}` : "On a QC hold"
  return stageWord ? `${text} (${stageWord})` : text
}

/** "26/11/03" sorts before "26/11/20" (YY/MM/NN): the older card first. */
export const cardNumberKey = (value: unknown) => String(value || "~").replace(/\d+/g, (digits) => digits.padStart(6, "0"))

/** Shift code in words. */
export const shiftWords = (value: unknown) => (value ? String(value).replace(/^SHIFT_/, "Shift ") : "—")
