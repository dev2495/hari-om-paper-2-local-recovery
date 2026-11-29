"use client"

// Open POs register (R2, plan 29 Nov 2026): every open PO of the plant with what is called off, received and
// left. Status buttons and a search at the top, sort and filter on every column, cards on a phone.

import Link from "next/link"
import { Suspense, useEffect, useMemo, useState } from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { CalendarRange, FileSignature, Plus, Search } from "lucide-react"

import { ColumnFilterSummary, useColumnFilters, type FilterColumn } from "@/components/common/column-filter"
import { CallOffMeter, MeterLegend, OpenOrderStatusPill, kg, longDate, useOpenOrderRoles } from "@/components/procurement/open-orders/parts"
import { MessageBar, ProcurementShell, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { useAuth } from "@/context/AuthContext"
import { useOpenOrders } from "@/hooks/use-open-orders"
import { usePlants } from "@/hooks/use-system"
import { openOrderStatusWord, type OpenOrderCounts, type OpenOrderSummary } from "@/lib/api-open-orders"
import { apiErrorText } from "@/lib/api-rm-calendar"
import { cn } from "@/lib/utils"

type StatusKey = keyof OpenOrderCounts
const STATUS_BUTTONS: Array<{ key: StatusKey; label: string; note: string }> = [
  { key: "ALL", label: "All", note: "every open PO" },
  { key: "PENDING", label: "Waiting for the Owner", note: "to approve or return" },
  { key: "ACTIVE", label: "Active", note: "deliveries can be booked" },
  { key: "DRAFT", label: "Draft", note: "not sent to the Owner" },
  { key: "CLOSED", label: "Closed", note: "called off, expired or short-closed" },
  { key: "CANCELLED", label: "Cancelled", note: "nothing was called off" },
]
const LIMIT = 200

const COLUMNS: FilterColumn<OpenOrderSummary>[] = [
  { key: "no", label: "Open PO", value: (row) => row.open_po_no },
  { key: "date", label: "Date", value: (row) => row.po_date },
  { key: "vendor", label: "Vendor", value: (row) => row.supplier_name },
  { key: "grades", label: "Grades", value: (row) => row.grades.join(", ") },
  { key: "total", label: "Total", value: (row) => row.total_qty_kg },
  { key: "called", label: "Called off", value: (row) => row.called_off_kg },
  { key: "received", label: "Received", value: (row) => row.received_kg },
  { key: "balance", label: "Balance", value: (row) => row.balance_kg },
  { key: "valid", label: "Valid till", value: (row) => row.valid_till || "" },
  { key: "next", label: "Next delivery", value: (row) => row.next_delivery_date || "" },
  { key: "status", label: "Status", value: (row) => openOrderStatusWord(row) },
]

export default function OpenOrdersPage() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Store", "GRN"]}>
      <Suspense fallback={<LoadingState label="Opening open POs…" />}><OpenOrdersRegister /></Suspense>
    </RoleGate>
  )
}

function OpenOrdersRegister() {
  const params = useSearchParams(), router = useRouter(), pathname = usePathname()
  const roles = useOpenOrderRoles()
  // "All plants": read-only list across plants; open one after picking its plant.
  const { activePlant } = useAuth()
  const allPlants = activePlant === "ALL"
  const plants = usePlants()
  const plantName = (id?: string) => (plants.data as any[] | undefined)?.find((row: any) => String(row.id) === String(id))?.name || "its plant"
  const status = (STATUS_BUTTONS.some((row) => row.key === params.get("status")) ? params.get("status") : "ALL") as StatusKey
  const [search, setSearch] = useState(params.get("q") || "")
  const [query, setQuery] = useState(search)
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [search])
  const list = useOpenOrders({ status: status === "ALL" ? undefined : status, q: query || undefined, limit: LIMIT })
  const counts = list.data?.counts
  const rows = useMemo(() => list.data?.items || [], [list.data])
  const table = useColumnFilters(rows, COLUMNS)
  const setStatus = (value: StatusKey) => {
    const next = new URLSearchParams(params.toString())
    if (value === "ALL") next.delete("status"); else next.set("status", value)
    router.replace(`${pathname}${next.toString() ? `?${next}` : ""}`, { scroll: false })
  }

  return (
    <ProcurementShell eyebrow="Purchasing" title="Open POs" allPlants
      description="The agreement with a vendor: grades, rates and the total kg. Dated POs are called off from it on the purchase planner; this page shows what is called off, received and left."
      actions={<>
        <Link href="/purchase/scheduler" className={secondaryButton}><CalendarRange className="h-4 w-4" aria-hidden="true" />Purchase planner</Link>
        {roles.canCreate && !allPlants ? <Link href="/purchase/open-orders/new" className={primaryButton} data-testid="open-po-new"><Plus className="h-4 w-4" aria-hidden="true" />New open PO</Link> : null}
      </>}>
      {allPlants ? <MessageBar tone="info">All plants, read only. Pick a plant in the plant selector to open an open PO or raise a new one.</MessageBar> : null}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6" role="group" aria-label="Status">
        {STATUS_BUTTONS.map((button) => (
          <button key={button.key} type="button" aria-pressed={status === button.key} onClick={() => setStatus(button.key)} data-testid={`open-po-status-${button.key}`}
            className={cn("rounded-xl border bg-card px-3 py-2.5 text-left transition-colors hover:bg-muted", status === button.key ? "border-primary ring-1 ring-primary" : "border-border")}>
            <span className="block text-[12.5px] font-semibold text-muted-foreground">{button.label}</span>
            <span className={cn("block text-xl font-bold tabular-nums", button.key === "PENDING" && (counts?.PENDING || 0) > 0 ? "text-signal-amber-ink" : "text-foreground")}>{counts ? (counts[button.key] ?? 0).toLocaleString("en-IN") : "—"}</span>
            <span className="block text-[12px] text-muted-foreground">{button.note}</span>
          </button>
        ))}
      </div>

      <div className="erp-panel flex flex-wrap items-end gap-3 rounded-xl p-3">
        <label className="relative min-w-[220px] flex-1">
          <span className="mb-1 block text-[12.5px] font-semibold text-muted-foreground">Search</span>
          <Search className="pointer-events-none absolute bottom-2.5 left-3 h-4 w-4 text-muted-foreground max-sm:bottom-3.5" aria-hidden="true" />
          <input type="search" className={cn(fieldClass, "pl-9 max-sm:h-11")} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Open PO number, vendor or grade" autoComplete="off" />
        </label>
        <p role="status" aria-live="polite" className="w-full text-[13px] text-muted-foreground">
          {list.data ? <>Showing {table.rows.length.toLocaleString("en-IN")} of {list.data.total.toLocaleString("en-IN")} open PO{list.data.total === 1 ? "" : "s"}{list.data.total > LIMIT ? ` (first ${LIMIT}; search to narrow)` : ""}</> : "Loading…"}
        </p>
      </div>

      {list.isLoading ? <LoadingState label="Loading open POs…" /> : null}
      {list.isError ? <ErrorState title="Open POs could not be loaded" message={apiErrorText(list.error)} onRetry={() => list.refetch()} /> : null}
      {list.data && !rows.length ? (
        <EmptyQueryState title={query || status !== "ALL" ? "No open PO matches" : "No open POs yet"}
          message={query || status !== "ALL" ? "Clear the search or pick another status." : "An open PO holds a vendor's grades, rates and total kg. Dated deliveries are then booked from it on the purchase planner."}
          action={roles.canCreate && !query && status === "ALL" ? <Link href="/purchase/open-orders/new" className={primaryButton}><Plus className="h-4 w-4" aria-hidden="true" />New open PO</Link> : null} />
      ) : null}

      {rows.length ? (
        <>
          <MeterLegend />
          <ul className="space-y-2 sm:hidden" data-testid="open-po-cards">
            {table.rows.map((row) => (
              <li key={row.id}>
                <Link href={allPlants ? "#" : `/purchase/open-orders/${row.id}`} aria-disabled={allPlants || undefined} onClick={allPlants ? (event) => event.preventDefault() : undefined} className="block rounded-xl border border-border bg-card p-3 active:bg-muted">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-bold text-foreground">{row.open_po_no}</p>
                      <p className="break-words text-[13px] font-semibold text-foreground">{row.supplier_name}</p>
                      <p className="text-[12px] text-muted-foreground">{longDate(row.po_date)} · {row.line_count} grade{row.line_count === 1 ? "" : "s"}{row.valid_till ? ` · valid till ${longDate(row.valid_till)}` : " · no end date"}{allPlants ? ` · ${plantName(row.plant_id)}` : ""}</p>
                    </div>
                    <OpenOrderStatusPill order={row} />
                  </div>
                  <CallOffMeter className="mt-2" total={row.total_qty_kg} calledOff={row.called_off_kg} received={row.received_kg} pending={row.pending_kg} balance={row.balance_kg} />
                  {row.next_delivery_date ? <p className="mt-1 text-[12px] text-muted-foreground">Next delivery {longDate(row.next_delivery_date)}</p> : null}
                </Link>
              </li>
            ))}
          </ul>
          <div className="erp-panel hidden overflow-hidden rounded-xl sm:block">
            <div className="relative overflow-x-auto">
              <table className="w-full min-w-[1040px] text-left text-[13px]">
                <caption className="sr-only">Open POs: one row per open PO</caption>
                <thead className="border-b border-border bg-muted text-[11.5px] uppercase tracking-[0.05em] text-muted-foreground">
                  <tr>
                    {COLUMNS.map((column) => (
                      <th key={column.key} scope="col" aria-sort={table.ariaSort(column.key)} className={cn("px-2 py-1.5 font-semibold", ["total", "called", "received"].includes(column.key) && "text-right")}>{table.header(column.key)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {table.rows.map((row) => (
                    <tr key={row.id} className="border-b border-border align-top hover:bg-muted/50" data-testid="open-po-row">
                      <td className="px-3 py-2.5">{allPlants ? <span className="whitespace-nowrap font-bold text-foreground">{row.open_po_no}</span> : <Link href={`/purchase/open-orders/${row.id}`} className="whitespace-nowrap font-bold text-signal-teal-ink underline-offset-2 hover:underline">{row.open_po_no}</Link>}{allPlants ? <p className="text-[12px] text-muted-foreground">{plantName(row.plant_id)}</p> : null}{row.revision_no > 1 ? <p className="text-[12px] text-muted-foreground">Amendment {row.revision_no - 1}</p> : null}</td>
                      <td className="whitespace-nowrap px-3 py-2.5">{longDate(row.po_date)}</td>
                      <td className="min-w-[160px] px-3 py-2.5 font-semibold text-foreground">{row.supplier_name}{row.contact_person ? <p className="text-[12px] font-normal text-muted-foreground">{row.contact_person}</p> : null}</td>
                      <td className="max-w-[200px] px-3 py-2.5"><div className="flex flex-wrap gap-1">{row.grades.slice(0, 6).map((grade) => <span key={grade} className="rounded-md border border-border bg-[hsl(var(--surface-2))] px-1.5 text-[11.5px] font-semibold">{grade}</span>)}{row.grades.length > 6 ? <span className="text-[12px] text-muted-foreground">+{row.grades.length - 6}</span> : null}</div></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{kg(row.total_qty_kg)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{kg(row.called_off_kg)}{row.pending_kg > 0 ? <p className="text-[12px] text-signal-amber-ink">{kg(row.pending_kg)} waiting</p> : null}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{kg(row.received_kg)}</td>
                      <td className="min-w-[180px] px-3 py-2.5"><CallOffMeter compact={false} total={row.total_qty_kg} calledOff={row.called_off_kg} received={row.received_kg} pending={row.pending_kg} balance={row.balance_kg} /></td>
                      <td className="whitespace-nowrap px-3 py-2.5">{row.valid_till ? <>{longDate(row.valid_till)}{row.expired ? <p className="text-[12px] font-semibold text-signal-amber-ink">Expired</p> : null}</> : <span className="text-muted-foreground">No end date</span>}</td>
                      <td className="whitespace-nowrap px-3 py-2.5">{row.next_delivery_date ? longDate(row.next_delivery_date) : <span className="text-muted-foreground">None booked</span>}<p className="text-[12px] text-muted-foreground">{row.dated_po_count} dated PO{row.dated_po_count === 1 ? "" : "s"}</p></td>
                      <td className="px-3 py-2.5"><OpenOrderStatusPill order={row} /></td>
                    </tr>
                  ))}
                  {!table.rows.length ? <tr><td colSpan={COLUMNS.length} className="px-4 py-8 text-center text-muted-foreground">No open PO matches the column filters.</td></tr> : null}
                </tbody>
              </table>
            </div>
            <ColumnFilterSummary shown={table.rows.length} total={rows.length} activeCount={table.activeCount} sorted={Boolean(table.sorted)} onClear={table.clearAll} />
          </div>
        </>
      ) : null}
      {roles.canCreate ? null : <p className="flex items-center gap-2 text-[12.5px] text-muted-foreground"><FileSignature className="h-4 w-4" aria-hidden="true" />Open POs are raised by the Store, Planner, plant head or Owner; the Owner approves them.</p>}
    </ProcurementShell>
  )
}
