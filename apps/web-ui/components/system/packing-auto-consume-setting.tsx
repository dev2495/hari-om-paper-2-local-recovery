"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Package } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { inventoryApi } from "@/lib/api"
import { personLabel } from "@/lib/people"
import { errorText } from "@/lib/stock-format"

/**
 * Packing auto-consumption (owner decision 3 Dec 2026). ON: every box packed at the Process step takes its box
 * (pcs), plastic sheet and fadda (kg) out of stock and the store cannot issue packing by hand. OFF (default):
 * the store issues packing to the floor and the month-end theory meets those issues.
 */
export function PackingAutoConsumeSetting({ plantId }: { plantId: string }) {
  const { user } = useAuth()
  const roles = new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  const canEdit = roles.has("Owner") || roles.has("Admin")
  const client = useQueryClient()
  const query = useQuery({ queryKey: ["packing-settings", plantId], queryFn: async () => (await inventoryApi.getPackingSettings(plantId)).data })
  const on = Boolean(query.data?.packing_auto_consume)
  const save = useMutation({
    mutationFn: (next: boolean) => inventoryApi.savePackingSettings({ packing_auto_consume: next }, plantId),
    onSuccess: () => client.invalidateQueries({ queryKey: ["packing-settings", plantId] }),
  })
  return (
    <section className="mt-3 rounded-lg border border-border bg-[hsl(var(--surface-2))] p-3" data-testid={`plant-packing-auto-${plantId}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-sm font-semibold"><Package className="h-4 w-4 text-muted-foreground" aria-hidden="true" />Packing auto-consumption</p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {on
              ? "ON: each packed box takes its box (pcs), plastic and fadda (kg) out of stock. The store does not issue packing by hand."
              : "OFF: the store issues packing to the floor; the month-end theory meets those issues."}
          </p>
        </div>
        {query.isLoading ? <div className="h-8 w-24 animate-pulse rounded-md bg-muted" /> : (
          <button
            type="button"
            role="switch"
            aria-checked={on}
            aria-label="Packing auto-consumption"
            disabled={!canEdit || save.isPending || query.isError}
            onClick={() => save.mutate(!on)}
            className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-full border transition-colors disabled:opacity-60 ${on ? "border-primary bg-primary" : "border-border bg-muted"}`}
            data-testid="packing-auto-toggle"
          >
            <span className={`inline-block h-5 w-5 rounded-full bg-card shadow transition-transform ${on ? "translate-x-6" : "translate-x-1"}`} />
          </button>
        )}
      </div>
      {query.isError ? <p className="mt-2 text-xs font-semibold text-signal-rose-ink">{errorText(query.error, "The setting could not be loaded.")}</p> : null}
      {save.isError ? <p className="mt-2 text-xs font-semibold text-signal-rose-ink">{errorText(save.error, "Not saved.")}</p> : null}
      <p className="mt-2 text-xs text-muted-foreground">
        {canEdit ? "Switch it at the start of a month so one month is counted one way." : "Only the Owner or Admin changes this."}
        {query.data?.updated_by ? ` Last set by ${personLabel(query.data.updated_by)}.` : ""}
      </p>
    </section>
  )
}
