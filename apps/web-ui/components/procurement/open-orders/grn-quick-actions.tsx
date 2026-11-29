"use client"

// Two quick actions on Goods inward for open POs (plan 29 Nov 2026, step 4):
//  - One truck brings two dates' deliveries: "Pull next delivery into this PO" moves the next dated PO's open
//    kg of the same grade into the PO being received (two revisions with a PO_REVISION reason, no over-receipt).
//  - The vendor sent material nobody booked: "Make dated PO from open PO", dated today and flagged unscheduled.
//    The Owner's is approved at once; anyone else's waits for the Owner before it can be received.

import { useEffect, useMemo, useState } from "react"
import { CalendarPlus, MoveDown } from "lucide-react"

import { MessageBar, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { useOpenOrders, usePullNextDelivery } from "@/hooks/use-open-orders"
import { purchaseApi } from "@/lib/api"
import { apiErrorText } from "@/lib/api-rm-calendar"
import type { ReceivableLine } from "@/lib/procurement-types"
import { cn } from "@/lib/utils"

import { NewDeliveryDrawer } from "./delivery-drawer"
import { kg, longDate, useOpenOrderRoles } from "./parts"

export function GrnOpenOrderActions({ mode, vendorId, poId, poLines, onNotice }: {
  mode: "PO" | "MANUAL"
  vendorId: string
  poId: string
  poLines: ReceivableLine[]
  onNotice: (notice: { tone: "success" | "error" | "info"; text: string }) => void
}) {
  const roles = useOpenOrderRoles()
  const vendorOpen = useOpenOrders({ supplier_id: vendorId, status: "ACTIVE" }, mode === "PO" && Boolean(vendorId))
  const candidates = useMemo(() => (vendorOpen.data?.items || []).filter((row) => row.can_call_off && row.supplier_id === vendorId), [vendorOpen.data, vendorId])
  const dated = poLines.find((row) => row.open_order_id)
  const [pullOpen, setPullOpen] = useState(false)
  const [makeOpen, setMakeOpen] = useState(false)
  if (mode !== "PO" || !vendorId) return null
  if (!dated && !candidates.length) return null

  return (
    <section className="erp-panel space-y-2 rounded-xl p-3 sm:p-4" aria-label="Open PO actions" data-testid="grn-open-po-actions">
      {dated ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="min-w-0 text-[13px] text-foreground">
            <span className="font-semibold">{dated.po_no}</span> is a delivery of open PO <span className="font-semibold">{dated.open_order_no}</span>{dated.delivery_date ? `, due ${longDate(dated.delivery_date)}` : ""}.
            <span className="block text-[12.5px] text-muted-foreground">One truck brought the next delivery too? Pull it into this PO, then receive both together.</span>
          </p>
          <button type="button" className={secondaryButton} onClick={() => setPullOpen(true)} data-testid="grn-pull-next"><MoveDown className="h-4 w-4" aria-hidden="true" />Pull next delivery into this PO</button>
        </div>
      ) : null}
      {candidates.length ? (
        <div className={cn("flex flex-wrap items-center justify-between gap-2", dated && "border-t border-border pt-2")}>
          <p className="min-w-0 text-[13px] text-foreground">
            This vendor has {candidates.length} active open PO{candidates.length === 1 ? "" : "s"} ({candidates.map((row) => row.open_po_no).join(", ")}).
            <span className="block text-[12.5px] text-muted-foreground">Material came with no booked delivery? Make a dated PO for it, dated today. {roles.isOwner ? "Yours is approved at once." : "It waits for the Owner's approval before it can be received."}</span>
          </p>
          <button type="button" className={secondaryButton} onClick={() => setMakeOpen(true)} disabled={!roles.canCallOffAtGate} data-testid="grn-make-dated"><CalendarPlus className="h-4 w-4" aria-hidden="true" />Make dated PO from open PO</button>
        </div>
      ) : null}
      {dated ? <PullNextSheet open={pullOpen} onOpenChange={setPullOpen} poId={poId} lines={poLines} onNotice={onNotice} /> : null}
      {candidates.length ? (
        <NewDeliveryDrawer open={makeOpen} onOpenChange={setMakeOpen} unscheduled
          candidates={candidates.map((row) => ({ id: row.id, open_po_no: row.open_po_no, supplier_name: row.supplier_name, balance_kg: row.balance_kg }))}
          onDone={(notice) => onNotice({ tone: notice.tone, text: `${notice.text}${roles.isOwner ? " Pick it under Approved purchase order to receive against it." : " Once the Owner approves it, pick it under Approved purchase order."}` })} />
      ) : null}
    </section>
  )
}

function PullNextSheet({ open, onOpenChange, poId, lines, onNotice }: { open: boolean; onOpenChange: (open: boolean) => void; poId: string; lines: ReceivableLine[]; onNotice: (notice: { tone: "success" | "error" | "info"; text: string }) => void }) {
  const reason = useReasonChoice("PO_REVISION", undefined, { enabled: open })
  const pull = usePullNextDelivery()
  const grades = useMemo(() => Array.from(new Map(lines.filter((row) => row.open_order_line_id).map((row) => [row.open_order_line_id!, row])).values()), [lines])
  const [lineId, setLineId] = useState("")
  const [error, setError] = useState("")
  const resetReason = reason.reset
  useEffect(() => { if (open) { resetReason(); setLineId(""); setError("") } }, [open, resetReason])
  async function confirm() {
    setError("")
    if (!reason.validate()) return
    try {
      // The receivable lines carry no PO version: read it fresh, so a stale page never overwrites a change.
      const { data: po } = await purchaseApi.getOrder(poId)
      const result = await pull.mutateAsync({ poId, expected_version: Number(po.version), ...(lineId ? { open_order_line_id: lineId } : {}), reason_code: reason.value.code, ...(reason.value.note.trim() ? { reason_note: reason.value.note.trim() } : {}) })
      const moved = result.moved.map((row) => `${kg(row.qty_kg)} of ${row.item_code} from ${row.from_po_no}`).join("; ")
      onNotice({ tone: "success", text: `${result.message || "Next delivery pulled into this PO."}${moved ? ` Moved: ${moved}.` : ""} The PO lines below now show the larger open quantity.` })
      onOpenChange(false)
    } catch (failure) { setError(apiErrorText(failure)) }
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title="Pull next delivery into this PO" eyebrow="Goods inward"
      description="The next dated PO of the same open PO gives its open kg to this PO, so one GRN receives the whole truck. Both POs get a revision with your reason."
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button><button type="button" className={primaryButton} disabled={pull.isPending} onClick={confirm}>{pull.isPending ? "Pulling…" : "Pull it in"}</button></div>}>
      <div className="space-y-3">
        {grades.length > 1 ? (
          <label className="block space-y-1.5">
            <span className="block text-[12.5px] font-medium text-foreground/80">Which grade</span>
            <select className="h-11 w-full rounded-lg border border-input bg-card px-3 text-[13px] sm:h-9" value={lineId} onChange={(event) => setLineId(event.target.value)}>
              <option value="">Every grade on this PO</option>
              {grades.map((row) => <option key={row.open_order_line_id!} value={row.open_order_line_id!}>{row.item_code} · {row.item_name}</option>)}
            </select>
          </label>
        ) : null}
        <ReasonPicker category="PO_REVISION" label="Reason" value={reason.value} onChange={reason.setValue} showErrors={reason.touched} compact testIdPrefix="grn:pull" />
        {error ? <MessageBar tone="error">{error}</MessageBar> : null}
      </div>
    </Sheet>
  )
}
