"use client"

/**
 * Transport › Reports (R3, 29 Nov 2026): a tile per report, the two headline ones first (₹/kg per customer,
 * monthly cost per vehicle). Each report has its filters, a table with totals, the server's plain-language
 * caveats, and an Excel download.
 */
import { useRouter, useSearchParams } from "next/navigation"
import { ArrowLeft, BarChart3, FileSpreadsheet, Info } from "lucide-react"
import { Suspense, useMemo, useState } from "react"

import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { REPORTS, REPORT_BY_KEY, cellText, excelFormat, excelHeader, type ReportColumn, type ReportDef } from "@/components/transport/report-defs"
import { Field, MonthPicker, apiError, inputClass, primaryButton, secondaryButton } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { Segmented } from "@/components/workspace/segmented"
import { useTransportReport, useVehicles } from "@/hooks/use-transport"
import type { ReportKey, ReportParams } from "@/lib/api-transport"
import { TRANSPORT_ROLES, day, monthLabel, monthStart, thisMonth, todayIst } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

function Tiles({ onPick }: { onPick: (key: ReportKey) => void }) {
  const headline = REPORTS.filter((report) => report.headline)
  const rest = REPORTS.filter((report) => !report.headline)
  const tile = (report: ReportDef, big: boolean) => (
    <button key={report.key} type="button" onClick={() => onPick(report.key)} data-testid={`report-tile-${report.key}`}
      className={cn("group flex h-full flex-col rounded-2xl border border-border bg-card p-4 text-left transition hover:border-signal-cyan-line hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", big ? "sm:p-5" : "")}>
      <span className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-[.05em] text-muted-foreground"><BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />{big ? "Headline" : "Report"}</span>
      <span className={cn("mt-1 font-semibold text-foreground", big ? "text-[17px]" : "text-[15px]")}>{report.title}</span>
      <span className="mt-1 flex-1 text-[13px] leading-5 text-muted-foreground">{report.description}</span>
      <span className="mt-3 text-[12.5px] font-semibold text-signal-cyan-ink">Open report · Excel</span>
    </button>
  )
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">{headline.map((report) => tile(report, true))}</div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{rest.map((report) => tile(report, false))}</div>
    </div>
  )
}

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement("a")
  anchor.href = url
  anchor.download = name
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/** Excel of what the report shows: title and filters, the columns with units, a totals row and the notes. */
async function downloadExcel(report: ReportDef, rows: any[], totals: Record<string, unknown>, notes: string[], filterLine: string, fileStem: string) {
  const ExcelJS = await import("exceljs")
  // Every column of the report: the screen-only merged ones are left out, the ones merged away on screen are in.
  const excelColumns = report.columns.filter((column) => !column.screenOnly)
  const workbook = new ExcelJS.Workbook()
  // Excel refuses * ? : \ / [ ] in a sheet name ("₹/kg per customer").
  const sheet = workbook.addWorksheet(report.short.replace(/[*?:\\/[\]]/g, " ").replace(/\s+/g, " ").trim().slice(0, 31))
  sheet.addRow([report.title]).font = { bold: true, size: 13 }
  sheet.addRow([filterLine])
  sheet.addRow([])
  sheet.addRow(excelColumns.map((column) => excelHeader(column, rows))).font = { bold: true }
  const raw = (column: ReportColumn, row: any) => {
    const value = column.value(row)
    if (column.kind === "text" || column.kind === "month" || column.kind === "date") return cellText(column, row) === "—" ? "" : cellText(column, row)
    return value === null || value === undefined || value === "" ? null : Number(value)
  }
  for (const row of rows) sheet.addRow(excelColumns.map((column) => raw(column, row)))
  const totalCells = excelColumns.map((column, index) => {
    const value = totals[column.key]
    if (value !== undefined && value !== null && typeof value !== "object") return Number(value)
    if (column.sum) return rows.reduce((sum, row) => sum + (Number(column.value(row)) || 0), 0)
    return index === 0 ? "Total" : null
  })
  sheet.addRow(totalCells).font = { bold: true }
  excelColumns.forEach((column, index) => {
    const format = excelFormat(column)
    const col = sheet.getColumn(index + 1)
    if (format) col.numFmt = format
    col.width = column.kind === "text" ? (column.key === "parts" || column.key === "bills" || column.key === "description" ? 48 : 24) : 15
  })
  sheet.views = [{ state: "frozen", ySplit: 4 }]
  if (notes.length) {
    sheet.addRow([])
    sheet.addRow(["Notes"]).font = { bold: true }
    for (const note of notes) sheet.addRow([note])
  }
  const buffer = await workbook.xlsx.writeBuffer()
  save(new Blob([buffer], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), `${fileStem}.xlsx`)
}

function ReportView({ report, onBack }: { report: ReportDef; onBack: () => void }) {
  const month0 = thisMonth()
  const [from, setFrom] = useState(monthStart(month0))
  const [to, setTo] = useState(todayIst())
  const [month, setMonth] = useState(month0)
  const [vehicleId, setVehicleId] = useState("")
  const [basis, setBasis] = useState<"running" | "full">("running")
  const [busy, setBusy] = useState(false)
  const [excelError, setExcelError] = useState("")
  const vehicles = useVehicles(report.filters.includes("vehicle"))
  const params: ReportParams = {
    ...(report.filters.includes("range") ? { from, to } : {}),
    ...(report.filters.includes("month") ? { month } : {}),
    ...(report.filters.includes("vehicle") && vehicleId ? { vehicle_id: vehicleId } : {}),
    ...(report.filters.includes("basis") ? { basis } : {}),
  }
  const query = useTransportReport<any>(report.key, params)
  const rows = useMemo(() => query.data?.rows || [], [query.data])
  const notes = query.data?.notes || []
  const serverTotals = (query.data?.totals || {}) as Record<string, unknown>
  const vehicleName = (vehicles.data?.items || []).find((row) => row.id === vehicleId)?.vehicle_no
  const filterLine = [
    report.filters.includes("range") ? `${day(from)} to ${day(to)}` : "",
    report.filters.includes("month") ? monthLabel(month) : "",
    report.filters.includes("vehicle") ? (vehicleName || "All vehicles") : "",
    report.filters.includes("basis") ? (basis === "full" ? "Full cost (with maintenance at ₹/km)" : "Running cost") : "",
  ].filter(Boolean).join(" · ")

  // On screen a few columns ride as the muted second line of another (screenHidden / sub), so a wide report fits
  // 1366 px; the Excel file keeps every column.
  const columns: Array<TableColumn<any>> = report.columns.filter((column) => !column.screenHidden).map((column, index) => ({
    key: column.key, label: column.label, align: column.kind === "text" || column.kind === "date" || column.kind === "month" ? "left" : "right",
    value: (row) => column.value(row),
    render: (row) => {
      const sub = column.sub?.(row)
      return <span className={index === 0 ? "font-semibold" : undefined}><span className="whitespace-nowrap">{cellText(column, row)}</span>{sub ? <span className="block min-w-[6.5rem] text-[11.5px] font-normal leading-snug text-muted-foreground">{sub}</span> : null}</span>
    },
  }))
  const totals: Record<string, string> = {}
  report.columns.forEach((column) => {
    const value = serverTotals[column.key]
    if (value !== undefined && value !== null && typeof value !== "object") totals[column.key] = cellText({ ...column, value: () => value as number }, {})
    else if (column.sum) totals[column.key] = cellText({ ...column, value: () => rows.reduce((sum, row) => sum + (Number(column.value(row)) || 0), 0) }, {})
  })

  return (
    <div className="space-y-4" data-testid={`report-${report.key}`}>
      <button type="button" onClick={onBack} className="inline-flex min-h-11 items-center gap-1 text-[13px] font-semibold text-muted-foreground hover:text-foreground sm:min-h-8"><ArrowLeft className="h-4 w-4" aria-hidden="true" />All transport reports</button>
      <PageHeader title={report.title} description={report.description}
        actions={<button type="button" className={primaryButton} disabled={busy || !rows.length} data-testid="report-excel"
          onClick={async () => { setBusy(true); setExcelError(""); try { await downloadExcel(report, rows, serverTotals, notes, filterLine, `transport-${report.key}-${report.filters.includes("month") ? month : `${from}-to-${to}`}`) } catch (error) { setExcelError(apiError(error)) } finally { setBusy(false) } }}>
          <FileSpreadsheet className="h-4 w-4" aria-hidden="true" />{busy ? "Preparing…" : "Download Excel"}</button>} />
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
        {report.filters.includes("range") ? (
          <>
            <Field label="From" htmlFor="report-from" className="min-w-[140px] flex-1"><input id="report-from" type="date" className={inputClass} value={from} max={to} onChange={(event) => event.target.value && setFrom(event.target.value)} /></Field>
            <Field label="To" htmlFor="report-to" className="min-w-[140px] flex-1"><input id="report-to" type="date" className={inputClass} value={to} min={from} onChange={(event) => event.target.value && setTo(event.target.value)} /></Field>
          </>
        ) : null}
        {report.filters.includes("month") ? <MonthPicker value={month} onChange={setMonth} id="report-month" /> : null}
        {report.filters.includes("vehicle") ? (
          <Field label="Vehicle" htmlFor="report-vehicle" className="min-w-[160px] flex-1">
            <select id="report-vehicle" className={inputClass} value={vehicleId} onChange={(event) => setVehicleId(event.target.value)}>
              <option value="">All vehicles</option>
              {(vehicles.data?.items || []).map((row) => <option key={row.id} value={row.id}>{row.vehicle_no}</option>)}
            </select>
          </Field>
        ) : null}
        {report.filters.includes("basis") ? (
          <div className="space-y-1"><span className="block text-[12.5px] font-semibold text-muted-foreground">Cost basis</span>
            <Segmented<"running" | "full"> kind="choice" label="Cost basis" value={basis} onChange={setBasis} options={[{ value: "running", label: "Running cost" }, { value: "full", label: "Full cost" }]} /></div>
        ) : null}
        {report.filters.includes("range") ? (
          <div className="flex gap-2">
            <button type="button" className={secondaryButton} onClick={() => { setFrom(monthStart(month0)); setTo(todayIst()) }}>This month</button>
          </div>
        ) : null}
        <p role="status" className="w-full text-[12.5px] text-muted-foreground">{filterLine}{query.isFetching && query.data ? " · refreshing…" : ""}</p>
      </div>

      {notes.length ? (
        <div className="rounded-xl border border-signal-blue-line bg-signal-blue-soft px-4 py-3 text-[13px] text-signal-blue-ink" data-testid="report-notes">
          <p className="flex items-center gap-2 font-semibold"><Info className="h-4 w-4" aria-hidden="true" />Read with these notes</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-6 text-foreground">{notes.map((note) => <li key={note}>{note}</li>)}</ul>
        </div>
      ) : null}
      {excelError ? <p role="alert" className="text-[13px] text-signal-rose-ink">The Excel file could not be made: {excelError}</p> : null}

      {query.isLoading ? <LoadingState label="Working out the report…" /> : query.isError ? <ErrorState title="This report did not load" message={apiError(query.error)} onRetry={() => query.refetch()} /> : !rows.length ? (
        <EmptyQueryState title="Nothing in this period" message="Closed trips, fuel and maintenance of the period make this report. Change the dates or the vehicle." />
      ) : (
        <DataTable rows={rows} columns={columns} totals={totals} testId="report-table" caption={report.title} dense={columns.length > 8}
          rowKey={(row) => JSON.stringify([report.columns[0].value(row), report.columns[1]?.value(row), row.id, row.month, row.date, row.serial_no, row.fitted_on, row.trip_no, row.driver_id])} />
      )}
    </div>
  )
}

function ReportsPage() {
  const router = useRouter()
  const params = useSearchParams()
  const key = params?.get("report") as ReportKey | null
  const report = key ? REPORT_BY_KEY[key] : null
  const pick = (next: ReportKey | null) => router.replace(next ? `/transport/reports?report=${next}` : "/transport/reports", { scroll: false })
  if (report) return <ReportView key={report.key} report={report} onBack={() => pick(null)} />
  return (
    <div className="space-y-4">
      <PageHeader title="Transport reports" description="₹/kg per customer, monthly cost per vehicle, mileage, km, driver benefit, maintenance, tyre life and transporter payable. Each opens with this month and downloads to Excel." />
      <Tiles onPick={pick} />
    </div>
  )
}

export default function Page() {
  return <RoleGate allow={[...TRANSPORT_ROLES.reports]}><Suspense fallback={<LoadingState label="Loading reports…" />}><ReportsPage /></Suspense></RoleGate>
}
