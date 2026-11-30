"use client"

/**
 * Oven batch time (30 Nov 2026, plan section 6). "Cycle hours per batch" is now "Oven batch time (hours)": from
 * loading the oven to unloading it, for one batch. The form shows the working under the fields and warns (amber,
 * never blocks) when the typed batches per shift do not fit the shift; the machine list shows the real average
 * from the floor log so the master can be corrected. The field stays cycle_time_hours in the database.
 */
import { useQuery } from "@tanstack/react-query"
import { AlertTriangle } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { api } from "@/lib/api"

/** One shift is 12 hours (production's shift rule). */
export const OVEN_SHIFT_HOURS = 12
export const OVEN_BATCH_TIME_LABEL = "Oven batch time (hours)"
export const OVEN_BATCH_TIME_HELP = "From loading the oven to unloading it, for one batch."

export type OvenBatchActual = { machine_id: string; batches: number; left_out: number; average_hours: number | null; shortest_hours?: number | null; longest_hours?: number | null }

const hours = (value: number) => `${Number.isInteger(value) ? value : Math.round(value * 10) / 10} h`
const whole = (value: number) => Math.round(value).toLocaleString("en-IN")

/**
 * "12 h shift ÷ 5.5 h = 2 batches × 120 bamboos per batch = 240 bamboos per shift" and, when the typed batches
 * per shift need more than the shift, "3 batches × 5.5 h = 16.5 h, more than the 12 h shift".
 */
export function ovenWorking(batchHours: number, bamboosPerBatch: number, typedBatches: number, shiftHours = OVEN_SHIFT_HOURS): { working: string; warning: string } {
  if (!(batchHours > 0)) return { working: "", warning: "" }
  const fit = Math.floor((shiftHours + 1e-9) / batchHours)
  const working = `${hours(shiftHours)} shift ÷ ${hours(batchHours)} = ${fit} ${fit === 1 ? "batch" : "batches"}${bamboosPerBatch > 0 ? ` × ${whole(bamboosPerBatch)} bamboos per batch = ${whole(fit * bamboosPerBatch)} bamboos per shift` : ""}`
  const need = typedBatches * batchHours
  const warning = typedBatches > 0 && need > shiftHours + 1e-9
    ? `${typedBatches} ${typedBatches === 1 ? "batch" : "batches"} × ${hours(batchHours)} = ${hours(need)}, more than the ${hours(shiftHours)} shift`
    : ""
  return { working, warning }
}

export function OvenWorking({ batchHours, bamboosPerBatch, typedBatches }: { batchHours: number; bamboosPerBatch: number; typedBatches: number }) {
  const { working, warning } = ovenWorking(batchHours, bamboosPerBatch, typedBatches)
  if (!working) return null
  return (
    <div className="space-y-1.5 md:col-span-3" data-testid="oven-working">
      <p className="text-[12.5px] leading-5 text-foreground">{working}</p>
      {warning ? (
        <p className="flex items-start gap-1.5 rounded-lg border border-signal-amber-line bg-card px-3 py-2 text-[12.5px] font-medium leading-5 text-signal-amber-ink" role="status" data-testid="oven-working-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{warning}. The planner still uses the batches per shift typed above; check the oven batch time or the batches.</span>
        </p>
      ) : null}
    </div>
  )
}

export function useOvenBatchActuals(days = 30, enabled = true) {
  const { activePlant } = useAuth()
  return useQuery({
    queryKey: ["oven-batch-times", activePlant, days],
    enabled: enabled && Boolean(activePlant && activePlant !== "ALL"),
    staleTime: 5 * 60_000,
    queryFn: async () => (await api.get<{ days: number; machines: Record<string, OvenBatchActual> }>("/api/production/machines/oven-batch-times", { params: { days } })).data,
  })
}

/** "Last 30 days: 5.9 h per batch (42 batches, from the oven log)". */
export function ovenActualText(actual: OvenBatchActual | undefined, days = 30): string {
  if (!actual || !actual.batches || actual.average_hours == null) return `Last ${days} days: no oven batches logged with start and end times`
  return `Last ${days} days: ${hours(actual.average_hours)} per batch (${actual.batches} ${actual.batches === 1 ? "batch" : "batches"}, from the oven log)`
}

export function OvenActual({ machineId, days = 30, className }: { machineId?: string | null; days?: number; className?: string }) {
  const query = useOvenBatchActuals(days, Boolean(machineId))
  if (!machineId) return null
  if (query.isLoading) return <p className={className} role="status">Reading the oven log…</p>
  if (query.isError) return <p className={className}>The oven log could not be read just now.</p>
  return <p className={className} data-testid="oven-actual">{ovenActualText(query.data?.machines?.[String(machineId)], days)}</p>
}
