"use client"

// New / edit open PO (R2, plan 29 Nov 2026 step 1): vendor, date, total kg (required), valid till, the
// paper lines (rate and qty optional; default width, diameter and COBB optional; the master spec is shown as
// a hint), the plant's terms (editable, numbered) and the special instruction. Raised by the Owner it is
// active at once; raised by anyone else it goes to the Owner's approval.

import Link from "next/link"
import { useEffect, useMemo, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { ArrowDown, ArrowUp, CheckCircle2, Info, Plus, Send, Trash2 } from "lucide-react"

import { Field, MessageBar, ProcurementShell, WorkPanel, areaClass, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { useInventoryItems } from "@/hooks/use-inventory"
import { useVendors } from "@/hooks/use-master-data"
import { useVendorMaterialScope } from "@/hooks/use-vendor-materials"
import { LastRateHint, NoLinksHint, NotSuppliedHint, VendorMaterialSelect } from "@/components/procurement/vendor-material-select"
import { useCreateOpenOrder, useOpenOrder, usePurchaseSettings, useUpdateOpenOrder } from "@/hooks/use-open-orders"
import type { OpenOrderInput } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { businessDate } from "@/lib/business-date"
import { cn } from "@/lib/utils"

import { kg, money, useOpenOrderRoles } from "./parts"

const input = cn(fieldClass, "max-sm:h-11")
const num = cn(input, "tabular-nums")

type LineDraft = { key: string; item_id: string; rate: string; qty_kg: string; width_mm: string; diameter_in: string; cobb: string; notes: string }
const emptyLine = (): LineDraft => ({ key: crypto.randomUUID(), item_id: "", rate: "", qty_kg: "", width_mm: "", diameter_in: "", cobb: "", notes: "" })
const text = (value: unknown) => (value === null || value === undefined ? "" : String(value))
const numberOrNull = (value: string) => (value.trim() === "" || !Number.isFinite(Number(value)) ? null : Number(value))

/** The paper master's spec for an item (qc_nominals keys: gsm, bf, ply_bond, bulk, cobb). */
function masterSpec(item: any): string {
  const nominals = (item?.qc_nominals && typeof item.qc_nominals === "object" ? item.qc_nominals : {}) as Record<string, unknown>
  const pick = (...keys: string[]) => keys.map((key) => nominals[key]).find((value) => value !== null && value !== undefined && value !== "")
  const parts = [
    pick("gsm") !== undefined ? `${pick("gsm")} GSM` : null,
    pick("bf") !== undefined ? `${pick("bf")} BF` : null,
    pick("ply_bond", "plybond") !== undefined ? `${pick("ply_bond", "plybond")} PB` : null,
    pick("bulk") !== undefined ? `${pick("bulk")} bulk` : null,
    pick("cobb") !== undefined ? `${pick("cobb")} COBB` : null,
  ].filter(Boolean)
  return parts.length ? `Master spec: ${parts.join(" · ")}` : "No spec in the paper master yet (Masters › Inward QC)"
}

export function OpenOrderForm({ orderId }: { orderId?: string }) {
  const router = useRouter()
  const roles = useOpenOrderRoles()
  const vendorsQuery = useVendors()
  const itemsQuery = useInventoryItems()
  const settings = usePurchaseSettings()
  const existingQuery = useOpenOrder(orderId)
  const existing = existingQuery.data
  const create = useCreateOpenOrder()
  const update = useUpdateOpenOrder()
  const requestId = useRef(crypto.randomUUID())

  const vendors: any[] = useMemo(() => (Array.isArray(vendorsQuery.data) ? vendorsQuery.data.filter((row: any) => row.is_active !== false) : []), [vendorsQuery.data])
  // Paper first (RAW_PAPER), then the other bought materials; never finished goods.
  const items: any[] = useMemo(() => {
    const list = Array.isArray(itemsQuery.data) ? itemsQuery.data.filter((item: any) => String(item.type) !== "FINISHED_GOOD" && item.is_active !== false) : []
    return [...list].sort((a, b) => Number(String(b.type) === "RAW_PAPER") - Number(String(a.type) === "RAW_PAPER") || String(a.item_code).localeCompare(String(b.item_code), undefined, { numeric: true }))
  }, [itemsQuery.data])
  const itemById = useMemo(() => Object.fromEntries(items.map((item) => [String(item.id), item])), [items])

  const [header, setHeader] = useState({ supplier_id: "", po_date: businessDate(), contact_person: "", total_qty_kg: "", valid_till: "", special_instruction: "", notes: "" })
  const [lines, setLines] = useState<LineDraft[]>([emptyLine()])
  const [terms, setTerms] = useState<string[]>([])
  const [touched, setTouched] = useState(false)
  const [error, setError] = useState("")

  // Terms start from the plant's template (System › Plants); an existing draft keeps its own.
  const termsFilled = useRef(false)
  useEffect(() => {
    if (termsFilled.current || orderId || !settings.data) return
    termsFilled.current = true
    setTerms(settings.data.terms || [])
  }, [settings.data, orderId])
  useEffect(() => {
    if (!existing) return
    termsFilled.current = true
    setHeader({ supplier_id: existing.supplier_id, po_date: existing.po_date, contact_person: existing.contact_person || "", total_qty_kg: text(existing.total_qty_kg),
      valid_till: existing.valid_till || "", special_instruction: existing.special_instruction || "", notes: existing.notes || "" })
    setLines(existing.lines.map((line) => ({ key: line.id, item_id: line.item_id, rate: text(line.rate), qty_kg: text(line.qty_kg), width_mm: text(line.width_mm), diameter_in: text(line.diameter_in), cobb: text(line.cobb), notes: line.notes || "" })))
    setTerms(existing.terms || [])
  }, [existing])

  const vendor = vendors.find((row) => String(row.id) === header.supplier_id)
  // The vendor's own materials first, "Show all" and the link prompt (30 Nov 2026, plan section 3).
  const materialScope = useVendorMaterialScope(header.supplier_id || null)
  const setLine = (key: string, patch: Partial<LineDraft>) => setLines((current) => current.map((line) => (line.key === key ? { ...line, ...patch } : line)))
  const total = Number(header.total_qty_kg || 0)
  const linesKg = lines.reduce((sum, line) => sum + Number(line.qty_kg || 0), 0)
  const value = lines.reduce((sum, line) => sum + Number(line.qty_kg || 0) * Number(line.rate || 0), 0)
  const chosen = lines.map((line) => line.item_id).filter(Boolean)
  const duplicate = chosen.find((id, index) => chosen.indexOf(id) !== index)

  const problems = [
    !header.supplier_id ? "Pick the vendor." : null,
    !(total > 0) ? "Enter the total quantity in kg." : null,
    lines.some((line) => !line.item_id) ? "Pick a material on every line, or remove the empty line." : null,
    duplicate ? `${itemById[duplicate]?.item_code || "A material"} is on two lines; one line per material.` : null,
    header.valid_till && header.valid_till < header.po_date ? "Valid till is before the PO date." : null,
    lines.some((line) => line.rate.trim() !== "" && !(Number(line.rate) >= 0)) ? "A rate cannot be below zero." : null,
  ].filter(Boolean) as string[]

  async function save() {
    setTouched(true)
    setError("")
    const supplierName = vendor?.name || (existing && existing.supplier_id === header.supplier_id ? existing.supplier_name : "")
    if (problems.length || !supplierName) return
    const body: OpenOrderInput = {
      supplier_id: header.supplier_id,
      supplier_name: supplierName,
      po_date: header.po_date,
      contact_person: header.contact_person.trim() || null,
      total_qty_kg: total,
      valid_till: header.valid_till || null,
      terms: terms.map((term) => term.trim()).filter(Boolean),
      special_instruction: header.special_instruction.trim() || null,
      notes: header.notes.trim() || null,
      lines: lines.map((line) => ({
        item_id: line.item_id,
        rate: numberOrNull(line.rate),
        qty_kg: numberOrNull(line.qty_kg),
        width_mm: numberOrNull(line.width_mm),
        diameter_in: numberOrNull(line.diameter_in),
        cobb: line.cobb.trim() || null,
        notes: line.notes.trim() || null,
      })),
    }
    try {
      const saved = orderId && existing
        ? await update.mutateAsync({ id: orderId, expected_version: existing.version, ...body })
        : await create.mutateAsync({ request_id: requestId.current, ...body })
      router.push(`/purchase/open-orders/${saved.id}?saved=1`)
    } catch (failure) {
      setError(apiErrorText(failure))
    }
  }

  if (orderId && existingQuery.isLoading) return <LoadingState label="Loading the open PO…" />
  if (orderId && existingQuery.isError) return <ErrorState title="The open PO could not be loaded" message={apiErrorText(existingQuery.error)} onRetry={() => existingQuery.refetch()} />
  if (orderId && existing && existing.status !== "DRAFT") {
    return <EmptyQueryState title={`${existing.open_po_no} is ${existing.status_label.toLowerCase()}`} message="Only a draft can be edited. An active open PO is changed with Amend (Owner) on its page."
      action={<Link className={secondaryButton} href={`/purchase/open-orders/${existing.id}`}>Open {existing.open_po_no}</Link>} />
  }

  const busy = create.isPending || update.isPending
  const ownerSaves = roles.isOwner && !orderId
  const saveWord = busy ? "Saving…" : ownerSaves ? "Save and activate" : orderId ? (roles.isOwner ? "Save changes" : "Save and send to the Owner") : "Send to the Owner"
  const next = ownerSaves
    ? "You are the Owner, so the open PO is active as soon as it is saved. Deliveries can then be booked from it on the purchase planner."
    : orderId && roles.isOwner
      ? "Your changes are saved on the draft. Approve it on its page to make it active."
      : "It goes to the Owner's approvals. Once he approves it, deliveries can be booked from it on the purchase planner. If he returns it, you see his reason and can edit it again."

  return (
    <ProcurementShell eyebrow={orderId && existing ? `${existing.open_po_no} · draft` : "Purchasing / open PO"} title={orderId ? "Edit open PO" : "New open PO"}
      description="The agreement with a vendor for the coming months: the grades, their rates and the total kg. Dated deliveries are booked from it later.">
      {touched && problems.length ? <MessageBar tone="error">{problems.join(" ")}</MessageBar> : null}
      {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      {existing?.approval_state === "REJECTED" && existing.rejection_reason ? <MessageBar tone="info">Returned by the Owner: {existing.rejection_reason}</MessageBar> : null}

      <WorkPanel title="Vendor and quantity" description="The number is given on save, from the plant's open PO series (System › Plants).">
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <Field label="Vendor">
            <select className={input} value={header.supplier_id} disabled={Boolean(orderId)} onChange={(event) => {
              const picked = vendors.find((row) => String(row.id) === event.target.value)
              setHeader({ ...header, supplier_id: event.target.value, contact_person: picked?.contact_name || picked?.contact_person || "" })
            }}>
              <option value="">{vendorsQuery.isLoading ? "Loading vendors…" : "Pick the vendor"}</option>
              {existing && !vendor ? <option value={existing.supplier_id}>{existing.supplier_name}</option> : null}
              {vendors.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </Field>
          <Field label="Contact person" hint="from the vendor master">
            <input className={input} value={header.contact_person} onChange={(event) => setHeader({ ...header, contact_person: event.target.value })} placeholder="e.g. Mr. Sundeepji" />
          </Field>
          <Field label="PO date">
            <input type="date" className={input} value={header.po_date} onChange={(event) => setHeader({ ...header, po_date: event.target.value })} />
          </Field>
          <Field label="Total quantity · kg" hint="required">
            <input type="number" min="1" step="1" inputMode="decimal" className={num} value={header.total_qty_kg} onChange={(event) => setHeader({ ...header, total_qty_kg: event.target.value })} placeholder="e.g. 150000" />
          </Field>
          <Field label="Valid till" hint="optional">
            <input type="date" className={input} min={header.po_date} value={header.valid_till} onChange={(event) => setHeader({ ...header, valid_till: event.target.value })} />
          </Field>
          <div className="rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2 text-[12.5px]">
            <p className="font-semibold text-foreground">Delivery to this plant</p>
            <p className="text-muted-foreground">{total > 0 ? `${kg(total)} in all` : "Total not set"}{linesKg > 0 ? ` · lines add up to ${kg(linesKg)}` : ""}</p>
            {total > 0 && linesKg > total ? <p className="font-medium text-signal-amber-ink">The lines add up to more than the total.</p> : null}
          </div>
        </div>
        {vendor ? <p className="mt-3 text-[12.5px] text-muted-foreground">GSTIN {vendor.gst_no || "not in the vendor master"}{vendor.city ? ` · ${vendor.city}` : ""}</p> : null}
      </WorkPanel>

      <WorkPanel title="Materials" description="One line per paper grade. Rate and quantity may stay blank (they print as –); a rate is needed before a dated PO from it is approved."
        action={<button type="button" className={secondaryButton} onClick={() => setLines((current) => [...current, emptyLine()])}><Plus className="h-4 w-4" aria-hidden="true" />Add material</button>}>
        <NoLinksHint scope={materialScope} className="mb-3" />
        {itemsQuery.isError ? <MessageBar tone="error">Materials could not be loaded: {apiErrorText(itemsQuery.error)}</MessageBar> : null}
        <div className="space-y-3">
          {lines.map((line, index) => {
            const item = itemById[line.item_id]
            return (
              <article key={line.key} className="rounded-xl border border-border bg-muted/50 p-3 sm:p-4">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <h3 className="text-[13.5px] font-semibold text-foreground">Line {index + 1}</h3>
                  <button type="button" aria-label={`Remove line ${index + 1}`} disabled={lines.length === 1} onClick={() => setLines((current) => current.filter((row) => row.key !== line.key))}
                    className="grid h-11 w-11 place-items-center rounded-lg text-muted-foreground hover:bg-signal-rose-soft hover:text-signal-rose-ink disabled:opacity-30 sm:h-9 sm:w-9"><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
                </div>
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_repeat(5,minmax(0,1fr))]">
                  <Field label="Material">
                    <VendorMaterialSelect scope={materialScope} items={items} vendorName={vendor?.name || existing?.supplier_name} className={input} value={line.item_id}
                      ariaLabel={`Line ${index + 1} material`} placeholder={itemsQuery.isLoading ? "Loading materials…" : "Pick the paper grade"}
                      optionLabel={(row) => `${row.item_code} · ${row.name}${String(row.type) === "RAW_PAPER" ? "" : ` (${String(row.type || "").replaceAll("_", " ").toLowerCase()})`}`}
                      onChange={(itemId) => setLine(line.key, { item_id: itemId })} />
                    <NotSuppliedHint scope={materialScope} item={item} vendorName={vendor?.name || existing?.supplier_name} />
                  </Field>
                  <Field label="Rate · ₹ / kg" hint="optional">
                    <input type="number" min="0" step="0.01" inputMode="decimal" className={num} value={line.rate} onChange={(event) => setLine(line.key, { rate: event.target.value })} aria-label={`Line ${index + 1} rate in rupees per kg`} placeholder="–" />
                    <LastRateHint scope={materialScope} itemId={line.item_id} />
                  </Field>
                  <Field label="Quantity · kg" hint="optional">
                    <input type="number" min="0" step="1" inputMode="decimal" className={num} value={line.qty_kg} onChange={(event) => setLine(line.key, { qty_kg: event.target.value })} aria-label={`Line ${index + 1} quantity in kg`} placeholder="–" />
                  </Field>
                  <Field label="Width · mm" hint="default">
                    <input type="number" min="0" step="0.1" inputMode="decimal" className={num} value={line.width_mm} onChange={(event) => setLine(line.key, { width_mm: event.target.value })} aria-label={`Line ${index + 1} default width in mm`} />
                  </Field>
                  <Field label="Diameter · inch" hint="default">
                    <input type="number" min="0" step="0.1" inputMode="decimal" className={num} value={line.diameter_in} onChange={(event) => setLine(line.key, { diameter_in: event.target.value })} aria-label={`Line ${index + 1} default reel diameter in inch`} />
                  </Field>
                  <Field label="COBB" hint="default">
                    <input className={num} value={line.cobb} onChange={(event) => setLine(line.key, { cobb: event.target.value })} aria-label={`Line ${index + 1} default COBB`} />
                  </Field>
                </div>
                <div className="mt-2 flex flex-wrap items-baseline justify-between gap-2 text-[12px] text-muted-foreground">
                  <span>{item ? masterSpec(item) : "Pick a material to see its master spec."}</span>
                  {Number(line.qty_kg) > 0 && Number(line.rate) > 0 ? <span className="tabular-nums">{money(Number(line.qty_kg) * Number(line.rate))}</span> : null}
                </div>
              </article>
            )
          })}
        </div>
      </WorkPanel>

      <WorkPanel title="Terms and conditions" description="They print numbered on the open PO and on every dated PO from it. The plant's template is set in System › Plants."
        action={<button type="button" className={secondaryButton} onClick={() => setTerms((current) => [...current, ""])}><Plus className="h-4 w-4" aria-hidden="true" />Add term</button>}>
        {settings.isLoading && !orderId ? <p className="text-[12.5px] text-muted-foreground" role="status">Loading the plant&apos;s terms…</p> : null}
        {settings.isError && !orderId ? <MessageBar tone="info">The plant&apos;s terms could not be loaded; type them here.</MessageBar> : null}
        <ol className="space-y-2">
          {terms.map((term, index) => (
            <li key={index} className="flex items-start gap-2">
              <span className="mt-2.5 w-6 shrink-0 text-right text-[13px] font-semibold tabular-nums text-muted-foreground">{index + 1}.</span>
              <textarea rows={1} className={cn(areaClass, "min-h-11 sm:min-h-9")} value={term} onChange={(event) => setTerms((current) => current.map((row, at) => (at === index ? event.target.value : row)))} aria-label={`Term ${index + 1}`} />
              <div className="flex shrink-0 gap-1">
                <button type="button" aria-label={`Move term ${index + 1} up`} disabled={index === 0} onClick={() => setTerms((current) => { const copy = [...current]; [copy[index - 1], copy[index]] = [copy[index], copy[index - 1]]; return copy })}
                  className="grid h-11 w-9 place-items-center rounded-lg text-muted-foreground hover:bg-muted disabled:opacity-30 sm:h-9"><ArrowUp className="h-4 w-4" aria-hidden="true" /></button>
                <button type="button" aria-label={`Move term ${index + 1} down`} disabled={index === terms.length - 1} onClick={() => setTerms((current) => { const copy = [...current]; [copy[index + 1], copy[index]] = [copy[index], copy[index + 1]]; return copy })}
                  className="grid h-11 w-9 place-items-center rounded-lg text-muted-foreground hover:bg-muted disabled:opacity-30 sm:h-9"><ArrowDown className="h-4 w-4" aria-hidden="true" /></button>
                <button type="button" aria-label={`Remove term ${index + 1}`} onClick={() => setTerms((current) => current.filter((_, at) => at !== index))}
                  className="grid h-11 w-9 place-items-center rounded-lg text-muted-foreground hover:bg-signal-rose-soft hover:text-signal-rose-ink sm:h-9"><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
              </div>
            </li>
          ))}
          {!terms.length && !settings.isLoading ? <li className="text-[12.5px] text-muted-foreground">No terms. Add one, or set the plant template in System › Plants.</li> : null}
        </ol>
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <Field label="Special instruction" hint="prints in its own box">
            <textarea rows={2} className={areaClass} value={header.special_instruction} onChange={(event) => setHeader({ ...header, special_instruction: event.target.value })} />
          </Field>
          <Field label="Internal notes" hint="not printed">
            <textarea rows={2} className={areaClass} value={header.notes} onChange={(event) => setHeader({ ...header, notes: event.target.value })} />
          </Field>
        </div>
      </WorkPanel>

      <section className="sticky bottom-3 z-10 space-y-2 rounded-xl border border-border bg-card/95 p-4 shadow-lg backdrop-blur">
        <p className="flex items-start gap-2 text-[12.5px] leading-5 text-muted-foreground"><Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />{next}</p>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[13.5px] font-semibold tabular-nums text-foreground">{lines.length} material{lines.length === 1 ? "" : "s"} · {total > 0 ? kg(total) : "total not set"}{value > 0 ? ` · ${money(value)} on the lines with rate and qty` : ""}</p>
          <div className="flex w-full gap-2 sm:w-auto">
            <Link href={orderId ? `/purchase/open-orders/${orderId}` : "/purchase/open-orders"} className={cn(secondaryButton, "max-sm:flex-1")}>Cancel</Link>
            <button type="button" className={cn(primaryButton, "max-sm:flex-1")} disabled={busy || !roles.canCreate} onClick={save} data-testid="open-po-save">
              {ownerSaves ? <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> : <Send className="h-4 w-4" aria-hidden="true" />}{saveWord}
            </button>
          </div>
        </div>
      </section>
    </ProcurementShell>
  )
}
