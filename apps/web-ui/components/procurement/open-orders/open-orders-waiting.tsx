"use client"

import Link from "next/link"
import { useState } from "react"
import { CheckCircle2, FileStack } from "lucide-react"

import { MessageBar, WorkPanel, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { kg, personName } from "@/components/procurement/open-orders/parts"
import { useOpenOrderAction, useOpenOrders } from "@/hooks/use-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"

/** Open POs the desk raised, waiting for the Owner (R2): approve here, or open one to read it or return it. */
export function OpenOrdersWaiting() {
  const waiting = useOpenOrders({ status: "PENDING", limit: 50 })
  const action = useOpenOrderAction()
  const [notice, setNotice] = useState("")
  const rows = waiting.data?.items || []
  return (
    <WorkPanel title="Open POs waiting for approval" description="Agreements the desk raised: vendor, materials, rates and the total kg. Approving makes them active, so deliveries can be booked on them."
      action={<Link href="/purchase/open-orders?status=PENDING" className={secondaryButton}><FileStack className="h-4 w-4" aria-hidden="true" />All open POs</Link>}>
      {notice ? <MessageBar tone="success">{notice}</MessageBar> : null}
      {action.isError ? <MessageBar tone="error">{apiErrorText(action.error)}</MessageBar> : null}
      {waiting.isError ? <MessageBar tone="error">{apiErrorText(waiting.error)}</MessageBar> : null}
      {waiting.isLoading ? <div className="h-16 animate-pulse rounded-lg bg-muted" /> : rows.length ? (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-[13px]">
              <div className="min-w-0">
                <Link href={`/purchase/open-orders/${row.id}`} className="font-semibold text-signal-cyan-ink hover:underline max-sm:inline-flex max-sm:min-h-11 max-sm:items-center">{row.open_po_no} · {row.supplier_name}</Link>
                <p className="mt-0.5 text-[12px] text-muted-foreground">{row.line_count} material{row.line_count === 1 ? "" : "s"} · total {kg(row.total_qty_kg)} · raised by {personName(row.created_by)}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link href={`/purchase/open-orders/${row.id}`} className={secondaryButton}>Open to return</Link>
                <button type="button" className={primaryButton} disabled={action.isPending}
                  onClick={() => action.mutate({ kind: "approve", id: row.id, version: row.version }, { onSuccess: () => setNotice(`${row.open_po_no} is active. Deliveries can now be booked on it.`) })}>
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />Approve
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : <p className="text-[13px] text-muted-foreground">No open PO is waiting. Open POs raised by the desk appear here and in your inbox.</p>}
    </WorkPanel>
  )
}
