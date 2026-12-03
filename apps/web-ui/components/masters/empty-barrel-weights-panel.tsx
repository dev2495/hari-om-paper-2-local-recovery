"use client"

import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { AlertTriangle, CheckCircle2, History, Package, Plus, Scale, Trash2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { useAuth } from "@/context/AuthContext"
import { useVendors } from "@/hooks/use-master-data"
import { inventoryApi } from "@/lib/api"
import { cn } from "@/lib/utils"

function currentIstMonth(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(new Date())
  const year = parts.find((p) => p.type === "year")?.value || "2026"
  const month = parts.find((p) => p.type === "month")?.value || "12"
  return `${year}-${month}`
}

function monthWords(ym: string): string {
  const [y, m] = ym.split("-").map(Number)
  if (!y || !m) return ym
  return new Date(y, m - 1, 1).toLocaleDateString("en-IN", { month: "short", year: "numeric" })
}

function parseSamples(raw: string): number[] {
  return raw
    .split(/[\s,;]+/)
    .map((token) => Number(token.trim()))
    .filter((num) => Number.isFinite(num) && num > 0)
}

function errorText(err: any, fallback = "Could not save.") {
  const detail = err?.response?.data?.detail
  if (typeof detail === "string") return detail
  if (Array.isArray(detail)) return detail.map((d: any) => d?.msg || String(d)).join("; ")
  return err?.message || fallback
}

export function EmptyBarrelWeightsPanel({ plantId: explicitPlantId }: { plantId?: string } = {}) {
  const { activePlant } = useAuth()
  const plantId = explicitPlantId || (activePlant && activePlant !== "ALL" ? String(activePlant) : undefined)
  const queryClient = useQueryClient()
  const vendorsQuery = useVendors()
  const vendors: any[] = useMemo(() => (Array.isArray(vendorsQuery.data) ? vendorsQuery.data : []), [vendorsQuery.data])

  const [month, setMonth] = useState(currentIstMonth)
  const [supplierFilter, setSupplierFilter] = useState("")
  const [notice, setNotice] = useState<{ tone: "success" | "error"; text: string } | null>(null)

  const weightsQuery = useQuery({
    queryKey: ["adhesive-empty-weights", plantId, month, supplierFilter],
    enabled: Boolean(plantId),
    queryFn: async () => (await inventoryApi.getAdhesiveEmptyWeights({ month, supplier_id: supplierFilter || undefined }, plantId)).data,
  })

  // Add barrel size modal state
  const [addOpen, setAddOpen] = useState(false)
  const [newSize, setNewSize] = useState({ supplier_id: "", container_label: "", nominal_net_kg: "", default_empty_weight_kg: "" })

  // Enter / edit monthly samples modal state
  const [weighTarget, setWeighTarget] = useState<any | null>(null)
  const [samplesText, setSamplesText] = useState("")
  const [weighNotes, setWeighNotes] = useState("")

  // History drawer/dialog
  const [historyTarget, setHistoryTarget] = useState<any | null>(null)
  const historyQuery = useQuery({
    queryKey: ["adhesive-empty-weight-history", plantId, historyTarget?.id],
    enabled: Boolean(plantId && historyTarget?.id),
    queryFn: async () => (await inventoryApi.getAdhesiveEmptyWeightHistory(historyTarget.id, plantId)).data,
  })

  const createType = useMutation({
    mutationFn: async () => {
      const vendor = vendors.find((v) => String(v.id) === newSize.supplier_id)
      if (!vendor) throw new Error("Choose a vendor")
      if (!newSize.container_label.trim()) throw new Error("Enter the barrel / container size label")
      return (await inventoryApi.createAdhesiveBarrelType({
        supplier_id: vendor.id,
        supplier_name: vendor.name,
        container_label: newSize.container_label.trim(),
        nominal_net_kg: newSize.nominal_net_kg ? Number(newSize.nominal_net_kg) : undefined,
        default_empty_weight_kg: newSize.default_empty_weight_kg ? Number(newSize.default_empty_weight_kg) : undefined,
      }, plantId)).data
    },
    onSuccess: (created) => {
      setAddOpen(false)
      setNewSize({ supplier_id: "", container_label: "", nominal_net_kg: "", default_empty_weight_kg: "" })
      setNotice({ tone: "success", text: `Added "${created.container_label}" for ${created.supplier_name}.` })
      void queryClient.invalidateQueries({ queryKey: ["adhesive-empty-weights"] })
      void queryClient.invalidateQueries({ queryKey: ["adhesive-barrel-types"] })
    },
    onError: (err) => setNotice({ tone: "error", text: errorText(err, "Could not add barrel size.") }),
  })

  const saveMonthlyWeight = useMutation({
    mutationFn: async () => {
      if (!weighTarget) throw new Error("No barrel size selected")
      const samples = parseSamples(samplesText)
      if (!samples.length) throw new Error("Enter at least one empty barrel weight in kg (e.g. 9.2, 9.4, 9.1)")
      return (await inventoryApi.upsertAdhesiveEmptyWeight({
        barrel_type_id: weighTarget.barrel_type.id,
        month,
        sample_weights: samples,
        notes: weighNotes.trim() || undefined,
      }, plantId)).data
    },
    onSuccess: (res) => {
      setWeighTarget(null)
      setSamplesText("")
      setWeighNotes("")
      setNotice({
        tone: "success",
        text: `Saved ${monthWords(month)} avg empty weight: ${res.entry.avg_empty_weight_kg} kg (${res.entry.sample_count} sample${res.entry.sample_count === 1 ? "" : "s"}) for ${res.barrel_type.supplier_name} · ${res.barrel_type.container_label}.`,
      })
      void queryClient.invalidateQueries({ queryKey: ["adhesive-empty-weights"] })
      void queryClient.invalidateQueries({ queryKey: ["incoming-bills"] })
    },
    onError: (err) => setNotice({ tone: "error", text: errorText(err, "Could not save monthly empty barrel weight.") }),
  })

  const disableType = useMutation({
    mutationFn: async (typeId: string) => (await inventoryApi.disableAdhesiveBarrelType(typeId, plantId)).data,
    onSuccess: () => {
      setNotice({ tone: "success", text: "Barrel size disabled." })
      void queryClient.invalidateQueries({ queryKey: ["adhesive-empty-weights"] })
      void queryClient.invalidateQueries({ queryKey: ["adhesive-barrel-types"] })
    },
    onError: (err) => setNotice({ tone: "error", text: errorText(err) }),
  })

  const data = weightsQuery.data
  const rows: any[] = Array.isArray(data?.items) ? data.items : []
  const parsedSamples = useMemo(() => parseSamples(samplesText), [samplesText])
  const liveAvg = parsedSamples.length ? parsedSamples.reduce((a, b) => a + b, 0) / parsedSamples.length : null

  if (!plantId) {
    return (
      <div className="rounded-xl border border-signal-amber-line bg-signal-amber-soft p-4 text-sm text-signal-amber-ink">
        Select a specific plant from the top plant switcher to configure vendor barrel sizes and monthly empty barrel weights.
      </div>
    )
  }

  return (
    <div className="space-y-4" data-testid="empty-barrel-weights-panel">
      <div className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Vendor empty barrel weights (monthly)</h2>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            Track each vendor&apos;s barrel / container sizes and record the monthly average empty container weight. Incoming QC subtracts this monthly tare from each barrel&apos;s gross scale weight to compute actual net kg.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
            Month
            <input
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              className="h-10 rounded-lg border border-input bg-background px-3 text-sm font-medium text-foreground"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
            Vendor
            <select
              value={supplierFilter}
              onChange={(e) => setSupplierFilter(e.target.value)}
              className="h-10 min-w-[180px] rounded-lg border border-input bg-background px-3 text-sm text-foreground"
            >
              <option value="">All vendors</option>
              {vendors.map((v) => (
                <option key={v.id} value={v.id}>{v.name}</option>
              ))}
            </select>
          </label>
          <Button className="mt-4 h-10" onClick={() => setAddOpen(true)} data-testid="add-barrel-type-btn">
            <Plus className="mr-1.5 h-4 w-4" /> Add barrel size
          </Button>
        </div>
      </div>

      {notice ? (
        <div
          className={cn(
            "flex items-center gap-2 rounded-lg border px-3.5 py-2.5 text-sm font-medium",
            notice.tone === "success"
              ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
              : "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink",
          )}
        >
          {notice.tone === "success" ? <CheckCircle2 className="h-4 w-4 shrink-0" /> : <AlertTriangle className="h-4 w-4 shrink-0" />}
          <span>{notice.text}</span>
        </div>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-border bg-card px-4 py-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Configured barrel sizes</p>
          <p className="mt-1 text-2xl font-semibold tabular-nums">{data?.total ?? 0}</p>
          <p className="text-xs text-muted-foreground">Across adhesive vendors in this plant</p>
        </div>
        <div className="rounded-xl border border-signal-emerald-line/60 bg-signal-emerald-soft/30 px-4 py-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-signal-emerald-ink">Set for {monthWords(month)}</p>
          <p className="mt-1 text-2xl font-semibold tabular-nums text-signal-emerald-ink">{data?.set_count ?? 0}</p>
          <p className="text-xs text-muted-foreground">Ready for QC gross-minus-tare check</p>
        </div>
        <div className={cn("rounded-xl border px-4 py-3", (data?.missing_count ?? 0) > 0 ? "border-signal-amber-line bg-signal-amber-soft/50" : "border-border bg-card")}>
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Missing for {monthWords(month)}</p>
          <p className={cn("mt-1 text-2xl font-semibold tabular-nums", (data?.missing_count ?? 0) > 0 && "text-signal-amber-ink")}>{data?.missing_count ?? 0}</p>
          <p className="text-xs text-muted-foreground">Weigh empty barrels before QC weigh-in</p>
        </div>
      </div>

      {weightsQuery.isLoading ? (
        <div className="rounded-xl border border-border bg-card p-6 text-sm text-muted-foreground">Loading barrel sizes and monthly weights…</div>
      ) : rows.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border bg-card p-8 text-center">
          <Package className="mx-auto h-8 w-8 text-muted-foreground" />
          <p className="mt-2 font-semibold text-foreground">No vendor barrel sizes configured yet</p>
          <p className="mt-1 text-sm text-muted-foreground">Add each adhesive vendor&apos;s container sizes (e.g. 200 kg HDPE Drum, 50 kg Carboy) and enter their monthly average empty weights.</p>
          <Button className="mt-4" onClick={() => setAddOpen(true)}>
            <Plus className="mr-1.5 h-4 w-4" /> Add first barrel size
          </Button>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <table className="w-full min-w-[820px] text-sm">
            <thead className="bg-muted/70 text-left text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="px-4 py-3 font-semibold">Vendor</th>
                <th className="px-3 py-3 font-semibold">Barrel / container size</th>
                <th className="px-3 py-3 text-right font-semibold">Nominal net</th>
                <th className="px-3 py-3 text-right font-semibold">{monthWords(month)} avg empty</th>
                <th className="px-3 py-3 font-semibold">Samples</th>
                <th className="px-3 py-3 text-right font-semibold">Prior month ref</th>
                <th className="px-3 py-3 font-semibold">Status</th>
                <th className="px-4 py-3 text-right font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((row) => {
                const bt = row.barrel_type
                const cur = row.current
                const prev = row.prior
                return (
                  <tr key={bt.id} className="hover:bg-muted/30">
                    <td className="px-4 py-3 font-medium text-foreground">{bt.supplier_name}</td>
                    <td className="px-3 py-3">
                      <span className="font-semibold text-foreground">{bt.container_label}</span>
                      <span className="block font-mono text-xs text-muted-foreground">{bt.container_code}</span>
                    </td>
                    <td className="px-3 py-3 text-right tabular-nums text-muted-foreground">
                      {bt.nominal_net_kg != null ? `${Number(bt.nominal_net_kg).toLocaleString("en-IN")} kg` : "—"}
                    </td>
                    <td className="px-3 py-3 text-right font-semibold tabular-nums text-foreground">
                      {cur ? `${Number(cur.avg_empty_weight_kg).toLocaleString("en-IN", { maximumFractionDigits: 3 })} kg` : "—"}
                    </td>
                    <td className="px-3 py-3 text-xs text-muted-foreground">
                      {cur ? (
                        <span>
                          {cur.sample_count} sample{cur.sample_count === 1 ? "" : "s"}
                          {cur.sample_weights?.length ? ` (${cur.sample_weights.join(", ")})` : ""}
                        </span>
                      ) : "Not weighed"}
                    </td>
                    <td className="px-3 py-3 text-right text-xs tabular-nums text-muted-foreground">
                      {prev ? `${Number(prev.avg_empty_weight_kg).toLocaleString("en-IN", { maximumFractionDigits: 3 })} kg (${monthWords(prev.month)})` : bt.default_empty_weight_kg != null ? `${bt.default_empty_weight_kg} kg (default)` : "—"}
                    </td>
                    <td className="px-3 py-3">
                      {row.status === "SET" ? (
                        <span className="inline-flex items-center gap-1 rounded-full border border-signal-emerald-line bg-signal-emerald-soft px-2.5 py-0.5 text-xs font-semibold text-signal-emerald-ink">
                          <CheckCircle2 className="h-3 w-3" /> Set
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full border border-signal-amber-line bg-signal-amber-soft px-2.5 py-0.5 text-xs font-semibold text-signal-amber-ink">
                          <AlertTriangle className="h-3 w-3" /> Missing
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <Button
                          size="sm"
                          variant={row.status === "SET" ? "outline" : "default"}
                          onClick={() => {
                            setWeighTarget(row)
                            setSamplesText(cur?.sample_weights?.length ? cur.sample_weights.join(", ") : "")
                            setWeighNotes(cur?.notes || "")
                          }}
                        >
                          <Scale className="mr-1 h-3.5 w-3.5" />
                          {row.status === "SET" ? "Update" : "Enter weight"}
                        </Button>
                        <Button size="sm" variant="ghost" title="Monthly history" onClick={() => setHistoryTarget(bt)}>
                          <History className="h-4 w-4" />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          title="Disable barrel size"
                          className="text-muted-foreground hover:text-signal-rose-ink"
                          onClick={() => {
                            if (window.confirm(`Disable "${bt.container_label}" for ${bt.supplier_name}? Past receipts keep their saved tare.`)) {
                              disableType.mutate(bt.id)
                            }
                          }}
                        >
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Add vendor barrel size dialog */}
      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add adhesive barrel / container size</DialogTitle>
            <DialogDescription>Configure each container size a vendor supplies (multiple sizes per vendor are supported).</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault()
              createType.mutate()
            }}
          >
            <label className="block space-y-1 text-sm">
              <span className="font-medium">Vendor *</span>
              <select
                required
                value={newSize.supplier_id}
                onChange={(e) => setNewSize({ ...newSize, supplier_id: e.target.value })}
                className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm"
              >
                <option value="">Select vendor</option>
                {vendors.map((v) => (
                  <option key={v.id} value={v.id}>{v.name}</option>
                ))}
              </select>
            </label>
            <label className="block space-y-1 text-sm">
              <span className="font-medium">Container / barrel size label *</span>
              <Input
                required
                placeholder="e.g. 200 kg Blue HDPE Drum, 50 kg Carboy, 25 kg Bucket"
                value={newSize.container_label}
                onChange={(e) => setNewSize({ ...newSize, container_label: e.target.value })}
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block space-y-1 text-sm">
                <span className="font-medium">Typical net adhesive weight (kg)</span>
                <Input
                  type="number"
                  step="0.001"
                  min="0.001"
                  placeholder="e.g. 200"
                  value={newSize.nominal_net_kg}
                  onChange={(e) => setNewSize({ ...newSize, nominal_net_kg: e.target.value })}
                />
              </label>
              <label className="block space-y-1 text-sm">
                <span className="font-medium">Typical empty container weight (kg)</span>
                <Input
                  type="number"
                  step="0.001"
                  min="0.001"
                  placeholder="e.g. 9.2"
                  value={newSize.default_empty_weight_kg}
                  onChange={(e) => setNewSize({ ...newSize, default_empty_weight_kg: e.target.value })}
                />
              </label>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setAddOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={createType.isPending}>{createType.isPending ? "Saving…" : "Save barrel size"}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Enter monthly avg empty barrel weight dialog */}
      <Dialog open={Boolean(weighTarget)} onOpenChange={(open) => { if (!open) setWeighTarget(null) }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Empty barrel weight · {monthWords(month)}</DialogTitle>
            <DialogDescription>
              {weighTarget?.barrel_type?.supplier_name} — <strong>{weighTarget?.barrel_type?.container_label}</strong>
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault()
              saveMonthlyWeight.mutate()
            }}
          >
            <label className="block space-y-1 text-sm">
              <span className="font-medium">Empty barrel scale weights in kg (enter 1 or more samples separated by comma or space) *</span>
              <textarea
                rows={3}
                required
                className="w-full rounded-lg border border-input bg-background px-3 py-2 font-mono text-sm"
                placeholder="e.g. 9.2, 9.4, 9.1, 9.3"
                value={samplesText}
                onChange={(e) => setSamplesText(e.target.value)}
              />
            </label>
            <div className="flex items-center justify-between rounded-lg border border-border bg-muted/50 px-3.5 py-2.5 text-sm">
              <span className="text-muted-foreground">Calculated {monthWords(month)} average ({parsedSamples.length} sample{parsedSamples.length === 1 ? "" : "s"})</span>
              <strong className="font-mono text-base text-foreground">{liveAvg != null ? `${liveAvg.toFixed(3)} kg` : "—"}</strong>
            </div>
            <label className="block space-y-1 text-sm">
              <span className="font-medium">Notes (optional)</span>
              <Input placeholder="e.g. Weighed 4 cleaned empty drums from Dec lot" value={weighNotes} onChange={(e) => setWeighNotes(e.target.value)} />
            </label>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setWeighTarget(null)}>Cancel</Button>
              <Button type="submit" disabled={saveMonthlyWeight.isPending || liveAvg == null}>
                {saveMonthlyWeight.isPending ? "Saving…" : "Save monthly avg"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Monthly history dialog */}
      <Dialog open={Boolean(historyTarget)} onOpenChange={(open) => { if (!open) setHistoryTarget(null) }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Empty barrel weight history</DialogTitle>
            <DialogDescription>
              {historyTarget?.supplier_name} · {historyTarget?.container_label}
            </DialogDescription>
          </DialogHeader>
          {historyQuery.isLoading ? (
            <p className="text-sm text-muted-foreground">Loading history…</p>
          ) : !(historyQuery.data?.history || []).length ? (
            <p className="text-sm text-muted-foreground">No monthly readings saved yet.</p>
          ) : (
            <div className="max-h-72 overflow-y-auto rounded-lg border border-border">
              <table className="w-full text-sm">
                <thead className="bg-muted text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2">Month</th>
                    <th className="px-3 py-2 text-right">Avg empty kg</th>
                    <th className="px-3 py-2">Samples</th>
                    <th className="px-3 py-2">Measured by</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {(historyQuery.data?.history || []).map((entry: any) => (
                    <tr key={entry.id}>
                      <td className="px-3 py-2 font-medium">{monthWords(entry.month)}</td>
                      <td className="px-3 py-2 text-right font-semibold tabular-nums">{Number(entry.avg_empty_weight_kg).toFixed(3)} kg</td>
                      <td className="px-3 py-2 text-xs text-muted-foreground">{entry.sample_weights?.join(", ") || entry.sample_count}</td>
                      <td className="px-3 py-2 text-xs text-muted-foreground">{entry.measured_by || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
