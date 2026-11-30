"use client"

// Vendor on-time report (R2, plan 29 Nov 2026 step 4): per vendor and month, the share of dated POs received
// on time and in full (OTIF). Unscheduled dated POs (made at the gate) are counted apart, never in OTIF.

import { useMemo, useState } from "react"
import { Timer } from "lucide-react"

import { ColumnFilterSummary, useColumnFilters, type FilterColumn } from "@/components/common/column-filter"
import { Field, ProcurementShell, fieldClass } from "@/components/procurement/procurement-shell"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { useVendors } from "@/hooks/use-master-data"
import { useVendorOnTime } from "@/hooks/use-open-orders"
import type { VendorOnTimeRow } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { businessDate } from "@/lib/business-date"
import { cn } from "@/lib/utils"

const n = (value: number | null | undefined) => Number(value || 0).toLocaleString("en-IN")
/** The current month is still running: its row says "Nov 2026 so far". */
const monthWords = (row: Pick<VendorOnTimeRow, "month" | "month_label">) => (row.month === businessDate().slice(0, 7) ? `${row.month_label} so far` : row.month_label)
const monthLabelOf = (month: string) => new Date(`${month}-15T00:00:00Z`).toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" })
const monthsBack = (month: string, count: number) => {
  const [year, mon] = month.split("-").map(Number)
  const date = new Date(Date.UTC(year, mon - 1 - count, 1))
  return date.toISOString().slice(0, 7)
}

/** "92% · 11 of 12 on time in full", or "No dated PO due" (never a bare colour). */
function otifWords(row: Pick<VendorOnTimeRow, "otif_pct" | "on_time_in_full" | "due">): { text: string; tone: "good" | "fair" | "poor" | "none" } {
  if (row.otif_pct === null || row.otif_pct === undefined || !row.due) return { text: "No dated PO due", tone: "none" }
  const pct = Math.round(Number(row.otif_pct))
  return { text: `${pct}% · ${n(row.on_time_in_full)} of ${n(row.due)} on time in full`, tone: pct >= 90 ? "good" : pct >= 70 ? "fair" : "poor" }
}

function OtifCell({ row }: { row: Pick<VendorOnTimeRow, "otif_pct" | "on_time_in_full" | "due"> }) {
  const words = otifWords(row)
  const pct = words.tone === "none" ? 0 : Math.max(0, Math.min(100, Number(row.otif_pct)))
  return (
    <div className="min-w-[150px]">
      <p className={cn("text-[13px] font-semibold tabular-nums", words.tone === "good" ? "text-signal-emerald-ink" : words.tone === "fair" ? "text-signal-amber-ink" : words.tone === "poor" ? "text-signal-rose-ink" : "text-muted-foreground")}>{words.text}</p>
      {words.tone !== "none" ? (
        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted ring-1 ring-inset ring-border" role="img" aria-label={words.text}>
          <span className={cn("block h-full", words.tone === "good" ? "bg-signal-emerald-ink/80" : words.tone === "fair" ? "bg-signal-amber-ink/80" : "bg-signal-rose-ink/80")} style={{ width: `${pct}%` }} />
        </div>
      ) : null}
    </div>
  )
}

const COLUMNS: FilterColumn<VendorOnTimeRow>[] = [
  { key: "vendor", label: "Vendor", value: (row) => row.supplier_name },
  { key: "month", label: "Month", value: (row) => monthWords(row) },
  { key: "due", label: "Due", value: (row) => row.due },
  { key: "otif", label: "On time in full", value: (row) => row.on_time_in_full },
  { key: "late", label: "Late", value: (row) => row.late },
  { key: "short", label: "Short", value: (row) => row.short },
  { key: "not_delivered", label: "Not delivered", value: (row) => row.not_delivered ?? 0 },
  { key: "open", label: "Still open", value: (row) => row.open },
  { key: "unscheduled", label: "Unscheduled", value: (row) => row.unscheduled },
  { key: "pct", label: "OTIF", value: (row) => (row.otif_pct === null ? "" : Math.round(row.otif_pct)) },
]

export default function VendorOnTimePage() {
  const thisMonth = businessDate().slice(0, 7)
  // The last 3 months including this one (this month's deliveries count so far).
  const [from, setFrom] = useState(monthsBack(thisMonth, 2))
  const [to, setTo] = useState(thisMonth)
  const [vendor, setVendor] = useState("")
  const vendorsQuery = useVendors({ include_inactive: true })
  const vendors: any[] = useMemo(() => (Array.isArray(vendorsQuery.data) ? vendorsQuery.data : []), [vendorsQuery.data])
  const badRange = Boolean(from && to && from > to)
  const report = useVendorOnTime({ from: badRange ? "" : from, to: badRange ? "" : to, supplier_id: vendor || undefined })
  const rows = useMemo(() => report.data?.rows || [], [report.data])
  const table = useColumnFilters(rows, COLUMNS)
  const totals = report.data?.totals

  return (
    <ProcurementShell eyebrow="Purchase reports" title="Vendor on-time deliveries"
      allPlantsNote="Pick a plant at the top. Vendor on-time is counted per plant, from that plant's dated POs and goods inward."
      description="For each vendor and month: dated POs due, how many came on time and in full, late, short, not delivered or still open. Only kg QC accepted count. Dated POs made at the gate, moved into another delivery or closed early are counted apart.">
      <section className="erp-panel grid gap-3 rounded-xl p-3 sm:grid-cols-3 sm:p-4" aria-label="Report filters">
        <Field label="From month"><input type="month" className={cn(fieldClass, "max-sm:h-11")} value={from} max={to || undefined} onChange={(event) => setFrom(event.target.value)} /></Field>
        <Field label="To month" hint={to === thisMonth ? "this month, so far" : undefined}><input type="month" className={cn(fieldClass, "max-sm:h-11")} value={to} min={from || undefined} onChange={(event) => setTo(event.target.value)} /></Field>
        <Field label="Vendor">
          <select className={cn(fieldClass, "max-sm:h-11")} value={vendor} onChange={(event) => setVendor(event.target.value)}>
            <option value="">All vendors</option>
            {vendors.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </Field>
        {badRange ? <p className="text-[12.5px] font-medium text-signal-rose-ink sm:col-span-3" role="alert">The From month is after the To month.</p> : null}
      </section>

      {totals ? (
        <section className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7" aria-label="Totals">
          {[["Due", n(totals.due)], ["On time in full", n(totals.on_time_in_full)], ["Late", n(totals.late)], ["Short", n(totals.short)], ["Not delivered", n(totals.not_delivered ?? 0)], ["Still open", n(totals.open)], ["Unscheduled", n(totals.unscheduled)]].map(([label, value]) => (
            <div key={label} className="rounded-xl border border-border bg-card px-3 py-2.5"><p className="text-[12.5px] font-semibold text-muted-foreground">{label}</p><p className="text-xl font-bold tabular-nums text-foreground">{value}</p></div>
          ))}
          <div className="col-span-2 rounded-xl border border-border bg-card px-3 py-2.5 sm:col-span-4 lg:col-span-7"><p className="text-[12.5px] font-semibold text-muted-foreground">OTIF over the range{to >= thisMonth && from <= thisMonth ? ` · ${monthWords({ month: thisMonth, month_label: monthLabelOf(thisMonth) })}` : ""}</p><OtifCell row={totals} /></div>
        </section>
      ) : null}

      {report.isLoading ? <LoadingState label="Counting dated POs…" /> : null}
      {report.isError ? <ErrorState title="The report could not be loaded" message={apiErrorText(report.error)} onRetry={() => report.refetch()} /> : null}
      {report.data && !rows.length ? <EmptyQueryState title="No dated POs due in these months" message="Dated POs come from open POs on the purchase planner. Pick other months or another vendor." /> : null}

      {rows.length ? (
        <>
          <ul className="space-y-2 sm:hidden" aria-label="Vendors by month">
            {table.rows.map((row) => (
              <li key={`${row.supplier_id}:${row.month}`} className="rounded-xl border border-border bg-card p-3">
                <div className="flex items-start justify-between gap-2"><p className="min-w-0 break-words font-semibold text-foreground">{row.supplier_name}</p><span className="shrink-0 text-[12.5px] text-muted-foreground">{monthWords(row)}</span></div>
                <div className="mt-1.5"><OtifCell row={row} /></div>
                <p className="mt-1.5 text-[12.5px] tabular-nums text-muted-foreground">Due {n(row.due)} · late {n(row.late)} · short {n(row.short)} · not delivered {n(row.not_delivered ?? 0)} · open {n(row.open)}{row.unscheduled ? ` · ${n(row.unscheduled)} unscheduled` : ""}</p>
              </li>
            ))}
          </ul>
          <div className="erp-panel hidden overflow-hidden rounded-xl sm:block">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[940px] text-left text-[13px]">
                <caption className="sr-only">Vendor on-time deliveries by month</caption>
                <thead className="border-b border-border bg-muted text-[11.5px] uppercase tracking-[0.05em] text-muted-foreground">
                  <tr>{COLUMNS.map((column) => <th key={column.key} scope="col" aria-sort={table.ariaSort(column.key)} className="px-2 py-1.5 font-semibold">{table.header(column.key)}</th>)}</tr>
                </thead>
                <tbody>
                  {table.rows.map((row) => (
                    <tr key={`${row.supplier_id}:${row.month}`} className="border-b border-border align-top">
                      <td className="px-3 py-2.5 font-semibold text-foreground">{row.supplier_name}</td>
                      <td className="whitespace-nowrap px-3 py-2.5">{monthWords(row)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.due)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.on_time_in_full)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.late)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.short)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.not_delivered ?? 0)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.open)}</td>
                      <td className="px-3 py-2.5 tabular-nums">{n(row.unscheduled)}</td>
                      <td className="px-3 py-2.5"><OtifCell row={row} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ColumnFilterSummary shown={table.rows.length} total={rows.length} activeCount={table.activeCount} sorted={Boolean(table.sorted)} onClear={table.clearAll} />
          </div>
        </>
      ) : null}
      {report.data?.notes?.length ? (
        <ul className="space-y-1 rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2 text-[12.5px] leading-5 text-foreground/90" aria-label="Not counted">
          {report.data.notes.map((note) => <li key={note}>{note}</li>)}
        </ul>
      ) : null}
      {report.data?.rule ? <p className="flex items-start gap-2 text-[12.5px] leading-5 text-muted-foreground"><Timer className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />{report.data.rule}</p> : null}
    </ProcurementShell>
  )
}
