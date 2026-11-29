"use client"

// New delivery (a dated PO called off from an open PO), plan 29 Nov 2026 step 3. One drawer for the purchase
// planner (a day, "Schedule" or a shortage dropped on a day), the open PO page and the GRN quick action
// ("Make dated PO from open PO", unscheduled, dated today). Lines pre-fill from the shortage (qty = short kg
// rounded up) and the spec from the open PO line; the rate comes from the open PO and only the Owner may
// change it. A live release check says in words when a call-off goes over the open PO: the Owner may go up
// to +10% with a reason; beyond that the open PO has to be amended first.

import Link from "next/link"
import { useEffect, useMemo, useRef, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { AlertTriangle, CalendarPlus, CheckCircle2, Info, Send } from "lucide-react"

import { Field, MessageBar, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import type { Notice } from "@/components/procurement/rm-calendar/detail-sheet"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { useCreateDatedOrder, useOpenOrder } from "@/hooks/use-open-orders"
import { openOrdersApi, type DatedLineInput, type OpenOrderLine, type OpenOrderSummary } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { businessDate } from "@/lib/business-date"
import { cn } from "@/lib/utils"

import { kg, longDate, money, rateKg, roundUpKg, useOpenOrderRoles } from "./parts"

const input = cn(fieldClass, "max-sm:h-11 tabular-nums")

type SpecKey = "width_mm" | "diameter_in" | "slitted_width_mm" | "gsm" | "bf" | "plybond" | "bulk" | "cobb"
type LineDraft = { lineId: string; include: boolean; qty: string; rate: string } & Record<SpecKey, string>

const SPEC_FIELDS: Array<{ key: SpecKey; label: string; unit?: string; step: string }> = [
  { key: "width_mm", label: "Width", unit: "mm", step: "0.1" },
  { key: "diameter_in", label: "Reel diameter", unit: "inch", step: "0.1" },
  { key: "slitted_width_mm", label: "Slitted width", unit: "mm", step: "0.1" },
  { key: "gsm", label: "GSM", step: "1" },
  { key: "bf", label: "BF", step: "0.1" },
  { key: "plybond", label: "Ply bond", step: "1" },
  { key: "bulk", label: "Bulk", step: "0.01" },
  { key: "cobb", label: "COBB", step: "1" },
]

const text = (value: unknown) => (value === null || value === undefined ? "" : String(value))
const numberOrNull = (value: string) => (value.trim() === "" || !Number.isFinite(Number(value)) ? null : Number(value))
/** Places typed after the point ("35.355" → 3). */
const places = (value: string) => (value.includes(".") ? value.split(".")[1].replace(/0+$/, "").length : 0)

function draftFor(line: OpenOrderLine, include: boolean, qty: number | null): LineDraft {
  const spec = line.spec || {}
  return {
    lineId: line.id,
    include,
    qty: qty && qty > 0 ? String(roundUpKg(qty)) : "",
    rate: text(line.rate),
    width_mm: text(line.width_mm),
    diameter_in: text(line.diameter_in),
    slitted_width_mm: text(line.width_mm),
    gsm: text(spec.gsm),
    bf: text(spec.bf),
    plybond: text(spec.plybond),
    bulk: text(spec.bulk),
    cobb: text(line.cobb ?? spec.cobb),
  }
}

/** Debounce a value (the release check runs once typing stops). */
function useDebounced<T>(value: T, delay = 400): T {
  const [shown, setShown] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setShown(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return shown
}

export type DeliveryPreset = { itemId?: string | null; qtyKg?: number | null; date?: string | null }

export function NewDeliveryDrawer({ open, onOpenChange, candidates, fixedOpenOrderId, preset, unscheduled = false, onDone }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Open POs to choose from (cheapest carrier of the grade first). Ignored when fixedOpenOrderId is set. */
  candidates?: Array<Pick<OpenOrderSummary, "id" | "open_po_no" | "supplier_name"> & { rate?: number | null; balance_kg?: number | null }>
  fixedOpenOrderId?: string | null
  preset?: DeliveryPreset | null
  /** GRN quick action: dated today, flagged unscheduled in the vendor report. */
  unscheduled?: boolean
  onDone: (notice: Notice) => void
}) {
  const roles = useOpenOrderRoles()
  const today = businessDate()
  const lastDay = useMemo(() => { const day = new Date(`${today}T00:00:00`); day.setDate(day.getDate() + 366); return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}` }, [today])
  const [pickedId, setPickedId] = useState("")
  const openOrderId = fixedOpenOrderId || pickedId || candidates?.[0]?.id || ""
  const detail = useOpenOrder(open ? openOrderId : null)
  const order = detail.data
  const [date, setDate] = useState(today)
  const [lines, setLines] = useState<LineDraft[]>([])
  const [notes, setNotes] = useState("")
  const [error, setError] = useState("")
  const requestId = useRef<string>("")
  const reason = useReasonChoice("OPEN_PO_AMEND", undefined, { enabled: open && roles.isOwner })
  const create = useCreateDatedOrder()
  const resetReason = reason.reset

  // Each opening starts fresh: a new request id, the preset date and the chosen open PO.
  useEffect(() => {
    if (!open) return
    requestId.current = crypto.randomUUID()
    setPickedId("")
    setDate(unscheduled ? today : preset?.date && preset.date >= today ? preset.date : today)
    setNotes("")
    setError("")
    resetReason()
  }, [open, preset?.date, unscheduled, today, resetReason])

  // Lines follow the open PO: the shortage grade is ticked with its short qty, the rest wait to be ticked.
  const filledFor = useRef("")
  useEffect(() => {
    if (!open) { filledFor.current = ""; return }
    if (!order || filledFor.current === order.id) return
    filledFor.current = order.id
    const presetLine = preset?.itemId ? order.lines.find((line) => line.item_id === preset.itemId) : undefined
    setLines(order.lines.map((line) => draftFor(line, presetLine ? line.id === presetLine.id : order.lines.length === 1, line.id === presetLine?.id ? preset?.qtyKg ?? null : null)))
  }, [open, order, preset?.itemId, preset?.qtyKg])

  const included = lines.filter((line) => line.include)
  const checkBody = useMemo(() => included.filter((line) => Number(line.qty) > 0).map((line) => ({ open_order_line_id: line.lineId, qty_kg: Number(line.qty) })), [included])
  const debounced = useDebounced(checkBody)
  const check = useQuery({
    queryKey: ["open-orders", "release-check", openOrderId, debounced],
    enabled: open && Boolean(openOrderId) && debounced.length > 0,
    retry: false,
    queryFn: () => openOrdersApi.releaseCheck(openOrderId, { lines: debounced }),
  })
  const settled = JSON.stringify(debounced) === JSON.stringify(checkBody) && !check.isFetching
  const release = settled ? check.data : undefined

  const byId = useMemo(() => Object.fromEntries((order?.lines || []).map((line) => [line.id, line])), [order])
  const setLine = (id: string, patch: Partial<LineDraft>) => setLines((current) => current.map((line) => (line.lineId === id ? { ...line, ...patch } : line)))
  const totalKg = included.reduce((sum, line) => sum + Number(line.qty || 0), 0)
  const totalValue = included.reduce((sum, line) => sum + Number(line.qty || 0) * Number(line.rate || 0), 0)
  const missingRate = included.some((line) => !(Number(line.rate) > 0))
  const needsReason = Boolean(release?.needs_owner_reason && !release.blocked)
  // The Owner may book another rate than the open PO's, with an OPEN_PO_AMEND reason (recorded on both POs).
  const rateDiffers = roles.isOwner && included.some((line) => numberOrNull(line.rate) !== null && Number(line.rate) !== Number(byId[line.lineId]?.rate ?? NaN))
  const askReason = roles.isOwner && (needsReason || rateDiffers)
  const reasonLabel = needsReason && rateDiffers ? "Why call off more than the open PO, at another rate"
    : rateDiffers ? "Why a rate other than the open PO's" : "Why call off more than the open PO"
  const blocked = Boolean(release?.blocked)
  const notActive = order && !order.can_call_off
  const mayBook = unscheduled ? roles.canCallOffAtGate : roles.canCallOff

  const problem = !order ? "" : notActive ? `${order.open_po_no} is ${order.status_label.toLowerCase()}: no new deliveries can be booked on it.`
    : !included.length ? "Tick at least one grade for this delivery."
    : included.some((line) => !(Number(line.qty) > 0)) ? "Enter the kg for every ticked grade."
    : included.some((line) => places(line.qty) > 3) ? "Kg take at most 3 decimals (grams)."
    : included.some((line) => places(line.rate) > 2) ? "A rate is in rupees and paise: at most 2 decimals."
    : !date ? "Pick the delivery date."
    : date > lastDay ? `Pick a delivery date within a year, by ${longDate(lastDay)}.`
    : ""

  async function save() {
    setError("")
    if (!order || problem) { setError(problem || "Pick an open PO first."); return }
    if (blocked) return
    if (askReason && !reason.validate()) return
    const body: DatedLineInput[] = included.map((line) => {
      const source = byId[line.lineId]
      const out: DatedLineInput = { open_order_line_id: line.lineId, qty_kg: Number(line.qty) }
      for (const field of SPEC_FIELDS) {
        if (field.key === "cobb") { if (line.cobb.trim()) out.cobb = line.cobb.trim(); continue }
        const value = numberOrNull(line[field.key])
        if (value !== null) out[field.key] = value
      }
      // Only the Owner sends a rate, and only when he changed it (others always get the open PO rate).
      if (roles.isOwner && numberOrNull(line.rate) !== null && Number(line.rate) !== Number(source?.rate ?? NaN)) out.rate = Number(line.rate)
      return out
    })
    try {
      const result = await create.mutateAsync({
        openOrderId: order.id,
        request_id: requestId.current,
        delivery_date: date,
        ...(unscheduled ? { unscheduled: true } : {}),
        ...(notes.trim() ? { notes: notes.trim() } : {}),
        ...(needsReason ? { over_release_reason_code: reason.value.code, ...(reason.value.note.trim() ? { over_release_reason_note: reason.value.note.trim() } : {}) } : {}),
        ...(rateDiffers ? { rate_reason_code: reason.value.code, ...(reason.value.note.trim() ? { rate_reason_note: reason.value.note.trim() } : {}) } : {}),
        lines: body,
      })
      const po = result.purchase_order
      onDone({
        tone: "success",
        text: result.message || `${po.po_no} booked for ${longDate(date)}. ${result.approved ? "Approved; send it to the vendor." : "It waits for the Owner's approval."}`,
        href: `/purchase/${po.id}`,
        linkText: `Open ${po.po_no}`,
      })
      onOpenChange(false)
    } catch (failure) {
      setError(apiErrorText(failure))
    }
  }

  const ownerWord = roles.isOwner ? "Book and approve" : "Send to the Owner"
  const nextWords = roles.isOwner
    ? "Booked by you, the dated PO is approved at once (when every line has a rate). Then send it to the vendor."
    : "The dated PO goes to the Owner's PO approvals. Once he approves it, the desk sends it to the vendor."

  return (
    <Sheet open={open} onOpenChange={onOpenChange} wide testId="new-delivery-drawer"
      eyebrow={<span className="inline-flex items-center gap-1"><CalendarPlus className="h-3.5 w-3.5" aria-hidden="true" />{unscheduled ? "Goods inward" : "Purchase planner"}</span>}
      title={unscheduled ? "Make dated PO from open PO" : "New delivery"}
      description={unscheduled ? "For material that came without a booked delivery. It is dated today and counted as unscheduled in the vendor on-time report." : "A dated PO called off from an open PO: exact grade, width, diameter, COBB, kg and the open PO rate."}
      footer={(
        <div className="space-y-2">
          {blocked ? (
            <p className="flex items-start gap-2 text-[12.5px] font-semibold text-signal-rose-ink" role="alert">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>Amend the open PO first.{order ? <> <Link href={`/purchase/open-orders/${order.id}`} className="underline underline-offset-2">Open {order.open_po_no}</Link></> : null}</span>
            </p>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-[12.5px] tabular-nums text-muted-foreground">{included.length} grade{included.length === 1 ? "" : "s"} · {kg(totalKg)}{totalValue > 0 ? ` · ${money(totalValue)}` : ""}{missingRate && included.length ? " · rate needed on a line" : ""}</p>
            <div className="flex w-full flex-wrap justify-end gap-2 sm:w-auto">
              <button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button>
              <button type="button" className={cn(primaryButton, "max-sm:flex-1")} disabled={!mayBook || !order || Boolean(problem) || blocked || create.isPending || (checkBody.length > 0 && !settled)} onClick={save} data-testid="new-delivery-save">
                {roles.isOwner ? <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> : <Send className="h-4 w-4" aria-hidden="true" />}
                {create.isPending ? "Booking…" : ownerWord}
              </button>
            </div>
          </div>
        </div>
      )}>
      <div className="space-y-4">
        {!mayBook ? <MessageBar tone="info">Booking deliveries is for the Planner, Store, plant head and Owner.</MessageBar> : null}
        {fixedOpenOrderId ? null : (
          <Field label="Open PO" hint={candidates?.length ? `${candidates.length} carr${candidates.length === 1 ? "ies" : "y"} this` : undefined}>
            {candidates?.length ? (
              <select className={cn(fieldClass, "max-sm:h-11")} value={openOrderId} onChange={(event) => { setPickedId(event.target.value); filledFor.current = "" }}>
                {candidates.map((row) => (
                  <option key={row.id} value={row.id}>{row.open_po_no} · {row.supplier_name}{row.rate !== undefined ? ` · ${rateKg(row.rate)}` : ""}{row.balance_kg !== undefined && row.balance_kg !== null ? ` · balance ${kg(row.balance_kg)}` : ""}</option>
                ))}
              </select>
            ) : <p className="rounded-lg border border-dashed border-border px-3 py-2 text-[12.5px] text-muted-foreground">No active open PO carries this. Make a one-off PO from Create purchase order.</p>}
          </Field>
        )}

        {detail.isLoading ? <p className="text-[12.5px] text-muted-foreground" role="status">Loading the open PO lines…</p> : null}
        {detail.isError ? <MessageBar tone="error">{apiErrorText(detail.error)}</MessageBar> : null}
        {notActive ? <MessageBar tone="error">{problem}</MessageBar> : null}

        {order ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Delivery date" hint={unscheduled ? "today · unscheduled" : undefined}>
                <input type="date" className={cn(fieldClass, "max-sm:h-11")} value={date} min={today} max={lastDay} disabled={unscheduled} onChange={(event) => setDate(event.target.value)} />
              </Field>
              <div className="rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2 text-[12.5px]">
                <p className="font-semibold text-foreground">{order.open_po_no} · {order.supplier_name}</p>
                <p className="text-muted-foreground">Balance {kg(order.balance_kg)} of {kg(order.total_qty_kg)}{order.valid_till ? ` · valid till ${longDate(order.valid_till)}` : ""}</p>
              </div>
            </div>

            <ul className="space-y-3" aria-label="Grades on this open PO">
              {lines.map((line) => {
                const source = byId[line.lineId]
                if (!source) return null
                const masterCobb = text(source.spec?.cobb)
                const cobbDiffers = line.include && masterCobb && line.cobb.trim() && line.cobb.trim() !== masterCobb
                const lineCheck = release?.lines.find((row) => row.open_order_line_id === line.lineId)
                return (
                  <li key={line.lineId} className={cn("rounded-xl border p-3", line.include ? "border-signal-cyan-line bg-card" : "border-border bg-[hsl(var(--surface-2))]")}>
                    <label className="flex min-h-11 cursor-pointer items-start gap-3 sm:min-h-0">
                      <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-[hsl(var(--primary))]" checked={line.include} onChange={(event) => setLine(line.lineId, { include: event.target.checked })} />
                      <span className="min-w-0">
                        <span className="block text-[13px] font-semibold text-foreground">{source.item_code} · {source.item_name}</span>
                        <span className="block text-[12px] tabular-nums text-muted-foreground">
                          {rateKg(source.rate)} · {source.qty_kg !== null ? `line balance ${kg(source.balance_kg)} of ${kg(source.qty_kg)}` : "no qty per grade"}
                        </span>
                      </span>
                    </label>
                    {line.include ? (
                      <div className="mt-3 space-y-3">
                        <div className="grid grid-cols-2 gap-3">
                          <Field label="Quantity · kg">
                            <input type="number" min="1" step="1" inputMode="decimal" className={input} value={line.qty} onChange={(event) => setLine(line.lineId, { qty: event.target.value })} aria-label={`${source.item_code} quantity in kg`} />
                          </Field>
                          <Field label="Rate · ₹ / kg" hint={roles.isOwner ? "you may change it" : "from the open PO"}>
                            <input type="number" min="0" step="0.01" inputMode="decimal" className={input} value={line.rate} readOnly={!roles.isOwner} disabled={!roles.isOwner}
                              onChange={(event) => setLine(line.lineId, { rate: event.target.value })} aria-label={`${source.item_code} rate in rupees per kg`} placeholder="Rate needed" />
                          </Field>
                        </div>
                        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                          {SPEC_FIELDS.map((field) => (
                            <label key={field.key} className="block min-w-0 space-y-1">
                              <span className="block truncate text-[12px] font-medium text-foreground/80">{field.label}{field.unit ? ` · ${field.unit}` : ""}</span>
                              <input type={field.key === "cobb" ? "text" : "number"} step={field.step} inputMode="decimal" className={cn(input, field.key === "cobb" && cobbDiffers && "border-signal-amber-line")}
                                value={line[field.key]} onChange={(event) => setLine(line.lineId, { [field.key]: event.target.value } as Partial<LineDraft>)}
                                aria-label={`${source.item_code} ${field.label}${field.unit ? ` in ${field.unit}` : ""}`} />
                            </label>
                          ))}
                        </div>
                        <p className="text-[12px] text-muted-foreground">Spec from the open PO line and the paper master. Prints on the PO as {source.description_rows?.[0] || "the grade"}.</p>
                        {cobbDiffers ? (
                          <p className="flex items-start gap-1.5 text-[12.5px] font-medium text-signal-amber-ink">
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                            COBB {line.cobb.trim()} differs from master band ({masterCobb}). Incoming QC still checks the master band; the PO prints {line.cobb.trim()}.
                          </p>
                        ) : null}
                        {lineCheck && lineCheck.over_kg > 0 ? <p className="text-[12.5px] font-medium text-signal-amber-ink">{kg(lineCheck.over_kg)} over this grade on the open PO.</p> : null}
                      </div>
                    ) : null}
                  </li>
                )
              })}
            </ul>

            <Field label="Note for the vendor" hint="optional">
              <input className={cn(fieldClass, "max-sm:h-11")} value={notes} onChange={(event) => setNotes(event.target.value)} maxLength={500} placeholder="e.g. Morning delivery, gate 2" />
            </Field>

            {check.isError && settled ? <MessageBar tone="error">The open PO balance could not be checked: {apiErrorText(check.error)}</MessageBar> : null}
            {release?.warnings.length ? (
              <div className={cn("space-y-1 rounded-lg border px-3 py-2 text-[12.5px] leading-5", blocked ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" : "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink")} role="status">
                {release.warnings.map((warning) => <p key={warning}>{warning}</p>)}
                {blocked ? <p className="font-semibold">{roles.isOwner ? "This is more than +10% over the open PO. Amend the open PO first." : "Only the Owner can call off more than the open PO. Ask him, or amend the open PO first."}</p> : null}
              </div>
            ) : release?.ok ? <p className="flex items-center gap-1.5 text-[12.5px] font-medium text-signal-emerald-ink"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />Within the open PO.</p> : null}
            {rateDiffers ? <p className="text-[12.5px] font-medium text-signal-amber-ink">You changed a rate: this delivery is booked at your rate and the open PO keeps its own. Say why below.</p> : null}
            {askReason ? (
              <ReasonPicker category="OPEN_PO_AMEND" label={reasonLabel} value={reason.value} onChange={reason.setValue} showErrors={reason.touched} compact testIdPrefix="delivery:over" />
            ) : null}

            <p className="flex items-start gap-2 rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2 text-[12.5px] leading-5 text-muted-foreground">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{nextWords}{missingRate && included.length ? " A line without a rate stays a draft until the rate is filled." : ""}</span>
            </p>
          </>
        ) : null}
        {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      </div>
    </Sheet>
  )
}
