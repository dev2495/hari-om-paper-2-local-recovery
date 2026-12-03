"use client"

import { useMemo, useState } from "react"
import Link from "next/link"
import {
  ArrowRight,
  CheckCircle2,
  Loader2,
  Pencil,
  Plus,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Wrench,
} from "lucide-react"

import { MastersNav } from "@/components/master/masters-nav"
import { useAuth } from "@/context/AuthContext"
import {
  useCreateItem,
  useDeleteItem,
  useInventoryBalances,
  useInventoryItems,
  useUpdateItem,
} from "@/hooks/use-inventory"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { cn } from "@/lib/utils"

const SPARE_GROUPS = [
  "Bearings",
  "Belts & Chains",
  "Electrical",
  "Pneumatic / Hydraulic",
  "Lubricants & Oils",
  "Fasteners & Hardware",
  "Machine Spares",
  "General Consumables",
  "Other",
]

const BASE_UOMS = [
  { value: "PCS", label: "PCS (Pieces)" },
  { value: "KG", label: "KG (Kilograms)" },
  { value: "L", label: "L (Litres)" },
]

const INWARD_UOMS = [
  { value: "PCS", label: "PCS (Piece)" },
  { value: "KG", label: "KG (Kilogram)" },
  { value: "L", label: "L (Litre)" },
  { value: "BOX", label: "BOX" },
  { value: "PKT", label: "PKT (Packet)" },
  { value: "SET", label: "SET" },
  { value: "PAIR", label: "PAIR" },
  { value: "ROLL", label: "ROLL" },
  { value: "MTR", label: "MTR (Metre)" },
  { value: "DRUM", label: "DRUM" },
  { value: "CAN", label: "CAN" },
  { value: "BAG", label: "BAG" },
]

type SpareForm = {
  item_code: string
  name: string
  material_group: string
  uom: string
  inward_uom: string
  inward_to_base_factor: string
  qc_required: boolean
  unit_cost: string
}

const EMPTY_FORM: SpareForm = {
  item_code: "",
  name: "",
  material_group: "Machine Spares",
  uom: "PCS",
  inward_uom: "PCS",
  inward_to_base_factor: "1",
  qc_required: false,
  unit_cost: "",
}

export default function SparesMasterPage() {
  const { activePlant } = useAuth()
  const writeBlocked = activePlant === "ALL"

  const { data: items = [], isLoading } = useInventoryItems()
  const { data: balances = [] } = useInventoryBalances()
  const createItem = useCreateItem()
  const updateItem = useUpdateItem()
  const deleteItem = useDeleteItem()

  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null)
  const toast = {
    success: (text: string) => setNotice({ tone: "ok", text }),
    error: (text: string) => setNotice({ tone: "err", text }),
  }

  const [search, setSearch] = useState("")
  const [groupFilter, setGroupFilter] = useState("ALL")
  const [qcFilter, setQcFilter] = useState<"ALL" | "EXEMPT" | "REQUIRED">("ALL")
  const [dialogOpen, setDialogOpen] = useState(false)
  const [editing, setEditing] = useState<any | null>(null)
  const [form, setForm] = useState<SpareForm>(EMPTY_FORM)
  const [togglingId, setTogglingId] = useState<string | null>(null)

  const balanceMap = useMemo(() => {
    const m = new Map<string, number>()
    for (const b of Array.isArray(balances) ? balances : []) {
      m.set(String(b.item_id), Number(b.balance ?? b.available_qty ?? 0))
    }
    return m
  }, [balances])

  const spares = useMemo(
    () => (Array.isArray(items) ? items : []).filter((it: any) => String(it.type) === "OTHER"),
    [items],
  )

  const groups = useMemo(() => {
    const set = new Set<string>(SPARE_GROUPS)
    for (const s of spares) {
      if (s.material_group) set.add(String(s.material_group))
    }
    return Array.from(set)
  }, [spares])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return spares.filter((s: any) => {
      const qcReq = s.qc_required === true
      if (qcFilter === "EXEMPT" && qcReq) return false
      if (qcFilter === "REQUIRED" && !qcReq) return false
      if (groupFilter !== "ALL" && (s.material_group || "Other") !== groupFilter) return false
      if (q) {
        const hay = `${s.item_code} ${s.name} ${s.material_group || ""} ${s.uom} ${s.inward_uom || ""}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [spares, search, groupFilter, qcFilter])

  const openCreate = () => {
    setEditing(null)
    setForm(EMPTY_FORM)
    setDialogOpen(true)
  }

  const openEdit = (item: any) => {
    setEditing(item)
    setForm({
      item_code: item.item_code || "",
      name: item.name || "",
      material_group: item.material_group || "Machine Spares",
      uom: item.uom || "PCS",
      inward_uom: item.inward_uom || item.uom || "PCS",
      inward_to_base_factor: String(item.inward_to_base_factor ?? 1),
      qc_required: item.qc_required === true,
      unit_cost: item.unit_cost != null ? String(item.unit_cost) : "",
    })
    setDialogOpen(true)
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.item_code.trim() || !form.name.trim()) return
    const factorNum = Math.max(0.0001, Number(form.inward_to_base_factor) || 1)
    const sameUnit = form.inward_uom === form.uom
    const parsedCost = form.unit_cost.trim() ? Number(form.unit_cost) : undefined

    try {
      if (editing) {
        await updateItem.mutateAsync({
          id: editing.id,
          data: {
            name: form.name.trim(),
            material_group: form.material_group.trim() || "Other",
            inward_uom: form.inward_uom,
            inward_to_base_factor: sameUnit ? 1 : factorNum,
            qc_required: form.qc_required,
            ...(parsedCost !== undefined && Number.isFinite(parsedCost) ? { unit_cost: parsedCost, cost_source: "MANUAL" } : {}),
          },
        })
        toast.success(`Updated ${editing.item_code}`)
      } else {
        await createItem.mutateAsync({
          item_code: form.item_code.trim().toUpperCase(),
          name: form.name.trim(),
          type: "OTHER",
          tracking_mode: "BULK",
          uom: form.uom,
          inward_uom: form.inward_uom,
          inward_to_base_factor: sameUnit ? 1 : factorNum,
          qc_required: form.qc_required,
          material_group: form.material_group.trim() || "Other",
          reorder_level: 0,
          safety_stock: 0,
          lead_time_days: 0,
          ...(parsedCost !== undefined && Number.isFinite(parsedCost) ? { unit_cost: parsedCost, cost_source: "MANUAL" } : {}),
        })
        toast.success(`Created ${form.item_code.trim().toUpperCase()} — ready for PO & GRN`)
      }
      setDialogOpen(false)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || err?.message || "Could not save spare / consumable")
    }
  }

  const toggleQc = async (item: any) => {
    if (writeBlocked) return
    const nextQc = !(item.qc_required === true)
    setTogglingId(item.id)
    try {
      await updateItem.mutateAsync({
        id: item.id,
        data: { qc_required: nextQc },
      })
      toast.success(
        nextQc
          ? `${item.item_code}: Incoming QC enabled (uses QC parameter set & tolerances)`
          : `${item.item_code}: Exempt from Incoming QC (auto-unrestricted at GRN)`,
      )
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not update QC setting")
    } finally {
      setTogglingId(null)
    }
  }

  const exemptCount = spares.filter((s: any) => s.qc_required !== true).length
  const qcCount = spares.filter((s: any) => s.qc_required === true).length
  const sameUom = form.inward_uom === form.uom

  return (
    <div className="mx-auto max-w-7xl space-y-5 pb-16">
      <MastersNav />

      <header className="flex flex-col gap-4 rounded-2xl border border-border bg-card p-6 shadow-sm lg:flex-row lg:items-center lg:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Wrench className="h-5 w-5 text-primary" />
            <h1 className="text-2xl font-bold tracking-tight text-foreground">Spares, Consumables &amp; Other Master</h1>
          </div>
          <p className="max-w-3xl text-sm text-muted-foreground">
            Create spares, bearings, belts, lubricants, electricals and consumables with both{" "}
            <strong className="text-foreground">Base Stock UOM</strong> (PCS / KG / L) and{" "}
            <strong className="text-foreground">Inward Purchase UOM</strong> (BOX / PKT / SET / DRUM / PCS / KG).
            All items flow directly through Purchase Requisition → PO (OT) → GRN → Store Issue. Exempt from Incoming QC
            by default, togglable per item.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/masters/inward-qc?type=OTHER"
            className="erp-btn-secondary !h-10 text-xs"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            QC Tolerances (Other)
          </Link>
          <Link
            href="/quality/material-standards"
            className="erp-btn-secondary !h-10 text-xs"
          >
            QC Parameter Set
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
          <Button onClick={openCreate} disabled={writeBlocked} className="h-10">
            <Plus className="mr-1.5 h-4 w-4" />
            Add Spare / Consumable
          </Button>
        </div>
      </header>

      {/* KPI Strip */}
      {notice ? (
        <div
          className={cn(
            "flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs font-medium",
            notice.tone === "ok"
              ? "border-emerald-300 bg-emerald-50 text-emerald-900"
              : "border-rose-300 bg-rose-50 text-rose-900",
          )}
        >
          <span>{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-xs underline">
            Dismiss
          </button>
        </div>
      ) : null}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-xl border border-border bg-card p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Total Spares &amp; Other</p>
          <p className="mt-1 text-2xl font-bold tabular-nums text-foreground">{spares.length}</p>
        </div>
        <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/50 p-4 dark:border-emerald-900/50 dark:bg-emerald-950/20">
          <p className="text-xs font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
            QC Exempt (Default)
          </p>
          <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-950 dark:text-emerald-100">{exemptCount}</p>
        </div>
        <div className="rounded-xl border border-amber-200/80 bg-amber-50/50 p-4 dark:border-amber-900/50 dark:bg-amber-950/20">
          <p className="text-xs font-semibold uppercase tracking-wide text-amber-900 dark:text-amber-300">
            Incoming QC Enabled
          </p>
          <p className="mt-1 text-2xl font-bold tabular-nums text-amber-950 dark:text-amber-100">{qcCount}</p>
        </div>
        <div className="rounded-xl border border-border bg-card p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">With Pack Conversion</p>
          <p className="mt-1 text-2xl font-bold tabular-nums text-foreground">
            {spares.filter((s: any) => s.inward_uom && s.inward_uom !== s.uom).length}
          </p>
        </div>
      </div>

      {/* Filters & Table */}
      <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-muted/30 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2">
            {(["ALL", "EXEMPT", "REQUIRED"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => setQcFilter(mode)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-semibold transition",
                  qcFilter === mode
                    ? "border-primary bg-primary text-primary-foreground"
                    : "border-border bg-background text-muted-foreground hover:bg-muted",
                )}
              >
                {mode === "ALL" ? "All items" : mode === "EXEMPT" ? "QC Exempt" : "QC Required"}
              </button>
            ))}
            <select
              value={groupFilter}
              onChange={(e) => setGroupFilter(e.target.value)}
              className="h-8 rounded-lg border border-input bg-background px-2.5 text-xs font-medium text-foreground"
            >
              <option value="ALL">All categories</option>
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </select>
          </div>

          <div className="relative w-full sm:w-72">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search code, name, group…"
              className="h-9 pl-8 text-xs"
            />
          </div>
        </div>

        {isLoading ? (
          <div className="flex items-center justify-center gap-2 py-14 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading spares &amp; consumables…
          </div>
        ) : filtered.length === 0 ? (
          <div className="px-6 py-14 text-center">
            <Wrench className="mx-auto h-10 w-10 text-muted-foreground/60" />
            <p className="mt-3 text-sm font-semibold text-foreground">No spares or consumables yet</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Add your machine spares, bearings, belts, oil or consumables here so Purchase &amp; Stores can raise POs and GRNs.
            </p>
            {!writeBlocked ? (
              <Button size="sm" className="mt-4" onClick={openCreate}>
                <Plus className="mr-1.5 h-3.5 w-3.5" />
                Add First Spare / Consumable
              </Button>
            ) : null}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">Item Code &amp; Name</th>
                  <th className="px-3 py-3">Category</th>
                  <th className="px-3 py-3">Base → Inward UOM</th>
                  <th className="px-3 py-3 text-right">On Hand</th>
                  <th className="px-3 py-3">Incoming QC</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filtered.map((item: any) => {
                  const stock = balanceMap.get(String(item.id)) || 0
                  const qcReq = item.qc_required === true
                  const inwardUom = item.inward_uom || item.uom
                  const factor = Number(item.inward_to_base_factor || 1)
                  return (
                    <tr key={item.id} className="hover:bg-muted/20">
                      <td className="px-4 py-3">
                        <p className="font-mono text-sm font-bold text-foreground">{item.item_code}</p>
                        <p className="text-muted-foreground">{item.name}</p>
                      </td>
                      <td className="px-3 py-3">
                        <Badge variant="secondary" className="text-[11px]">
                          {item.material_group || "Other"}
                        </Badge>
                      </td>
                      <td className="px-3 py-3">
                        <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-foreground">
                          <span>Base: {item.uom}</span>
                          {inwardUom !== item.uom ? (
                            <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[11px] text-sky-900 dark:bg-sky-950/60 dark:text-sky-200">
                              Inward: 1 {inwardUom} = {factor} {item.uom}
                            </span>
                          ) : (
                            <span className="text-muted-foreground">· Inward: {inwardUom}</span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3 text-right font-semibold tabular-nums text-foreground">
                        {stock > 0 ? `${stock.toLocaleString("en-IN", { maximumFractionDigits: 2 })} ${item.uom}` : "—"}
                      </td>
                      <td className="px-3 py-3">
                        <button
                          type="button"
                          disabled={writeBlocked || togglingId === item.id}
                          onClick={() => void toggleQc(item)}
                          title="Click to toggle Incoming QC for this item"
                          className={cn(
                            "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition",
                            qcReq
                              ? "border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100"
                              : "border-emerald-300 bg-emerald-50 text-emerald-900 hover:bg-emerald-100",
                          )}
                        >
                          {togglingId === item.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : qcReq ? (
                            <ShieldAlert className="h-3 w-3" />
                          ) : (
                            <ShieldCheck className="h-3 w-3" />
                          )}
                          {qcReq ? "QC Required" : "QC Exempt"}
                        </button>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          {qcReq ? (
                            <Button asChild variant="outline" size="sm" className="h-8 text-xs">
                              <Link href="/masters/inward-qc?type=OTHER">QC Tolerances</Link>
                            </Button>
                          ) : null}
                          <Button variant="outline" size="sm" className="h-8 text-xs" disabled={writeBlocked} onClick={() => openEdit(item)}>
                            <Pencil className="mr-1 h-3 w-3" />
                            Edit
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-8 text-xs text-muted-foreground hover:text-rose-700"
                            disabled={writeBlocked || stock > 0}
                            title={stock > 0 ? "Issue stock to zero before disabling" : "Disable item"}
                            onClick={async () => {
                              try {
                                await deleteItem.mutateAsync(item.id)
                                toast.success(`${item.item_code} disabled`)
                              } catch (err: any) {
                                toast.error(err?.response?.data?.detail || "Could not disable")
                              }
                            }}
                          >
                            Disable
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
      </section>

      {/* Create / Edit Dialog */}
      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{editing ? `Edit ${editing.item_code}` : "Add Spare / Consumable"}</DialogTitle>
            <DialogDescription>
              Configure Base Stock UOM, Inward Purchase UOM (with conversion if bought in packs/boxes/drums), and
              whether Incoming QC is required.
            </DialogDescription>
          </DialogHeader>

          <form onSubmit={handleSave} className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-xs font-semibold text-foreground">Item Code</span>
                <Input
                  required
                  disabled={Boolean(editing)}
                  value={form.item_code}
                  onChange={(e) => setForm({ ...form, item_code: e.target.value.toUpperCase() })}
                  placeholder="e.g. SP-BRG-6205"
                  className="font-mono uppercase"
                />
              </label>
              <label className="space-y-1">
                <span className="text-xs font-semibold text-foreground">Category / Group</span>
                <input
                  list="spare-group-list"
                  value={form.material_group}
                  onChange={(e) => setForm({ ...form, material_group: e.target.value })}
                  className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                  placeholder="Bearings, Belts, Lubricants…"
                />
                <datalist id="spare-group-list">
                  {SPARE_GROUPS.map((g) => (
                    <option key={g} value={g} />
                  ))}
                </datalist>
              </label>
            </div>

            <label className="block space-y-1">
              <span className="text-xs font-semibold text-foreground">Item Name / Specification</span>
              <Input
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="e.g. SKF Ball Bearing 6205-2Z"
              />
            </label>

            {/* Base UOM + Inward UOM */}
            <div className="rounded-xl border border-border bg-muted/30 p-3.5 space-y-3">
              <p className="text-xs font-bold uppercase tracking-wide text-muted-foreground">Units of Measure (Stock &amp; Inward)</p>
              <div className="grid gap-3 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="text-xs font-semibold text-foreground">Base Stock UOM</span>
                  <select
                    disabled={Boolean(editing)}
                    value={form.uom}
                    onChange={(e) => {
                      const nextBase = e.target.value
                      setForm((prev) => ({
                        ...prev,
                        uom: nextBase,
                        inward_uom: prev.inward_uom === prev.uom ? nextBase : prev.inward_uom,
                      }))
                    }}
                    className="h-10 w-full rounded-md border border-input bg-background px-2.5 text-sm font-medium"
                  >
                    {BASE_UOMS.map((u) => (
                      <option key={u.value} value={u.value}>
                        {u.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="text-xs font-semibold text-foreground">Inward Purchase UOM</span>
                  <select
                    value={form.inward_uom}
                    onChange={(e) => setForm({ ...form, inward_uom: e.target.value })}
                    className="h-10 w-full rounded-md border border-input bg-background px-2.5 text-sm font-medium"
                  >
                    {INWARD_UOMS.map((u) => (
                      <option key={u.value} value={u.value}>
                        {u.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="text-xs font-semibold text-foreground">1 {form.inward_uom} = ? {form.uom}</span>
                  <Input
                    type="number"
                    step="any"
                    min="0.0001"
                    disabled={sameUom}
                    value={sameUom ? "1" : form.inward_to_base_factor}
                    onChange={(e) => setForm({ ...form, inward_to_base_factor: e.target.value })}
                    className="font-mono"
                  />
                </label>
              </div>
              <p className="text-xs text-muted-foreground">
                {sameUom
                  ? `Received and stocked directly in ${form.uom}.`
                  : `Receiving 1 ${form.inward_uom} at GRN automatically posts ${Number(form.inward_to_base_factor) || 1} ${form.uom} into stock.`}
              </p>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 sm:items-center">
              <label className="space-y-1">
                <span className="text-xs font-semibold text-foreground">Std. Rate / {form.uom} (₹, optional)</span>
                <Input
                  type="number"
                  step="any"
                  min="0"
                  value={form.unit_cost}
                  onChange={(e) => setForm({ ...form, unit_cost: e.target.value })}
                  placeholder="Optional"
                />
              </label>

              <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-border bg-card p-3">
                <input
                  type="checkbox"
                  checked={form.qc_required}
                  onChange={(e) => setForm({ ...form, qc_required: e.target.checked })}
                  className="mt-0.5 h-4 w-4 rounded border-input"
                />
                <div className="space-y-0.5">
                  <span className="block text-xs font-bold text-foreground">Require Incoming QC</span>
                  <span className="block text-[11px] text-muted-foreground">
                    Off by default (QC exempt). Turn ON to hold GRNs for QC using the Other QC parameter set &amp; tolerances.
                  </span>
                </div>
              </label>
            </div>

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setDialogOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={createItem.isPending || updateItem.isPending}>
                <CheckCircle2 className="mr-1.5 h-4 w-4" />
                {editing ? "Save Changes" : "Create Spare / Consumable"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
