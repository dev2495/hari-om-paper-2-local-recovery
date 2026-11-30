"use client"

/**
 * Masters › Vendors › a vendor › Materials this vendor supplies (30 Nov 2026, plan section 3), and the same
 * tick list on the "+ New vendor" form.
 *
 * Filter by type (Paper, Parchment, Adhesive, Packaging, Other), search, tick. "Add a whole grade" links every
 * material of a paper grade (e.g. Kraft 230 GSM) at once. Each linked row shows the last rate and the last
 * received date from this vendor's GRNs (read only) and an optional "vendor's name for it".
 */
import { useMemo, useState } from "react"
import { Link2, Plus, Trash2 } from "lucide-react"

import { useApp } from "@/context/AppContext"
import { useInventoryItems } from "@/hooks/use-inventory"
import {
  MATERIAL_FAMILIES,
  buyableItems,
  linkInput,
  materialFamily,
  materialLabel,
  paperGrades,
  useCanLinkMaterials,
  useLinkVendorMaterials,
  useRenameVendorMaterial,
  useUnlinkVendorMaterial,
  useVendorMaterials,
  type MaterialFamily,
  type StockItem,
} from "@/hooks/use-vendor-materials"
import { rateWithUnit } from "@/components/procurement/vendor-material-select"
import { shortDate } from "@/components/procurement/rm-calendar/format"
import type { VendorMaterialRow } from "@/lib/api-vendor-materials"
import { cn } from "@/lib/utils"

const fieldCls = "h-11 w-full min-w-0 rounded-md border border-input bg-card px-3 text-base text-foreground focus:border-signal-cyan-line focus:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:h-9 sm:text-[13px]"
const chipCls = (on: boolean) => cn("inline-flex min-h-11 items-center gap-1.5 rounded-full border px-3 text-[12.5px] font-semibold transition sm:min-h-8",
  on ? "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink" : "border-border bg-card text-muted-foreground hover:border-input")

function errorText(error: any): string {
  const detail = error?.response?.data?.detail
  return typeof detail === "string" ? detail : error?.message || "The change could not be saved. Try again."
}

function matches(item: { item_code?: string | null; name?: string | null; item_name?: string | null; vendor_item_name?: string | null }, needle: string) {
  if (!needle) return true
  return `${item.item_code || ""} ${item.name || item.item_name || ""} ${item.vendor_item_name || ""}`.toLowerCase().includes(needle)
}

/** Type chips with counts and the search box. */
function FamilyFilter({ counts, family, setFamily, search, setSearch, label }: {
  counts: Record<MaterialFamily, number>; family: MaterialFamily | "ALL"; setFamily: (value: MaterialFamily | "ALL") => void
  search: string; setSearch: (value: string) => void; label: string
}) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={`${label}: type`}>
        <button type="button" className={chipCls(family === "ALL")} aria-pressed={family === "ALL"} onClick={() => setFamily("ALL")}>All</button>
        {MATERIAL_FAMILIES.map((name) => (
          <button key={name} type="button" className={chipCls(family === name)} aria-pressed={family === name} onClick={() => setFamily(name)}>
            {name} <span className="tabular-nums">{counts[name] || 0}</span>
          </button>
        ))}
      </div>
      <input className={fieldCls} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search code or grade…" aria-label={`${label}: search code or grade`} />
    </div>
  )
}

function countByFamily<T>(rows: T[], typeOf: (row: T) => string | null | undefined): Record<MaterialFamily, number> {
  const counts = Object.fromEntries(MATERIAL_FAMILIES.map((name) => [name, 0])) as Record<MaterialFamily, number>
  for (const row of rows) counts[materialFamily(typeOf(row))] += 1
  return counts
}

/** Tick list of materials: used on the "+ New vendor" form and for "Link materials" on a vendor. */
export function MaterialTickList({ items, selected, onToggle, label = "Materials", emptyText = "No materials match." }: {
  items: StockItem[]; selected: Set<string>; onToggle: (item: StockItem, on: boolean) => void; label?: string; emptyText?: string
}) {
  const [family, setFamily] = useState<MaterialFamily | "ALL">("Paper")
  const [search, setSearch] = useState("")
  const counts = useMemo(() => countByFamily(items, (item) => item.type), [items])
  const needle = search.trim().toLowerCase()
  const shown = items.filter((item) => (family === "ALL" || materialFamily(item.type) === family) && matches(item, needle))
  return (
    <div className="space-y-2">
      <FamilyFilter counts={counts} family={family} setFamily={setFamily} search={search} setSearch={setSearch} label={label} />
      <ul className="max-h-64 divide-y divide-border overflow-y-auto rounded-lg border border-border bg-card" aria-label={label}>
        {shown.map((item) => {
          const on = selected.has(String(item.id))
          return (
            <li key={item.id}>
              <label className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 text-[13px] hover:bg-muted sm:min-h-9">
                <input type="checkbox" className="h-5 w-5 shrink-0 sm:h-4 sm:w-4" checked={on} onChange={(event) => onToggle(item, event.target.checked)} />
                <span className="min-w-0 flex-1 truncate font-medium text-foreground">{materialLabel(item)}</span>
                <span className="shrink-0 text-[11.5px] text-muted-foreground">{materialFamily(item.type)}</span>
              </label>
            </li>
          )
        })}
        {!shown.length ? <li className="px-3 py-4 text-center text-[12.5px] text-muted-foreground">{emptyText}</li> : null}
      </ul>
    </div>
  )
}

/** The create-form section: tick materials; they are linked right after the vendor is saved. */
export function NewVendorMaterials({ selected, onChange }: { selected: Set<string>; onChange: (next: Set<string>) => void }) {
  const itemsQuery = useInventoryItems()
  const items = useMemo(() => buyableItems(itemsQuery.data), [itemsQuery.data])
  if (itemsQuery.isLoading) return <p className="text-[12.5px] text-muted-foreground" role="status">Loading materials…</p>
  if (itemsQuery.isError) return <p className="text-[12.5px] text-signal-rose-ink" role="alert">Materials could not be loaded. Link them on the vendor after saving.</p>
  return (
    <div className="space-y-2" data-testid="new-vendor-materials">
      <MaterialTickList items={items} selected={selected} label="Materials this vendor supplies" emptyText="No materials of this type yet."
        onToggle={(item, on) => { const next = new Set(selected); if (on) next.add(String(item.id)); else next.delete(String(item.id)); onChange(next) }} />
      <p className="text-[11.5px] text-muted-foreground">{selected.size ? `${selected.size} ticked · linked when the vendor is created.` : "Optional. Purchase orders and manual GRNs list these first for this vendor."}</p>
    </div>
  )
}

/** Link the ticked materials of a new vendor (called after the vendor is created). */
export function useLinkNewVendorMaterials() {
  const itemsQuery = useInventoryItems()
  const link = useLinkVendorMaterials()
  return async (vendorId: string, selected: Set<string>) => {
    if (!selected.size) return
    const items = buyableItems(itemsQuery.data).filter((item) => selected.has(String(item.id)))
    if (items.length) await link.mutateAsync({ vendorId, items: items.map(linkInput), source: "HAND" })
  }
}

function VendorNameCell({ row, vendorId, canEdit }: { row: VendorMaterialRow; vendorId: string; canEdit: boolean }) {
  const rename = useRenameVendorMaterial()
  const { showToast } = useApp()
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(row.vendor_item_name || "")
  if (!editing) {
    return canEdit ? (
      <button type="button" className="inline-flex min-h-11 items-center text-left text-[12.5px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline sm:min-h-0"
        onClick={() => { setText(row.vendor_item_name || ""); setEditing(true) }}>
        {row.vendor_item_name ? <span className="text-foreground">{row.vendor_item_name}</span> : "+ Vendor's name for it"}
      </button>
    ) : <span className="text-[12.5px] text-foreground">{row.vendor_item_name || "—"}</span>
  }
  const save = async () => {
    try {
      await rename.mutateAsync({ vendorId, linkId: row.id, name: text })
      setEditing(false)
    } catch (caught) {
      showToast(errorText(caught), "error")
    }
  }
  return (
    <span className="flex items-center gap-1.5">
      <input className={cn(fieldCls, "sm:h-8")} value={text} maxLength={200} autoFocus aria-label={`Vendor's name for ${row.item_code}`}
        onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); save() } if (event.key === "Escape") setEditing(false) }} />
      <button type="button" className="erp-btn-secondary max-sm:h-11" disabled={rename.isPending} onClick={save}>Save</button>
    </span>
  )
}

/** The vendor page section (a tab in the vendor drawer). */
export function VendorMaterialsPanel({ vendor }: { vendor: { id: string; name?: string } }) {
  const { showToast } = useApp()
  const canEdit = useCanLinkMaterials()
  const query = useVendorMaterials(vendor.id)
  const itemsQuery = useInventoryItems()
  const link = useLinkVendorMaterials()
  const unlink = useUnlinkVendorMaterial()
  const items = useMemo(() => buyableItems(itemsQuery.data), [itemsQuery.data])
  const itemById = useMemo(() => new Map(items.map((item) => [String(item.id), item])), [items])
  const rows = useMemo(() => query.data?.items || [], [query.data])
  const [family, setFamily] = useState<MaterialFamily | "ALL">("ALL")
  const [search, setSearch] = useState("")
  const [adding, setAdding] = useState<null | "pick" | "grade">(null)
  const [ticked, setTicked] = useState<Set<string>>(new Set())
  const [grade, setGrade] = useState("")

  const linkedKeys = useMemo(() => new Set(rows.flatMap((row) => [String(row.item_id || ""), String(row.item_code || "").toUpperCase()])), [rows])
  const isLinked = (item: StockItem) => linkedKeys.has(String(item.id)) || linkedKeys.has(String(item.item_code || "").toUpperCase())
  const unlinkedItems = items.filter((item) => !isLinked(item))
  const grades = useMemo(() => paperGrades(items), [items])
  const familyOf = (row: VendorMaterialRow) => row.material_type || itemById.get(String(row.item_id || ""))?.type
  const counts = countByFamily(rows, familyOf)
  const needle = search.trim().toLowerCase()
  const shown = rows.filter((row) => (family === "ALL" || materialFamily(familyOf(row)) === family) && matches(row, needle))
  const fromHistory = rows.filter((row) => row.source === "HISTORY").length
  const receivedNotLinked = (query.data?.received_not_linked || []).filter((row) => row.item_id && itemById.has(String(row.item_id)))

  async function linkItems(list: StockItem[], done: string) {
    if (!list.length) return
    try {
      const result: any = await link.mutateAsync({ vendorId: vendor.id, items: list.map(linkInput), source: "HAND" })
      const added = Array.isArray(result?.linked) ? result.linked.length : list.length
      showToast(added ? `${added} ${added === 1 ? "material" : "materials"} ${done}` : "Already linked", "success")
      setAdding(null); setTicked(new Set()); setGrade("")
    } catch (caught) {
      showToast(errorText(caught), "error")
    }
  }

  async function remove(row: VendorMaterialRow) {
    try {
      await unlink.mutateAsync({ vendorId: vendor.id, linkId: row.id })
      showToast(`${row.item_code} unlinked`, "success")
    } catch (caught) {
      showToast(errorText(caught), "error")
    }
  }

  if (query.isLoading) return <p className="text-sm text-muted-foreground" role="status">Loading the vendor&rsquo;s materials…</p>
  if (query.isError) {
    return (
      <div className="space-y-2" role="alert">
        <p className="text-sm text-signal-rose-ink">The vendor&rsquo;s materials could not be loaded: {errorText(query.error)}</p>
        <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => query.refetch()}>Retry</button>
      </div>
    )
  }
  const selectedGrade = grades.find((row) => row.key === grade)
  return (
    <div className="space-y-3" data-testid="vendor-materials">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[12.5px] text-muted-foreground" data-testid="vendor-materials-summary">
          <strong className="text-foreground">{rows.length} linked</strong>{rows.length ? ` · ${fromHistory} from history, ${rows.length - fromHistory} by hand` : ""}
        </p>
        {canEdit ? (
          <div className="flex flex-wrap gap-2">
            <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => setAdding(adding === "pick" ? null : "pick")} aria-expanded={adding === "pick"}>
              <Plus className="h-4 w-4" aria-hidden="true" />Link materials
            </button>
            <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => setAdding(adding === "grade" ? null : "grade")} aria-expanded={adding === "grade"} data-testid="vendor-materials-add-grade">
              <Plus className="h-4 w-4" aria-hidden="true" />Add a whole grade
            </button>
          </div>
        ) : null}
      </div>

      {canEdit && receivedNotLinked.length ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] text-signal-amber-ink">
          <span>{receivedNotLinked.length} {receivedNotLinked.length === 1 ? "material was" : "materials were"} received from this vendor but {receivedNotLinked.length === 1 ? "is" : "are"} not linked: {receivedNotLinked.slice(0, 3).map((row) => row.item_code).join(", ")}{receivedNotLinked.length > 3 ? " …" : ""}</span>
          <button type="button" className="erp-btn-secondary max-sm:h-11" disabled={link.isPending}
            onClick={() => linkItems(receivedNotLinked.map((row) => itemById.get(String(row.item_id))!).filter(Boolean), "linked")}>
            <Link2 className="h-4 w-4" aria-hidden="true" />Link {receivedNotLinked.length === 1 ? "it" : "all"}
          </button>
        </div>
      ) : null}

      {adding === "pick" ? (
        <section className="space-y-2 rounded-xl border border-border bg-muted/50 p-3" aria-label="Link materials">
          <MaterialTickList items={unlinkedItems} selected={ticked} label="Materials to link" emptyText="Every material of this type is linked already."
            onToggle={(item, on) => setTicked((current) => { const next = new Set(current); if (on) next.add(String(item.id)); else next.delete(String(item.id)); return next })} />
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => { setAdding(null); setTicked(new Set()) }}>Cancel</button>
            <button type="button" className="erp-btn-primary max-sm:h-11" disabled={!ticked.size || link.isPending}
              onClick={() => linkItems(items.filter((item) => ticked.has(String(item.id))), "linked")}>
              {link.isPending ? "Linking…" : ticked.size ? `Link ${ticked.size} ${ticked.size === 1 ? "material" : "materials"}` : "Link materials"}
            </button>
          </div>
        </section>
      ) : null}

      {adding === "grade" ? (
        <section className="space-y-2 rounded-xl border border-border bg-muted/50 p-3" aria-label="Add a whole grade">
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium text-foreground/80">Paper grade</span>
            <select className={fieldCls} value={grade} onChange={(event) => setGrade(event.target.value)}>
              <option value="">{grades.length ? "Pick a grade" : "No paper grades in the material list yet"}</option>
              {grades.map((row) => {
                const done = row.items.filter(isLinked).length
                return <option key={row.key} value={row.key}>{row.label} · {row.items.length} {row.items.length === 1 ? "material" : "materials"}{done ? ` (${done} linked)` : ""}</option>
              })}
            </select>
          </label>
          {selectedGrade ? <p className="text-[12px] text-muted-foreground">Adds {selectedGrade.items.map((item) => item.item_code).join(", ")}.</p> : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => { setAdding(null); setGrade("") }}>Cancel</button>
            <button type="button" className="erp-btn-primary max-sm:h-11" disabled={!selectedGrade || link.isPending}
              onClick={() => selectedGrade && linkItems(selectedGrade.items.filter((item) => !isLinked(item)), `of ${selectedGrade.label} linked`)}>
              {link.isPending ? "Linking…" : "Add grade"}
            </button>
          </div>
        </section>
      ) : null}

      <FamilyFilter counts={counts} family={family} setFamily={setFamily} search={search} setSearch={setSearch} label="Linked materials" />
      {query.data && !query.data.facts_loaded && rows.length ? <p className="text-[12px] text-muted-foreground">Last rates could not be read from the GRNs just now.</p> : null}

      <div className="overflow-hidden rounded-lg border border-border">
        <div className="hidden grid-cols-[minmax(0,1.6fr)_minmax(0,1.2fr)_minmax(0,0.9fr)_minmax(0,0.8fr)_44px] gap-2 border-b border-border bg-muted/70 px-3 py-2 text-[11.5px] font-semibold text-muted-foreground sm:grid">
          <span>Material</span><span>Vendor&rsquo;s name</span><span>Last rate</span><span>Last received</span><span className="sr-only">Unlink</span>
        </div>
        <ul className="divide-y divide-border">
          {shown.map((row) => {
            const item = itemById.get(String(row.item_id || ""))
            return (
              <li key={row.id} className="grid grid-cols-[minmax(0,1fr)_44px] gap-x-2 gap-y-1 px-3 py-2 text-[13px] sm:grid-cols-[minmax(0,1.6fr)_minmax(0,1.2fr)_minmax(0,0.9fr)_minmax(0,0.8fr)_44px] sm:items-center">
                <span className="min-w-0">
                  <span className="block truncate font-medium text-foreground">{item ? materialLabel(item) : row.item_code}</span>
                  <span className="block text-[11.5px] text-muted-foreground">{row.source === "HISTORY" ? "From history" : row.source === "PROMPT" ? "Linked on a form" : "By hand"}</span>
                </span>
                <span className="col-start-2 row-start-1 flex justify-end sm:col-start-5">
                  {canEdit ? (
                    <button type="button" aria-label={`Unlink ${row.item_code}`} disabled={unlink.isPending} onClick={() => remove(row)}
                      className="grid h-11 w-11 place-items-center rounded-lg text-muted-foreground hover:bg-signal-rose-soft hover:text-signal-rose-ink disabled:opacity-40 sm:h-9 sm:w-9">
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  ) : null}
                </span>
                <span className="col-span-2 sm:col-span-1 sm:col-start-2 sm:row-start-1"><VendorNameCell row={row} vendorId={vendor.id} canEdit={canEdit} /></span>
                <span className="tabular-nums text-foreground sm:col-start-3 sm:row-start-1"><span className="text-[11.5px] text-muted-foreground sm:hidden">Last rate </span>{row.last_rate ? rateWithUnit(Number(row.last_rate), row.uom) : "—"}</span>
                <span className="text-foreground sm:col-start-4 sm:row-start-1"><span className="text-[11.5px] text-muted-foreground sm:hidden">Last received </span>{row.last_received_date ? shortDate(row.last_received_date) : "—"}</span>
              </li>
            )
          })}
          {!shown.length ? (
            <li className="px-3 py-6 text-center text-[12.5px] text-muted-foreground">
              {rows.length ? "No linked material matches." : "No materials linked yet. Purchase orders and manual GRNs show every material for this vendor until some are linked."}
            </li>
          ) : null}
        </ul>
      </div>
    </div>
  )
}
