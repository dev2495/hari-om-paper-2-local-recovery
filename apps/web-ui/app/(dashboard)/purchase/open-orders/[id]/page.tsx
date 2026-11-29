"use client"

// One open PO (R2, plan 29 Nov 2026): its facts and status, each grade with called off / received / balance,
// the dated POs called off from it, every event (who, when, why, before → after), and what each role may do:
// approve or return (Owner/Admin), edit a draft, amend (Owner/Admin, with a reason), short close or cancel
// (plant head, Owner), print the PDF and book a delivery.

import Link from "next/link"
import { Suspense, useEffect, useMemo, useState } from "react"
import { useParams, useRouter, useSearchParams } from "next/navigation"
import { Ban, CalendarPlus, CheckCircle2, ChevronDown, Clock3, FileDown, PencilLine, Plus, Trash2, Undo2, XCircle } from "lucide-react"

import { NewDeliveryDrawer } from "@/components/procurement/open-orders/delivery-drawer"
import { CallOffMeter, MeterLegend, OpenOrderStatusPill, Pill, istDateTime, kg, longDate, money, personName, rateKg, useOpenOrderRoles } from "@/components/procurement/open-orders/parts"
import { PoDocumentView } from "@/components/procurement/open-orders/po-document"
import { Field, MessageBar, ProcurementShell, WorkPanel, areaClass, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import type { Notice } from "@/components/procurement/rm-calendar/detail-sheet"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { useOpenOrder, useOpenOrderAction, useOpenOrderDocument } from "@/hooks/use-open-orders"
import { openOrdersApi, type AmendInput, type OpenOrderDetail, type OpenOrderEvent } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { cn } from "@/lib/utils"

const input = cn(fieldClass, "max-sm:h-11 tabular-nums")
const text = (value: unknown) => (value === null || value === undefined ? "" : String(value))
const numberOrNull = (value: string) => (value.trim() === "" || !Number.isFinite(Number(value)) ? null : Number(value))

export default function OpenOrderDetailPage() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Store", "GRN"]}>
      <Suspense fallback={<LoadingState label="Opening the open PO…" />}><OpenOrderDetailView /></Suspense>
    </RoleGate>
  )
}

type ReasonAction = "reject" | "short-close" | "cancel"

function OpenOrderDetailView() {
  const params = useParams<{ id: string }>()
  const search = useSearchParams()
  const router = useRouter()
  const roles = useOpenOrderRoles()
  const query = useOpenOrder(params.id)
  const order = query.data
  const action = useOpenOrderAction()
  const [notice, setNotice] = useState<Notice | null>(null)
  const [reasonAction, setReasonAction] = useState<ReasonAction | null>(null)
  const [amendOpen, setAmendOpen] = useState(false)
  const [deliveryOpen, setDeliveryOpen] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const documentQuery = useOpenOrderDocument(params.id, previewOpen)

  // Just saved from the form: say what happens next, once.
  useEffect(() => {
    if (!order || search.get("saved") !== "1") return
    setNotice(order.status === "ACTIVE"
      ? { tone: "success", text: `${order.open_po_no} is saved and active. Book deliveries from it on the purchase planner.`, href: "/purchase/scheduler", linkText: "Open the purchase planner" }
      : { tone: "success", text: `${order.open_po_no} is saved and waits for the Owner's approval. You will see it here as active once he approves it.` })
    router.replace(`/purchase/open-orders/${order.id}`, { scroll: false })
  }, [order, search, router])

  if (query.isLoading) return <LoadingState label="Loading the open PO…" />
  if (query.isError || !order) return <ErrorState title="The open PO could not be loaded" message={query.isError ? apiErrorText(query.error) : "It is not in this plant."} onRetry={() => query.refetch()} />

  const pending = order.status === "DRAFT" && order.approval_state === "PENDING"
  const mayApprove = roles.canDecide && pending
  const mayEdit = roles.canCreate && order.status === "DRAFT"
  const mayAmend = roles.canAmend && order.status === "ACTIVE"
  const mayShortClose = roles.canClose && order.status === "ACTIVE"
  const mayCancel = roles.canClose && ["DRAFT", "ACTIVE"].includes(order.status) && order.called_off_kg <= 0.0005 && order.dated_po_count === 0
  const mayBook = roles.canCallOff && order.can_call_off

  async function approve() {
    try {
      const saved = await action.mutateAsync({ kind: "approve", id: order!.id, version: order!.version })
      setNotice({ tone: "success", text: `${saved.open_po_no} approved. It is active; deliveries can be booked from it.` })
    } catch (failure) { setNotice({ tone: "error", text: apiErrorText(failure) }) }
  }

  return (
    <ProcurementShell eyebrow={`Open PO${order.revision_no > 1 ? ` · amendment ${order.revision_no - 1}` : ""}`} title={`${order.open_po_no} · ${order.supplier_name}`}
      description="The agreement with the vendor. Dated POs called off from it show below with what each has received."
      actions={<>
        {mayBook ? <button type="button" className={primaryButton} onClick={() => setDeliveryOpen(true)} data-testid="open-po-schedule"><CalendarPlus className="h-4 w-4" aria-hidden="true" />Schedule delivery</button> : null}
        {mayApprove ? <button type="button" className={primaryButton} disabled={action.isPending} onClick={approve} data-testid="open-po-approve"><CheckCircle2 className="h-4 w-4" aria-hidden="true" />Approve</button> : null}
        {mayApprove ? <button type="button" className={secondaryButton} onClick={() => setReasonAction("reject")}><Undo2 className="h-4 w-4" aria-hidden="true" />Return</button> : null}
        {mayEdit ? <Link href={`/purchase/open-orders/${order.id}/edit`} className={secondaryButton}><PencilLine className="h-4 w-4" aria-hidden="true" />Edit draft</Link> : null}
        {mayAmend ? <button type="button" className={secondaryButton} onClick={() => setAmendOpen(true)}><PencilLine className="h-4 w-4" aria-hidden="true" />Amend</button> : null}
        <a className={secondaryButton} href={openOrdersApi.pdfUrl(order.id)} target="_blank" rel="noreferrer"><FileDown className="h-4 w-4" aria-hidden="true" />Print PDF</a>
        {mayShortClose ? <button type="button" className={secondaryButton} onClick={() => setReasonAction("short-close")}><Ban className="h-4 w-4" aria-hidden="true" />Short close</button> : null}
        {mayCancel ? <button type="button" className={secondaryButton} onClick={() => setReasonAction("cancel")}><XCircle className="h-4 w-4" aria-hidden="true" />Cancel</button> : null}
      </>}>
      {notice ? (
        <MessageBar tone={notice.tone}>
          <span>{notice.text}</span>
          {notice.href ? <Link href={notice.href} className="ml-2 font-semibold underline underline-offset-2">{notice.linkText || "Open"}</Link> : null}
          <button type="button" className="ml-3 text-[12px] underline underline-offset-2 opacity-80" onClick={() => setNotice(null)}>Dismiss</button>
        </MessageBar>
      ) : null}
      <StatusNote order={order} isOwner={roles.isOwner} canDecide={roles.canDecide} />

      <section className="erp-panel grid gap-4 rounded-xl p-4 sm:p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]" aria-label="Open PO facts">
        <dl className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-[13px]">
          <dt className="text-muted-foreground">Status</dt><dd><OpenOrderStatusPill order={order} /></dd>
          <dt className="text-muted-foreground">Vendor</dt><dd className="break-words font-semibold text-foreground">{order.supplier_name}</dd>
          <dt className="text-muted-foreground">Contact</dt><dd className="break-words">{order.contact_person || "—"}</dd>
          <dt className="text-muted-foreground">PO date</dt><dd>{longDate(order.po_date)}</dd>
          <dt className="text-muted-foreground">Valid till</dt><dd>{order.valid_till ? <>{longDate(order.valid_till)}{order.expired ? <span className="ml-2 font-semibold text-signal-amber-ink">Expired</span> : null}</> : "No end date"}</dd>
          <dt className="text-muted-foreground">Made by</dt><dd>{order.created_by_name || personName(order.created_by)} · {istDateTime(order.created_at)}</dd>
          {order.approved_by ? <><dt className="text-muted-foreground">Approved by</dt><dd>{order.approved_by_name || personName(order.approved_by)}{order.approved_at ? ` · ${istDateTime(order.approved_at)}` : ""}</dd></> : null}
          {order.close_reason ? <><dt className="text-muted-foreground">{order.status === "CANCELLED" ? "Cancelled" : "Closed"}</dt><dd>{order.close_reason}{order.closed_by ? ` · ${personName(order.closed_by)}` : ""}{order.closed_at ? `, ${istDateTime(order.closed_at)}` : ""}</dd></> : null}
        </dl>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[["Total", kg(order.total_qty_kg)], ["Called off", kg(order.called_off_kg)], ["Received", kg(order.received_kg)], [order.balance_kg < 0 ? "Over by" : "Balance", kg(Math.abs(order.balance_kg))]].map(([label, value]) => (
              <div key={label} className="rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2">
                <p className="text-[11.5px] font-semibold text-muted-foreground">{label}</p>
                <p className={cn("text-[15px] font-semibold tabular-nums", label === "Over by" ? "text-signal-rose-ink" : "text-foreground")}>{value}</p>
              </div>
            ))}
          </div>
          <CallOffMeter total={order.total_qty_kg} calledOff={order.called_off_kg} received={order.received_kg} pending={order.pending_kg} balance={order.balance_kg} />
          <MeterLegend />
        </div>
      </section>

      <WorkPanel title="Grades" description="Each paper grade with its rate, its own quantity (if one was agreed) and what is called off and received.">
        <ul className="space-y-2 md:hidden">
          {order.lines.map((line) => (
            <li key={line.id} className="rounded-xl border border-border bg-card p-3">
              <p className="font-semibold text-foreground">{line.line_no}. {line.item_code} · {line.item_name}</p>
              <p className="mt-0.5 text-[12.5px]">{line.description_rows[0]}</p>
              {line.description_rows[1] ? <p className="text-[12.5px] text-muted-foreground">{line.description_rows[1]}</p> : null}
              <p className="mt-1 text-[12.5px] font-medium tabular-nums">{rateKg(line.rate)}{line.qty_kg === null ? " · no qty per grade" : ""}</p>
              <CallOffMeter className="mt-1.5" total={line.qty_kg} calledOff={line.called_off_kg} received={line.received_kg} pending={line.pending_kg} balance={line.balance_kg} />
            </li>
          ))}
        </ul>
        <div className="hidden overflow-x-auto md:block">
          <table className="w-full min-w-[820px] text-left text-[13px]">
            <thead className="border-b border-border text-[11.5px] uppercase tracking-[0.05em] text-muted-foreground">
              <tr><th scope="col" className="px-2 py-2 font-semibold">Sr.</th><th scope="col" className="px-2 py-2 font-semibold">Material</th><th scope="col" className="px-2 py-2 font-semibold">Description</th><th scope="col" className="px-2 py-2 text-right font-semibold">Rate</th><th scope="col" className="px-2 py-2 text-right font-semibold">Qty</th><th scope="col" className="px-2 py-2 font-semibold">Called off · received · balance</th></tr>
            </thead>
            <tbody>
              {order.lines.map((line) => (
                <tr key={line.id} className="border-b border-border align-top">
                  <td className="px-2 py-2.5 tabular-nums">{line.line_no}</td>
                  <td className="px-2 py-2.5"><p className="font-semibold text-foreground">{line.item_code}</p><p className="text-[12px] text-muted-foreground">{line.item_name}</p></td>
                  <td className="px-2 py-2.5"><p>{line.description_rows[0]}</p>{line.description_rows[1] ? <p className="text-[12.5px] text-muted-foreground">{line.description_rows[1]}</p> : null}</td>
                  <td className="whitespace-nowrap px-2 py-2.5 text-right tabular-nums">{rateKg(line.rate, "–")}</td>
                  <td className="whitespace-nowrap px-2 py-2.5 text-right tabular-nums">{kg(line.qty_kg)}</td>
                  <td className="min-w-[220px] px-2 py-2.5"><CallOffMeter total={line.qty_kg} calledOff={line.called_off_kg} received={line.received_kg} pending={line.pending_kg} balance={line.balance_kg} />{line.over_kg > 0 ? <p className="text-[12px] font-semibold text-signal-rose-ink">{kg(line.over_kg)} over this grade</p> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </WorkPanel>

      <WorkPanel title="Dated POs" description="Each delivery called off from this open PO. Its number continues the open PO's; vendors quote it on the invoice."
        action={mayBook ? <button type="button" className={secondaryButton} onClick={() => setDeliveryOpen(true)}><Plus className="h-4 w-4" aria-hidden="true" />Schedule delivery</button> : undefined}>
        {order.dated_pos.length ? (
          <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
            {order.dated_pos.map((po) => (
              <li key={po.id} className="grid gap-2 px-3 py-2.5 sm:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-center">
                <div className="min-w-0">
                  {/* 44 px tap target on a phone (the PO number is the link). */}
                  <Link href={`/purchase/${po.id}`} className="inline-flex min-h-11 items-center font-bold text-signal-teal-ink underline-offset-2 hover:underline sm:min-h-0">{po.po_no}</Link>
                  <p className="text-[12px] text-muted-foreground">{po.delivery_date ? `Delivery ${longDate(po.delivery_date)}` : "No delivery date"}{po.unscheduled ? " · unscheduled (made at the gate)" : ""}{po.after_valid_till ? " · after the valid-till date" : ""}</p>
                </div>
                <p className="text-[13px] tabular-nums">{kg(po.qty_kg)} · {money(po.amount)}</p>
                <p className="text-[12.5px] tabular-nums text-muted-foreground">
                  Received {kg(po.received_kg)}
                  {po.short_closed_kg > 0 ? ` · short-closed ${kg(po.short_closed_kg)} (back on the open PO)` : ""}
                  {po.moved_kg && po.moved_kg > 0 ? ` · ${kg(po.moved_kg)} moved into ${(po.moved_into || []).join(", ") || "an earlier delivery"} (one truck)` : ""}
                </p>
                <Pill tone={po.status_key === "moved" ? "slate" : ["RECEIVED"].includes(po.status) ? "emerald" : ["SUBMITTED", "DRAFT", "REJECTED"].includes(po.status) ? "amber" : ["CANCELLED", "SHORT_CLOSED"].includes(po.status) ? "slate" : "cyan"}>{po.status_word}</Pill>
              </li>
            ))}
          </ul>
        ) : <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-[13px] text-muted-foreground">{order.can_call_off ? "No delivery booked yet. Use Schedule delivery, or the purchase planner." : "No delivery was booked on this open PO."}</p>}
      </WorkPanel>

      <WorkPanel title="Terms and special instruction" description="As they print on the open PO and every dated PO from it.">
        <ol className="list-decimal space-y-0.5 pl-5 text-[13px] leading-6">{order.terms.map((term, index) => <li key={index}>{term}</li>)}</ol>
        {!order.terms.length ? <p className="text-[13px] text-muted-foreground">No terms.</p> : null}
        <p className="mt-3 text-[13px]"><span className="font-semibold">Special instruction:</span> {order.special_instruction || "—"}</p>
        {order.notes ? <p className="mt-1 text-[12.5px] text-muted-foreground">Internal notes: {order.notes}</p> : null}
      </WorkPanel>

      <details className="erp-panel group rounded-xl" open={previewOpen} onToggle={(event) => setPreviewOpen((event.currentTarget as HTMLDetailsElement).open)}>
        <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 px-4 py-3 text-[14px] font-semibold text-foreground sm:px-5">
          <ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden="true" />Print preview
          <span className="text-[12.5px] font-normal text-muted-foreground">what the vendor gets</span>
        </summary>
        <div className="px-3 pb-4 sm:px-5">
          {documentQuery.isLoading ? <LoadingState label="Preparing the document…" /> : null}
          {documentQuery.isError ? <ErrorState title="The document could not be prepared" message={apiErrorText(documentQuery.error)} onRetry={() => documentQuery.refetch()} /> : null}
          {documentQuery.data ? <PoDocumentView doc={documentQuery.data} /> : null}
        </div>
      </details>

      <WorkPanel title="History" description="Every step on this open PO: who, when (IST), why, and what changed.">
        <Timeline events={order.events} />
      </WorkPanel>

      <ReasonSheet order={order} action={reasonAction} onClose={() => setReasonAction(null)} onDone={setNotice} />
      {mayAmend ? <AmendSheet order={order} open={amendOpen} onOpenChange={setAmendOpen} onDone={setNotice} /> : null}
      {mayBook ? <NewDeliveryDrawer open={deliveryOpen} onOpenChange={setDeliveryOpen} fixedOpenOrderId={order.id} onDone={setNotice} /> : null}
    </ProcurementShell>
  )
}

function StatusNote({ order, isOwner, canDecide }: { order: OpenOrderDetail; isOwner: boolean; canDecide: boolean }) {
  if (order.status === "DRAFT" && order.approval_state === "PENDING") {
    return <MessageBar tone="info">{canDecide ? `${order.submitted_by_name || order.created_by_name || personName(order.submitted_by || order.created_by)} sent this open PO for approval. Approve it to make it active, or return it with a reason.` : "This open PO waits for the Owner's approval. No delivery can be booked on it until then."}</MessageBar>
  }
  if (order.status === "DRAFT" && order.approval_state === "REJECTED") {
    return <MessageBar tone="error">Returned by the Owner{order.rejection_reason ? `: ${order.rejection_reason}` : ""}. Edit the draft and send it again.</MessageBar>
  }
  if (order.status === "DRAFT") return <MessageBar tone="info">{isOwner ? "A draft. Approve it to make it active." : "A draft. Edit it and send it to the Owner."}</MessageBar>
  if (order.status === "ACTIVE" && order.expired) return <MessageBar tone="info">The valid-till date has passed: no new deliveries can be booked. The Owner can amend the date.</MessageBar>
  if (order.status === "CLOSED") return <MessageBar tone="info">Closed: no new deliveries can be booked. Dated POs already made stay as they are.</MessageBar>
  return null
}

const FIELD_WORDS: Record<string, string> = {
  rate: "Rate", qty_kg: "Qty", total_qty_kg: "Total", valid_till: "Valid till", width_mm: "Width", diameter_in: "Diameter", cobb: "COBB",
  contact_person: "Contact", special_instruction: "Special instruction", terms: "Terms", status: "Status", approval_state: "Approval",
}

function valueWords(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "–"
  if (Array.isArray(value)) return `${value.length} item${value.length === 1 ? "" : "s"}`
  if (typeof value === "object") return "changed"
  if (key === "rate") return rateKg(Number(value), "–")
  if (key.endsWith("_kg")) return kg(Number(value))
  if (key === "valid_till") return longDate(String(value))
  return String(value)
}

/** "Rate: ₹35.00 / kg → ₹35.35 / kg" for each field that differs (one level deep; line lists by line). */
function changeLines(before: any, after: any): string[] {
  if (!before || !after || typeof before !== "object" || typeof after !== "object") return []
  const out: string[] = []
  for (const key of Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))) {
    const a = before[key], b = after[key]
    if (JSON.stringify(a) === JSON.stringify(b)) continue
    if (key === "lines" && Array.isArray(a) && Array.isArray(b)) {
      b.forEach((line: any, index: number) => {
        const old = a.find((row: any) => row?.line_id && row.line_id === line?.line_id) || a[index] || {}
        changeLines(old, line).forEach((change) => out.push(`${line?.item_code || `Line ${index + 1}`} ${change.charAt(0).toLowerCase()}${change.slice(1)}`))
      })
      continue
    }
    if (["line_id", "id", "item_id", "item_code", "version", "updated_at"].includes(key)) continue
    out.push(`${FIELD_WORDS[key] || key.replaceAll("_", " ")}: ${valueWords(key, a)} → ${valueWords(key, b)}`)
  }
  return out
}

function Timeline({ events }: { events: OpenOrderEvent[] }) {
  if (!events.length) return <p className="text-[13px] text-muted-foreground">Nothing recorded yet.</p>
  return (
    <ol className="space-y-2">
      {events.map((event) => {
        // The server writes readable sentences with names; the field diff is only a fallback for old events.
        const changes = event.changes ? event.changes : changeLines(event.before, event.after)
        return (
          <li key={event.id} className="flex gap-3 rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2.5">
            <Clock3 className="mt-0.5 h-4 w-4 shrink-0 text-signal-cyan-ink" aria-hidden="true" />
            <div className="min-w-0 text-[13px]">
              <p className="font-semibold text-foreground">{event.label}{event.revision_no > 1 ? <span className="font-normal text-muted-foreground"> · amendment {event.revision_no - 1}</span> : null}</p>
              <p className="text-[12.5px] text-muted-foreground">{event.actor_name || personName(event.actor)} · {istDateTime(event.at)}</p>
              {event.reason_label || event.reason_code ? <p className="mt-0.5 break-words text-[12.5px]">Why: {event.reason_label || event.reason_code}{event.reason_note ? ` — ${event.reason_note}` : ""}</p> : null}
              {changes.length ? <ul className="mt-1 space-y-0.5 text-[12.5px] tabular-nums text-foreground/90">{changes.slice(0, 12).map((change, index) => <li key={index} className="break-words">{change}</li>)}</ul> : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

const REASON_COPY: Record<ReasonAction, { title: string; category: string; button: string; description: (order: OpenOrderDetail) => string; done: (order: OpenOrderDetail) => string }> = {
  reject: {
    title: "Return the open PO", category: "PURCHASE_REJECT", button: "Return with reason",
    description: () => "It goes back to the desk as a draft with your reason; they edit it and send it again.",
    done: (order) => `${order.open_po_no} returned with your reason.`,
  },
  "short-close": {
    title: "Short close the open PO", category: "PO_CLOSE", button: "Short close",
    description: (order) => `No new deliveries can be booked on it. The ${order.dated_po_count} dated PO${order.dated_po_count === 1 ? "" : "s"} already made stay as they are. Balance now ${kg(order.balance_kg)}.`,
    done: (order) => `${order.open_po_no} is closed. Dated POs already made are untouched.`,
  },
  cancel: {
    title: "Cancel the open PO", category: "PO_CLOSE", button: "Cancel open PO",
    description: () => "Nothing is called off from it, so it can be cancelled. It stays in the register as cancelled.",
    done: (order) => `${order.open_po_no} is cancelled.`,
  },
}

function ReasonSheet({ order, action, onClose, onDone }: { order: OpenOrderDetail; action: ReasonAction | null; onClose: () => void; onDone: (notice: Notice) => void }) {
  const copy = action ? REASON_COPY[action] : null
  const reason = useReasonChoice(copy?.category || "PO_CLOSE", undefined, { enabled: Boolean(action) })
  const mutation = useOpenOrderAction()
  const [error, setError] = useState("")
  const resetReason = reason.reset
  useEffect(() => { if (action) { resetReason(); setError("") } }, [action, resetReason])
  async function confirm() {
    if (!action || !copy || !reason.validate()) return
    try {
      await mutation.mutateAsync({ kind: action, id: order.id, version: order.version, reason: { reason_code: reason.value.code, ...(reason.value.note.trim() ? { reason_note: reason.value.note.trim() } : {}) } })
      onDone({ tone: "success", text: copy.done(order) })
      onClose()
    } catch (failure) { setError(apiErrorText(failure)) }
  }
  return (
    <Sheet open={Boolean(action)} onOpenChange={(open) => { if (!open) onClose() }} title={copy?.title || ""} eyebrow={`${order.open_po_no} · ${order.supplier_name}`} description={copy?.description(order)}
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={onClose}>Keep it</button><button type="button" className={primaryButton} disabled={mutation.isPending} onClick={confirm}>{mutation.isPending ? "Saving…" : copy?.button}</button></div>}>
      <div className="space-y-3">
        {copy ? <ReasonPicker category={copy.category} value={reason.value} onChange={reason.setValue} showErrors={reason.touched} testIdPrefix={`open-po:${action}`} /> : null}
        {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      </div>
    </Sheet>
  )
}

type AmendLine = { line_id: string; item: string; rate: string; qty_kg: string; width_mm: string; diameter_in: string; cobb: string }

function AmendSheet({ order, open, onOpenChange, onDone }: { order: OpenOrderDetail; open: boolean; onOpenChange: (open: boolean) => void; onDone: (notice: Notice) => void }) {
  const reason = useReasonChoice("OPEN_PO_AMEND", undefined, { enabled: open })
  const mutation = useOpenOrderAction()
  const start = useMemo(() => ({
    total: text(order.total_qty_kg), valid_till: order.valid_till || "", contact: order.contact_person || "", special: order.special_instruction || "", terms: order.terms,
    lines: order.lines.map((line): AmendLine => ({ line_id: line.id, item: `${line.item_code} · ${line.item_name}`, rate: text(line.rate), qty_kg: text(line.qty_kg), width_mm: text(line.width_mm), diameter_in: text(line.diameter_in), cobb: text(line.cobb) })),
  }), [order])
  const [draft, setDraft] = useState(start)
  const [error, setError] = useState("")
  const resetReason = reason.reset
  useEffect(() => { if (open) { setDraft(start); resetReason(); setError("") } }, [open, start, resetReason])
  const setLine = (id: string, patch: Partial<AmendLine>) => setDraft((current) => ({ ...current, lines: current.lines.map((line) => (line.line_id === id ? { ...line, ...patch } : line)) }))

  const body: Omit<AmendInput, "expected_version" | "reason_code"> = useMemo(() => {
    const out: Omit<AmendInput, "expected_version" | "reason_code"> = {}
    const lines = draft.lines.map((line, index) => {
      const old = start.lines[index]
      const change: NonNullable<AmendInput["lines"]>[number] = { line_id: line.line_id }
      if (line.rate !== old.rate) change.rate = numberOrNull(line.rate)
      if (line.qty_kg !== old.qty_kg) change.qty_kg = numberOrNull(line.qty_kg)
      if (line.width_mm !== old.width_mm) change.width_mm = numberOrNull(line.width_mm)
      if (line.diameter_in !== old.diameter_in) change.diameter_in = numberOrNull(line.diameter_in)
      if (line.cobb !== old.cobb) change.cobb = line.cobb.trim() || null
      return change
    }).filter((change) => Object.keys(change).length > 1)
    if (lines.length) out.lines = lines
    if (draft.total !== start.total && Number(draft.total) > 0) out.total_qty_kg = Number(draft.total)
    if (draft.valid_till !== start.valid_till) out.valid_till = draft.valid_till || null
    if (draft.contact !== start.contact) out.contact_person = draft.contact.trim() || null
    if (draft.special !== start.special) out.special_instruction = draft.special.trim() || null
    if (JSON.stringify(draft.terms) !== JSON.stringify(start.terms)) out.terms = draft.terms.map((term) => term.trim()).filter(Boolean)
    return out
  }, [draft, start])
  const changed = Object.keys(body).length > 0
  const rateChanged = Boolean(body.lines?.some((line) => "rate" in line))

  async function save() {
    setError("")
    if (!changed) { setError("Nothing is changed yet."); return }
    if (draft.total !== start.total && !(Number(draft.total) > 0)) { setError("The total must be more than 0 kg."); return }
    if (!reason.validate()) return
    try {
      const saved = await mutation.mutateAsync({ kind: "amend", id: order.id, body: { expected_version: order.version, reason_code: reason.value.code, ...(reason.value.note.trim() ? { reason_note: reason.value.note.trim() } : {}), ...body } })
      onDone({ tone: "success", text: `${saved.open_po_no} amended (amendment ${saved.revision_no - 1}).${rateChanged ? " Only dated POs made from now on use the new rate; open dated POs keep theirs unless revised." : ""}` })
      onOpenChange(false)
    } catch (failure) { setError(apiErrorText(failure)) }
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange} wide title="Amend the open PO" eyebrow={`${order.open_po_no} · amendment ${order.revision_no}`}
      description="Change a rate, a quantity, the total, the valid-till date or the terms. Every amendment keeps its reason and a version; a new rate counts only for dated POs made after it."
      footer={<div className="flex flex-wrap items-center justify-between gap-2"><p className="text-[12.5px] text-muted-foreground">{changed ? "Changes ready" : "Nothing changed yet"}</p><div className="flex gap-2"><button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button><button type="button" className={primaryButton} disabled={!changed || mutation.isPending} onClick={save}>{mutation.isPending ? "Saving…" : "Save amendment"}</button></div></div>}>
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Total quantity · kg"><input type="number" min="1" step="1" inputMode="decimal" className={input} value={draft.total} onChange={(event) => setDraft({ ...draft, total: event.target.value })} /></Field>
          <Field label="Valid till" hint="blank = no end date"><input type="date" className={input} value={draft.valid_till} onChange={(event) => setDraft({ ...draft, valid_till: event.target.value })} /></Field>
          <Field label="Contact person"><input className={input} value={draft.contact} onChange={(event) => setDraft({ ...draft, contact: event.target.value })} /></Field>
        </div>
        <div className="space-y-2">
          <p className="text-[13px] font-semibold text-foreground">Grades</p>
          {draft.lines.map((line) => (
            <div key={line.line_id} className="rounded-xl border border-border bg-[hsl(var(--surface-2))] p-3">
              <p className="text-[13px] font-semibold text-foreground">{line.item}</p>
              <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
                <Field label="Rate · ₹ / kg"><input type="number" min="0" step="0.01" inputMode="decimal" className={input} value={line.rate} onChange={(event) => setLine(line.line_id, { rate: event.target.value })} aria-label={`${line.item} rate`} placeholder="–" /></Field>
                <Field label="Qty · kg"><input type="number" min="0" step="1" inputMode="decimal" className={input} value={line.qty_kg} onChange={(event) => setLine(line.line_id, { qty_kg: event.target.value })} aria-label={`${line.item} quantity`} placeholder="–" /></Field>
                <Field label="Width · mm"><input type="number" min="0" step="0.1" inputMode="decimal" className={input} value={line.width_mm} onChange={(event) => setLine(line.line_id, { width_mm: event.target.value })} aria-label={`${line.item} width`} /></Field>
                <Field label="Dia · inch"><input type="number" min="0" step="0.1" inputMode="decimal" className={input} value={line.diameter_in} onChange={(event) => setLine(line.line_id, { diameter_in: event.target.value })} aria-label={`${line.item} diameter`} /></Field>
                <Field label="COBB"><input className={input} value={line.cobb} onChange={(event) => setLine(line.line_id, { cobb: event.target.value })} aria-label={`${line.item} COBB`} /></Field>
              </div>
            </div>
          ))}
        </div>
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2"><p className="text-[13px] font-semibold text-foreground">Terms</p><button type="button" className={secondaryButton} onClick={() => setDraft({ ...draft, terms: [...draft.terms, ""] })}><Plus className="h-4 w-4" aria-hidden="true" />Add term</button></div>
          <ol className="space-y-2">
            {draft.terms.map((term, index) => (
              <li key={index} className="flex items-start gap-2">
                <span className="mt-2.5 w-6 shrink-0 text-right text-[13px] font-semibold text-muted-foreground">{index + 1}.</span>
                <textarea rows={1} className={cn(areaClass, "min-h-11 sm:min-h-9")} value={term} aria-label={`Term ${index + 1}`} onChange={(event) => setDraft({ ...draft, terms: draft.terms.map((row, at) => (at === index ? event.target.value : row)) })} />
                <button type="button" aria-label={`Remove term ${index + 1}`} onClick={() => setDraft({ ...draft, terms: draft.terms.filter((_, at) => at !== index) })} className="grid h-11 w-11 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-signal-rose-soft hover:text-signal-rose-ink sm:h-9 sm:w-9"><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
              </li>
            ))}
          </ol>
          <Field label="Special instruction"><textarea rows={2} className={areaClass} value={draft.special} onChange={(event) => setDraft({ ...draft, special: event.target.value })} /></Field>
        </div>
        <ReasonPicker category="OPEN_PO_AMEND" label="Reason for the amendment" value={reason.value} onChange={reason.setValue} showErrors={reason.touched} testIdPrefix="open-po:amend" />
        {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      </div>
    </Sheet>
  )
}
