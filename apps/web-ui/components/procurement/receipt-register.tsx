"use client"
import Link from "next/link"
import { useEffect, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Plus } from "lucide-react"
import { Field, MessageBar, ProcurementShell, WorkPanel, StateBadge, fieldClass, primaryButton, secondaryButton, stateWord } from "@/components/procurement/procurement-shell"
import { LabelPrintControls } from "@/components/procurement/label-print-controls"
import { LotLabels } from "@/components/procurement/lot-labels"
import { GrnPrintHistory, GrnPrintMenu, openPdf } from "@/components/procurement/grn-print-menu"
import { grnPrintApi } from "@/lib/api-vendor-materials"
import { DocumentsPanel } from "@/components/documents/DocumentsPanel"
import { GateChip, GrnGatePanel, useReceiptGateEntries } from "@/components/gate/grn-gate-link"
import { useAuth } from "@/context/AuthContext"
import { useVendors } from "@/hooks/use-master-data"
import { purchaseApi } from "@/lib/api"
import { businessDate } from "@/lib/business-date"
import { dayText, qtyText, timeText, unitWord, who } from "@/lib/stock-format"
import { cn } from "@/lib/utils"

const QC_DESK_ROLES = ["QC", "InwardQC", "Store", "PlantManager", "Owner", "Admin"]
/** Of those, only these enter readings; Store and the plant head see the lot's sheet read-only (role matrix "view"). */
const QC_ENTRY_ROLES = ["QC", "InwardQC", "Owner", "Admin"]

/** The lot incoming QC opens on: the first one still on QC hold (of one GRN line, or of the GRN), else the first lot. */
function inspectTarget(lots: any[] | undefined, lineId?: string): { key: string; held: boolean } | null {
  const own = (lots || []).filter((lot: any) => !lineId || lot.receipt_line_id === lineId)
  const held = own.find((lot: any) => ["QC_HOLD", "BLOCKED"].includes(String(lot.stock_status || "").toUpperCase()))
  const lot = held || own[0]
  return lot ? { key: `${lot.entity_type || "REEL"}:${lot.id}`, held: Boolean(held) } : null
}

/** A GRN line's incoming QC state in plain words (the location page uses the same "Waiting for QC"). */
function QcBadge({ value }: { value: string | null | undefined }) {
  const state = String(value || "").toUpperCase()
  const [word, tone] = state === "PASS" || state === "PASSED" ? ["QC passed", "good"] : state === "REJECTED" || state === "FAIL" ? ["QC failed", "bad"] : state === "NOT_REQUIRED" ? ["Cleared", "good"] : ["Waiting for QC", "wait"]
  return <span className={cn("inline-flex rounded-md px-2 py-1 text-[11.5px] font-semibold", tone === "good" ? "bg-signal-emerald-soft text-signal-emerald-ink" : tone === "bad" ? "bg-signal-rose-soft text-signal-rose-ink" : "bg-signal-amber-soft text-signal-amber-ink")}>{word}</span>
}

/** Rupees per unit, en-IN: "₹44.25 / kg". */
const rateText = (rate: unknown, uom: string) => `₹${Number(rate).toLocaleString("en-IN", { maximumFractionDigits: 4 })} / ${unitWord(uom)}`

export default function ReceiptRegister({ receiptId }: { receiptId?: string }) {
  const client = useQueryClient(); const { activePlant, user, activeRole } = useAuth()
  // Incoming QC opens for these roles only (spec 2.8: buttons only for roles that may use them).
  const canOpenQc = [user?.role, activeRole, ...(user?.roles || [])].some((role) => QC_DESK_ROLES.includes(String(role || "")))
  const canEnterQc = [user?.role, activeRole, ...(user?.roles || [])].some((role) => QC_ENTRY_ROLES.includes(String(role || "")))

  const [search, setSearch] = useState(""); const [filter, setFilter] = useState("ALL"); const selectedId = receiptId || ""
  const [page, setPage] = useState(0)
  // Print selected (30 Nov 2026, plan section 4): ticked GRNs in one PDF, one GRN per page.
  const [ticked, setTicked] = useState<string[]>([])
  const [printing, setPrinting] = useState(false)
  const [notice, setNotice] = useState<{ text: string; tone: "success" | "error" } | null>(null)
  const onNotice = (text: string, tone: "success" | "error") => setNotice({ text, tone })
  const printSelected = async () => {
    setPrinting(true); setNotice(null)
    const result = await openPdf(() => grnPrintApi.selected(ticked))
    setPrinting(false)
    if (result.ok) { onNotice(`${ticked.length} ${ticked.length === 1 ? "GRN" : "GRNs"} printed in one PDF. Each print is logged on its GRN.`, "success"); setTicked([]) }
    else onNotice(result.message, "error")
  }
  const query = useQuery({ queryKey: ["purchase-v2", "receipts", activePlant, page, search, filter], enabled: Boolean(activePlant && activePlant !== "ALL"), queryFn: () => purchaseApi.getGovernedReceipts({ offset: page * 100, limit: 100, q: search || undefined, receipt_kind: ["MANUAL", "PO_LINKED"].includes(filter) ? filter : undefined, invoice_pending: filter === "PENDING" ? true : undefined }) })
  const [reason, setReason] = useState(""); const [error, setError] = useState("")
  const [invoice, setInvoice] = useState({ number: "", date: businessDate(), rates: {} as Record<string, string>, quantities: {} as Record<string, string> })
  useEffect(() => { setInvoice({ number: "", date: businessDate(), rates: {}, quantities: {} }); setReason(""); setError("") }, [receiptId, activePlant])
  const rows: any[] = query.data?.data?.items || []
  // Gate (2026-11-06): which GRNs have the bill photographed at the gate ("No gate photo" chip).
  const gateEntries = useReceiptGateEntries(receiptId ? [] : rows.map((row) => String(row.id)))
  const receiptQuery = useQuery({ queryKey: ["purchase-v2", "receipt", activePlant, receiptId], queryFn: () => purchaseApi.getGovernedReceipt(receiptId!), enabled: Boolean(activePlant && activePlant !== "ALL") && Boolean(receiptId) })
  const selected = receiptQuery.data?.data || rows.find((row) => row.id === selectedId)
  const visible = rows.filter((row) => (filter === "ALL" || (filter === "PENDING" ? row.invoice_pending : row.receipt_kind === filter)) && `${row.grn_no} ${row.po_no || ""} ${row.supplier_name || ""} ${row.invoice_no || ""} ${row.supplier_challan_no || ""}`.toLowerCase().includes(search.toLowerCase()))
  // Vendor GSTIN / place: the PO's saved GSTIN when the GRN is against a PO, else the vendor master's.
  const vendorsQuery = useVendors({ include_inactive: true })
  const vendorById = new Map((Array.isArray(vendorsQuery.data) ? vendorsQuery.data : []).map((row: any) => [String(row.id), row]))
  const vendorOf = (row: any) => vendorById.get(String(row?.supplier_id || "")) as any
  const gstinOf = (row: any) => row?.supplier_gst_no || vendorOf(row)?.gst_no || ""
  const placeOf = (row: any) => [vendorOf(row)?.city, vendorOf(row)?.state].filter(Boolean).join(", ")
  // The rate typed from the challan at inward fills the invoice rate; the store changes it if the invoice differs.
  const attachRate = (line: any): string => invoice.rates[line.id] ?? (line.invoice_rate != null ? String(line.invoice_rate) : "")
  const refresh = () => client.invalidateQueries({ queryKey: ["purchase-v2"] })
  const failed = (caught: any) => setError(typeof caught?.response?.data?.detail === "string" ? caught.response.data.detail : caught.message)
  const approve = useMutation({ mutationFn: () => purchaseApi.approveManualReceipt(selected.id, { expected_version: selected.posting_version, reason }), onSuccess: () => { refresh(); setReason(""); setError("") }, onError: failed })
  const attach = useMutation({ mutationFn: () => purchaseApi.attachReceiptInvoice(selected.id, { expected_version: selected.posting_version, invoice_no: invoice.number, invoice_date: invoice.date, currency: "INR", lines: selected.lines.map((line: any) => ({ receipt_line_id: line.id, invoice_quantity: Number(invoice.quantities[line.id] ?? line.quantity), invoice_rate: Number(attachRate(line)) })) }), onSuccess: () => { refresh(); setError("") }, onError: failed })
  return <ProcurementShell eyebrow="Stores / receipt register" title={receiptId ? selected?.grn_no || "Goods receipt" : "GRNs, invoices & lot labels"} description={receiptId ? "One goods receipt: its materials, incoming QC, invoice and rate cases, and the QR labels to reprint." : "Find saved manual and PO-linked receipts, attach delayed invoices, review manual purchases and reprint the original QR labels."} actions={<Link className={primaryButton} href="/purchase/inward"><Plus className="h-4 w-4" /> New inward</Link>}>
    {notice ? <MessageBar tone={notice.tone}>{notice.text}</MessageBar> : null}
    {error || query.isError || receiptQuery.isError ? <MessageBar tone="error">{error || "Receipts could not load. Refresh and try again."}</MessageBar> : null}
    {receiptId ? <Link className={secondaryButton} href="/purchase/receipts">All GRNs & invoices</Link> : <><div className="flex flex-wrap gap-3"><input aria-label="Search receipts" className={`${fieldClass} max-w-md max-sm:h-11`} value={search} onChange={(event) => { setSearch(event.target.value); setPage(0) }} placeholder="Search inward no., vendor, PO, challan or invoice" /><select aria-label="Receipt filter" className={`${fieldClass} max-w-xs max-sm:h-11`} value={filter} onChange={(event) => { setFilter(event.target.value); setPage(0) }}><option value="ALL">All receipts</option><option value="PO_LINKED">Against PO</option><option value="MANUAL">Manual GRNs</option><option value="PENDING">Invoice pending</option></select></div>
    <WorkPanel title="Receipt register" description={`${query.data?.data?.total || 0} matching receipts · select a row to inspect its materials and labels.`} action={<div className="flex flex-wrap gap-2"><button type="button" className={secondaryButton} disabled={!ticked.length || printing} onClick={printSelected} data-testid="grn-print-selected">{printing ? "Preparing…" : `Print selected${ticked.length ? ` (${ticked.length})` : ""}`}</button><a className={secondaryButton} href={purchaseApi.registerExportUrl("receipts", "xlsx")}>Full Excel</a><a className={secondaryButton} href={purchaseApi.registerPdfUrl("receipts")} target="_blank" rel="noreferrer">Print register</a><button className={secondaryButton} disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button><button className={secondaryButton} disabled={(page + 1) * 100 >= (query.data?.data?.total || 0)} onClick={() => setPage(page + 1)}>Next</button></div>}><div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead className="border-b text-xs text-muted-foreground"><tr><th className="w-10 px-3 py-3"><input type="checkbox" className="h-5 w-5 sm:h-4 sm:w-4" aria-label="Tick every GRN on this page" checked={visible.length > 0 && visible.every((row) => ticked.includes(String(row.id)))} onChange={(event) => setTicked(event.target.checked ? visible.map((row) => String(row.id)) : [])} /></th>{["Inward no. / date", "Vendor", "Source", "Challan", "Invoice", "Lots", "Commercial", ""].map((heading) => <th key={heading} className="px-3 py-3">{heading}</th>)}</tr></thead><tbody>{visible.map((row) => <tr key={row.id} className={`border-b border-border ${selectedId === row.id ? "bg-signal-cyan-soft" : "hover:bg-muted"}`}><td className="px-3 py-3 align-top"><input type="checkbox" className="h-5 w-5 sm:h-4 sm:w-4" aria-label={`Tick ${row.grn_no} to print`} checked={ticked.includes(String(row.id))} onChange={(event) => setTicked((current) => event.target.checked ? [...current, String(row.id)] : current.filter((id) => id !== String(row.id)))} /></td><td className="max-w-64 break-all px-3 py-3 font-medium">{row.grn_no}<p className="mt-1 text-xs font-normal text-muted-foreground">{dayText(row.received_date)}</p>{gateEntries.isSuccess ? <div className="mt-1"><GateChip entries={gateEntries.data?.[String(row.id)]} /></div> : null}</td><td className="px-3 py-3">{row.supplier_name || "—"}{gstinOf(row) ? <p className="mt-1 font-mono text-[11px] text-muted-foreground">GSTIN {gstinOf(row)}</p> : null}</td><td className="px-3 py-3">{row.po_no || "Manual GRN"}</td><td className="px-3 py-3">{row.supplier_challan_no || "—"}</td><td className="px-3 py-3">{row.invoice_no || "Pending"}</td><td className="px-3 py-3 tabular-nums">{row.lot_count}</td><td className="px-3 py-3"><StateBadge value={row.commercial_status} /></td><td className="px-3 py-3"><div className="flex flex-wrap gap-2"><Link className={secondaryButton} href={`/purchase/receipts/${row.id}`}>Open</Link><GrnPrintMenu receipt={row} onNotice={onNotice} />{(() => { const target = canOpenQc ? inspectTarget(row.lots) : null; return target?.held ? <Link data-testid="receipt-row-inspect" className={secondaryButton} href={`/quality/incoming?lot=${target.key}&from=${encodeURIComponent("/purchase/receipts")}`}>{canEnterQc ? "Inspect" : "View QC"}</Link> : null })()}</div></td></tr>)}</tbody></table>{!visible.length ? <p className="py-8 text-center text-sm text-muted-foreground">{query.isLoading ? "Loading receipts…" : "No receipts match this view."}</p> : null}</div></WorkPanel></>}
    {receiptId && receiptQuery.isLoading ? <p className="p-8 text-sm text-muted-foreground">Loading receipt and labels…</p> : null}
    {selected ? <>
      <WorkPanel title={selected.po_no || "Manual goods receipt"} description={`${selected.grn_no} · ${selected.supplier_name || ""}`} action={<div className="flex flex-wrap items-center gap-2"><GrnPrintMenu receipt={selected} onPage={Boolean(receiptId)} onNotice={onNotice} /></div>}>
        <dl data-testid="receipt-header" className="mb-4 grid gap-2 rounded-lg border border-border bg-muted/60 p-3 text-sm sm:grid-cols-2 xl:grid-cols-4"><div><dt className="text-xs text-muted-foreground">Inward no.</dt><dd className="font-semibold">{selected.grn_no}</dd></div><div><dt className="text-xs text-muted-foreground">Received</dt><dd className="font-semibold">{dayText(selected.received_date)}</dd></div><div><dt className="text-xs text-muted-foreground">Supplier challan no.</dt><dd className="font-semibold">{selected.supplier_challan_no || "—"}</dd></div><div><dt className="text-xs text-muted-foreground">Invoice</dt><dd className="font-semibold">{selected.invoice_no ? `${selected.invoice_no}${selected.invoice_date ? ` · ${dayText(selected.invoice_date)}` : ""}` : "Pending"}</dd></div><div data-testid="receipt-vendor"><dt className="text-xs text-muted-foreground">Vendor</dt><dd className="font-semibold">{selected.supplier_name || "—"}{placeOf(selected) ? <span className="block text-xs font-normal text-muted-foreground">{placeOf(selected)}</span> : null}</dd></div><div data-testid="receipt-vendor-gstin"><dt className="text-xs text-muted-foreground">Vendor GSTIN</dt><dd className="font-mono font-semibold">{gstinOf(selected) || <span className="font-sans font-normal text-muted-foreground">Not in vendor master</span>}</dd></div></dl>
        {selected.manual_reason ? <p className="mb-4 text-sm text-muted-foreground">Manual receipt reason: {selected.manual_reason}</p> : null}
        <div className="space-y-3">{selected.lines.map((line: any) => <article key={line.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border p-3"><div><p className="font-medium">{line.item_code} · {line.item_name}</p><p className="mt-1 text-xs text-muted-foreground">{qtyText(line.quantity, line.uom || "KG")} · {line.po_rate == null ? "No PO rate" : `PO rate ${rateText(line.po_rate, line.uom || "KG")}`} · {line.invoice_rate == null ? "Invoice to follow" : selected.invoice_pending ? `Challan rate ${rateText(line.invoice_rate, line.uom || "KG")} · invoice to follow` : `Invoice rate ${rateText(line.invoice_rate, line.uom || "KG")}`}</p>{line.rate_review_open ? <p data-testid="receipt-line-rate-case" className="mt-1 text-xs font-semibold text-signal-amber-ink"><Link data-testid="receipt-line-rate-case-link" className="inline-flex min-h-11 items-center underline underline-offset-2 hover:text-foreground sm:min-h-0" href={`/purchase/discrepancies?grn=${encodeURIComponent(selected.grn_no || "")}`}>Rate differs from the PO · review case open in Invoice differences</Link></p> : null}</div><div className="flex flex-wrap items-center gap-2"><QcBadge value={line.qc_status} />{(() => { const target = canOpenQc ? inspectTarget(selected.lots, line.id) : null; return target ? <Link data-testid="receipt-line-inspect" className={`${secondaryButton} max-sm:min-h-11`} href={`/quality/incoming?lot=${target.key}&from=${encodeURIComponent(`/purchase/receipts/${selected.id}`)}`}>{!target.held ? "See QC result" : canEnterQc ? "Inspect in incoming QC" : "View in incoming QC"}</Link> : null })()}</div></article>)}</div>
        <div className="mt-4"><Field label="Commercial review reason"><input className={`${fieldClass} max-sm:h-11`} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Record commercial approval reason" /></Field></div>
        {selected.commercial_status === "MANUAL_REVIEW" ? <button className={`${primaryButton} mt-3`} disabled={approve.isPending || reason.trim().length < 3} onClick={() => approve.mutate()}>Approve manual purchase and invoice rates</button> : null}
        {["REVIEW_REQUIRED", "MANUAL_REVIEW"].includes(selected.commercial_status) ? <Link className={`${secondaryButton} mt-3`} href={selected.commercial_status === "REVIEW_REQUIRED" ? `/purchase/discrepancies?grn=${encodeURIComponent(selected.grn_no || "")}` : "/purchase/discrepancies"}>Review invoice differences</Link> : null}
        <GrnPrintHistory receiptId={String(selected.id)} />
        {selected.approval_history?.length ? <details className="mt-4"><summary className="cursor-pointer text-sm font-semibold">Approval history</summary><ol className="mt-2 space-y-2">{selected.approval_history.map((event: any, index: number) => <li key={index} className="border-l-2 border-signal-cyan-line pl-3 text-xs leading-5"><strong>{stateWord(event.action)}</strong> · {who(event.actor)} · {timeText(event.at)}<p>{event.reason}</p></li>)}</ol></details> : null}
      </WorkPanel>
      {/* Gate (2026-11-06): the gate entry of this GRN, or "No gate photo" with Link gate entry. */}
      <GrnGatePanel receiptId={String(selected.id)} />
      {/* Doc Vault (2026-11-06): the bill and challan photos of this GRN, linked as they are saved. */}
      <DocumentsPanel entityType="GRN" entityId={selected.id} kinds={["VENDOR_BILL", "VENDOR_CHALLAN", "OTHER"]}
        description="The vendor's bill and challan for this GRN. Take a photo or add the PDF; it is kept in the Doc Vault and linked here."
        meta={{ source: "STORE", party_type: "SUPPLIER", party_id: selected.supplier_id ? String(selected.supplier_id) : undefined, party_name: selected.supplier_name || undefined }} />
      {selected.invoice_pending ? <WorkPanel title="Attach supplier invoice" description="All received materials must have an invoice rate. Differences from the saved PO revision open review cases; manual receipts remain held for approval."><div className="grid gap-3 md:grid-cols-2"><Field label="Invoice number"><input className={`${fieldClass} max-sm:h-11`} value={invoice.number} onChange={(event) => setInvoice({ ...invoice, number: event.target.value })} /></Field><Field label="Invoice date"><input className={`${fieldClass} max-sm:h-11`} type="date" value={invoice.date} onChange={(event) => setInvoice({ ...invoice, date: event.target.value })} /></Field>{selected.lines.map((line: any) => <div key={line.id} className="grid grid-cols-2 gap-3"><Field label={`${line.item_code} invoice quantity · ${unitWord(line.uom || "KG")}`}><input className={`${fieldClass} max-sm:h-11`} type="number" min="0.001" step="0.001" value={invoice.quantities[line.id] ?? line.quantity} onChange={(event) => setInvoice({ ...invoice, quantities: { ...invoice.quantities, [line.id]: event.target.value } })} /></Field><Field label={`${line.item_code} invoice rate`}><input className={`${fieldClass} max-sm:h-11`} type="number" min="0" step="0.0001" value={attachRate(line)} onChange={(event) => setInvoice({ ...invoice, rates: { ...invoice.rates, [line.id]: event.target.value } })} /></Field></div>)}</div><button className={`${primaryButton} mt-4`} disabled={attach.isPending || !invoice.number.trim() || selected.lines.some((line: any) => attachRate(line) === "")} onClick={() => attach.mutate()}>Attach and validate invoice</button></WorkPanel> : null}
      {selected.lots.length ? <div id="grn-labels" className="scroll-mt-20 space-y-3"><LabelPrintControls lots={selected.lots} /><LotLabels lots={selected.lots} /></div> : null}
    </> : null}
  </ProcurementShell>
}
