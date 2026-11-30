"use client"

/**
 * Transport › Reports (R3, 29 Nov 2026; report frame 30 Nov 2026 R2): a tile per report, the two headline ones
 * first (₹/kg per customer, monthly cost per vehicle). Each report opens in the report frame: the period (or
 * month) in the header, 3–4 KPI tiles from the report's totals, the server's plain-language notes, the table
 * with totals, and an Excel download of every column.
 */
import { useRouter, useSearchParams } from "next/navigation"
import { ArrowLeft, BarChart3, Info } from "lucide-react"
import { useMemo, useState, type ReactNode } from "react"

import {
  EmptyState, KpiRow, KpiTile, Refreshing, ReportBoundary, ReportPage, ReportPanel, Segmented, Stagger,
  inrWords, monthWords, num, partState, qty, useReportPeriod, useReportPlant,
  type KpiTileProps,
} from "@/components/reports/frame"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { REPORTS, REPORT_BY_KEY, cellText, excelFormat, excelHeader, type ReportColumn, type ReportDef } from "@/components/transport/report-defs"
import { Field, MonthPicker, apiError, inputClass } from "@/components/transport/transport-ui"
import { RoleGate } from "@/components/workspace/role-gate"
import { useTransportReport, useVehicles } from "@/hooks/use-transport"
import type { ReportKey, ReportParams } from "@/lib/api-transport"
import { MAINT_TYPE_LABEL, TRANSPORT_ROLES, day, monthLabel, thisMonth } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const HUB_PURPOSE =
  "₹/kg per customer, monthly cost per vehicle, mileage, km, driver benefit, maintenance, tyre life and transporter payable. Each opens with this month and downloads to Excel."

function Tiles({ onPick }: { onPick: (key: ReportKey) => void }) {
  const headline = REPORTS.filter((report) => report.headline)
  const rest = REPORTS.filter((report) => !report.headline)
  const tile = (report: ReportDef, big: boolean) => (
    <button key={report.key} type="button" onClick={() => onPick(report.key)} data-testid={`report-tile-${report.key}`}
      className={cn("rf-lift rf-focus group flex h-full min-h-11 flex-col rounded-xl border border-border bg-card p-4 text-left", big ? "sm:p-5" : "")}>
      <span className="flex items-center gap-2 text-[11.5px] font-semibold uppercase tracking-[.05em] text-muted-foreground">
        <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />{big ? "Headline" : "Report"}
      </span>
      <span className={cn("mt-1 font-semibold tracking-tight text-foreground", big ? "text-[17px]" : "text-[15px]")}>{report.title}</span>
      <span className="mt-1 flex-1 text-[13px] leading-5 text-muted-foreground">{report.description}</span>
      <span className="mt-3 text-[12.5px] font-semibold text-primary group-hover:underline">Open report · Excel</span>
    </button>
  )
  return (
    <div className="space-y-3">
      <Stagger className="grid gap-3 md:grid-cols-2">{headline.map((report) => tile(report, true))}</Stagger>
      <Stagger className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{rest.map((report) => tile(report, false))}</Stagger>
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

/** A finite number, or null (null, "", objects and NaN are not figures). */
const figureOf = (value: unknown): number | null => {
  if (value === null || value === undefined || value === "" || typeof value === "object") return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}
const many = (value: number | null, one: string, more: string) => (value === 1 ? one : more)

type Tile = Omit<KpiTileProps, "scope" | "periodTag" | "state"> & { key: string }

/**
 * The 3–4 KPI tiles of a report, from the server's totals (or the summed column when the server sends none).
 * One unit per tile; ₹ in lakh / crore; counts that need a look (unlogged km, no bill) go amber.
 */
function reportTiles(report: ReportDef, rows: any[], totals: Record<string, unknown>, basis: "running" | "full"): Tile[] {
  const sumRows = (pick: (row: any) => unknown) => rows.reduce((sum, row) => sum + (figureOf(pick(row)) ?? 0), 0)
  const total = (key: string): number => {
    const server = figureOf(totals[key])
    if (server !== null) return server
    const column = report.columns.find((item) => item.key === key)
    return sumRows((row) => (column ? column.value(row) : row[key]))
  }
  const ratio = (key: string, top: number, bottom: number): number | null => figureOf(totals[key]) ?? (bottom > 0 ? top / bottom : null)
  const distinct = (pick: (row: any) => unknown) => new Set(rows.map(pick).filter((value) => value !== null && value !== undefined && value !== "")).size
  const countOf = (test: (row: any) => boolean) => rows.filter(test).length

  switch (report.key) {
    case "customer-cost": {
      const trips = total("trips"), kgs = total("kg"), cost = total("cost")
      const perKg = ratio("cost_per_kg", cost, kgs)
      return [
        { key: "trips", label: "Trips", value: trips, unit: many(trips, "trip", "trips") },
        { key: "kg", label: "Kg delivered", value: kgs, unit: "kg" },
        { key: "cost", label: "Transport cost", value: cost, format: "inr", detail: basis === "full" ? "Full cost, with maintenance" : "Running cost" },
        { key: "cost_per_kg", label: "Cost per kg", value: perKg, digits: 2, unit: "₹/kg",
          notMeasured: perKg === null ? { reason: "No kg delivered in this period." } : null },
      ]
    }
    case "vehicle-monthly": {
      const cost = total("total"), kms = total("km"), kgs = total("kg"), fuel = total("fuel_cost")
      const perKm = ratio("cost_per_km", cost, kms), perKg = ratio("cost_per_kg", cost, kgs)
      return [
        { key: "total", label: "Total cost", value: cost, format: "inr", detail: <>Fuel <b>{inrWords(fuel)}</b></> },
        { key: "km", label: "Km run", value: kms, unit: "km" },
        { key: "cost_per_km", label: "Cost per km", value: perKm, digits: 2, unit: "₹/km",
          notMeasured: perKm === null ? { reason: "No km run in this month." } : null },
        { key: "cost_per_kg", label: "Cost per kg", value: perKg, digits: 2, unit: "₹/kg", detail: <><b>{qty(kgs, "kg")}</b> carried</>,
          notMeasured: perKg === null ? { reason: "No kg carried in this month." } : null },
      ]
    }
    case "mileage": {
      const blank = countOf((row) => figureOf(row.mileage) === null)
      const vehicles = distinct((row) => row.vehicle_no)
      return [
        { key: "km", label: "Km run", value: total("km"), unit: "km" },
        { key: "vehicles", label: "Vehicles", value: vehicles, unit: many(vehicles, "vehicle", "vehicles") },
        { key: "blank", label: "Months with no fuel entry", value: blank, unit: many(blank, "month", "months"), tone: blank > 0 ? "warn" : null,
          detail: blank > 0 ? "Mileage is left blank there" : "Every month has fuel" },
      ]
    }
    case "km": {
      const trips = total("trips"), unlogged = total("unlogged_km"), over = total("over_route_trips")
      return [
        { key: "trips", label: "Trips", value: trips, unit: many(trips, "trip", "trips") },
        { key: "trip_km", label: "Trip km", value: total("trip_km"), unit: "km" },
        { key: "unlogged_km", label: "Unlogged km", value: unlogged, unit: "km", tone: unlogged > 0 ? "warn" : null, detail: "Odometer km on no trip" },
        { key: "over_route_trips", label: "Trips over route", value: over, unit: many(over, "trip", "trips"), tone: over > 0 ? "warn" : null },
      ]
    }
    case "driver-benefit": {
      const trips = total("trips")
      return [
        { key: "total", label: "Total benefit", value: total("total"), format: "inr", detail: <><b>{num(trips)}</b> {many(trips, "trip", "trips")}</> },
        { key: "incentive", label: "Incentive", value: total("incentive"), format: "inr" },
        { key: "helper_pay", label: "Helper pay", value: total("helper_pay"), format: "inr" },
        { key: "food", label: "Food", value: total("food"), format: "inr" },
      ]
    }
    case "maintenance-history": {
      const entries = figureOf(totals.events) ?? rows.length
      const vehicles = distinct((row) => row.vehicle_no)
      const byType = (totals.by_type && typeof totals.by_type === "object" ? totals.by_type : {}) as Record<string, unknown>
      const top = Object.entries(byType).map(([type, value]) => [type, figureOf(value) ?? 0] as const).sort((a, b) => b[1] - a[1])[0]
      return [
        { key: "total_cost", label: "Total cost", value: total("total_cost"), format: "inr" },
        { key: "entries", label: "Entries", value: entries, unit: many(entries, "entry", "entries") },
        { key: "vehicles", label: "Vehicles", value: vehicles, unit: many(vehicles, "vehicle", "vehicles") },
        { key: "top", label: "Most spent on", value: top && top[1] > 0 ? top[1] : null, format: "inr",
          detail: top && top[1] > 0 ? <b>{MAINT_TYPE_LABEL[top[0] as keyof typeof MAINT_TYPE_LABEL] || "Other"}</b> : null,
          notMeasured: top && top[1] > 0 ? null : { label: "None", reason: "No maintenance cost in this period." } },
      ]
    }
    case "tyre-life": {
      const tyres = figureOf(totals.tyres) ?? rows.length
      const fitted = countOf((row) => (row.still_fitted ?? !row.removed_on) === true)
      const noKm = countOf((row) => figureOf(row.km_run) === null)
      return [
        { key: "tyres", label: "Tyres", value: tyres, unit: many(tyres, "tyre", "tyres") },
        { key: "fitted", label: "Still fitted", value: fitted, unit: many(fitted, "tyre", "tyres") },
        { key: "rate", label: "Tyre cost", value: total("rate"), format: "inr", detail: "Rate of the tyres listed" },
        { key: "no_km", label: "No km run yet", value: noKm, unit: many(noKm, "tyre", "tyres"), tone: noKm > 0 ? "warn" : null,
          detail: noKm > 0 ? "Odometer at fitting or now not known" : "Every tyre has km" },
      ]
    }
    case "transporter-payable": {
      const trips = total("trips")
      const noBill = new Set(rows.flatMap((row) => (row.bills || []).filter((bill: any) => !bill.bill_no).map((bill: any) => bill.trip_id || bill.trip_no))).size
      return [
        { key: "freight", label: "Freight payable", value: total("freight"), format: "inr" },
        { key: "trips", label: "Trips", value: trips, unit: many(trips, "trip", "trips") },
        { key: "kg", label: "Kg carried", value: total("kg"), unit: "kg" },
        { key: "no_bill", label: "No bill number yet", value: noBill, unit: many(noBill, "trip", "trips"), tone: noBill > 0 ? "warn" : null,
          detail: noBill > 0 ? "Match these with the transporter's bills" : "Every trip has its bill" },
      ]
    }
    default:
      return []
  }
}

function ReportView({ report, onBack }: { report: ReportDef; onBack: () => void }) {
  const isRange = report.filters.includes("range")
  const isMonth = report.filters.includes("month")
  const period = useReportPeriod()
  const { plantName } = useReportPlant()
  const [month, setMonth] = useState(thisMonth())
  const [vehicleId, setVehicleId] = useState("")
  const [basis, setBasis] = useState<"running" | "full">("running")
  const [busy, setBusy] = useState(false)
  const [excelError, setExcelError] = useState("")
  const vehicles = useVehicles(report.filters.includes("vehicle"))
  const from = period.from
  const to = period.to
  const params: ReportParams = {
    ...(isRange ? { from, to } : {}),
    ...(isMonth ? { month } : {}),
    ...(report.filters.includes("vehicle") && vehicleId ? { vehicle_id: vehicleId } : {}),
    ...(report.filters.includes("basis") ? { basis } : {}),
  }
  const query = useTransportReport<any>(report.key, params)
  const rows = useMemo(() => query.data?.rows || [], [query.data])
  const notes = query.data?.notes || []
  const serverTotals = (query.data?.totals || {}) as Record<string, unknown>
  const vehicleName = (vehicles.data?.items || []).find((row) => row.id === vehicleId)?.vehicle_no
  const filterLine = [
    isRange ? `${day(from)} to ${day(to)}` : "",
    isMonth ? monthLabel(month) : "",
    report.filters.includes("vehicle") ? (vehicleName || "All vehicles") : "",
    report.filters.includes("basis") ? (basis === "full" ? "Full cost (with maintenance at ₹/km)" : "Running cost") : "",
  ].filter(Boolean).join(" · ")
  const periodTag = isRange ? period.tag : monthWords(month, false)
  const state = partState(query)

  // On screen a few columns ride as the muted second line of another (screenHidden / sub), so a wide report fits
  // 1366 px; the Excel file keeps every column.
  const columns: Array<TableColumn<any>> = report.columns.filter((column) => !column.screenHidden).map((column, index) => ({
    key: column.key, label: column.screenLabel || column.label, align: column.kind === "text" || column.kind === "date" || column.kind === "month" ? "left" : "right",
    value: (row) => column.value(row),
    // Figures stay on one line; free text (work, spares, bills) wraps so the table fits without a sideways scroll.
    className: column.kind === "text" && index > 0 ? "min-w-[8rem] max-w-[18rem]" : undefined,
    render: (row) => {
      const sub = column.sub?.(row)
      return <span className={index === 0 ? "font-semibold" : undefined}><span className={column.kind === "text" ? "break-words" : "whitespace-nowrap"}>{cellText(column, row)}</span>{sub ? <span className="block min-w-[6.5rem] text-[11.5px] font-normal leading-snug text-muted-foreground">{sub}</span> : null}</span>
    },
  }))
  const totals: Record<string, string> = {}
  report.columns.forEach((column) => {
    const value = serverTotals[column.key]
    if (value !== undefined && value !== null && typeof value !== "object") totals[column.key] = cellText({ ...column, value: () => value as number }, {})
    else if (column.sum) totals[column.key] = cellText({ ...column, value: () => rows.reduce((sum, row) => sum + (Number(column.value(row)) || 0), 0) }, {})
  })
  const tiles = reportTiles(report, rows, serverTotals, basis)

  const runExcel = async () => {
    if (!rows.length) { setExcelError(query.data ? "There are no rows in this period to put in the file." : "Wait for the report to load."); return }
    setBusy(true)
    setExcelError("")
    try {
      await downloadExcel(report, rows, serverTotals, notes, filterLine, `transport-${report.key}-${isMonth ? month : `${from}-to-${to}`}`)
    } catch (error) {
      setExcelError(apiError(error))
    } finally {
      setBusy(false)
    }
  }

  const hasFilterRow = isMonth || report.filters.includes("vehicle") || report.filters.includes("basis")
  let filters: ReactNode = null
  if (hasFilterRow) {
    filters = (
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3" aria-label="Filters">
        {isMonth ? <MonthPicker value={month} onChange={setMonth} id="report-month" /> : null}
        {report.filters.includes("vehicle") ? (
          <Field label="Vehicle" htmlFor="report-vehicle" className="min-w-[160px] max-w-xs flex-1">
            <select id="report-vehicle" className={inputClass} value={vehicleId} onChange={(event) => setVehicleId(event.target.value)}>
              <option value="">All vehicles</option>
              {(vehicles.data?.items || []).map((row) => <option key={row.id} value={row.id}>{row.vehicle_no}</option>)}
            </select>
          </Field>
        ) : null}
        {report.filters.includes("basis") ? (
          <div className="space-y-1">
            <span className="block text-[12.5px] font-semibold text-muted-foreground">Cost basis</span>
            <Segmented<"running" | "full"> ariaLabel="Cost basis" value={basis} onChange={setBasis}
              className="max-sm:[&_button]:min-h-11"
              options={[{ key: "running", label: "Running cost" }, { key: "full", label: "Full cost", title: "With maintenance at ₹/km" }]} />
          </div>
        ) : null}
        <p role="status" className="w-full text-[12.5px] text-muted-foreground">{filterLine}{query.isFetching && query.data ? " · refreshing…" : ""}</p>
      </div>
    )
  }

  return (
    <ReportPage
      title={report.title}
      purpose={report.description}
      breadcrumb={[{ label: "Reports", href: "/workspace/reports" }, { label: "Transport reports", href: "/transport/reports" }]}
      plant={plantName}
      period={isRange ? period : undefined}
      compare={false}
      hasNowFigures={false}
      onRefresh={() => void query.refetch()}
      refreshing={query.isFetching}
      onExcel={() => void runExcel()}
      excelBusy={busy}
      actions={
        <button type="button" onClick={onBack} className="erp-btn-secondary rf-focus inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />All transport reports
        </button>
      }
      testId={`report-${report.key}`}
    >
      {filters}

      <Refreshing busy={query.isPlaceholderData}>
        <KpiRow cols={tiles.length === 3 ? 3 : 4}>
          {tiles.map(({ key, ...tile }) => (
            <KpiTile key={key} {...tile} scope="period" periodTag={periodTag} state={state} testId={`report-kpi-${key}`} />
          ))}
        </KpiRow>
      </Refreshing>

      {notes.length ? (
        <section aria-label="Read with these notes" className="rounded-xl border border-signal-blue-line bg-signal-blue-soft px-4 py-3 text-[13px] text-signal-blue-ink" data-testid="report-notes">
          <p className="flex items-center gap-2 font-semibold"><Info className="h-4 w-4" aria-hidden="true" />Read with these notes</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-6 text-[12.5px] leading-5 text-foreground">{notes.map((note) => <li key={note}>{note}</li>)}</ul>
        </section>
      ) : null}
      {excelError ? <p role="alert" className="text-[13px] text-signal-rose-ink">The Excel file could not be made: {excelError}</p> : null}

      <ReportPanel title="Rows" hint="Sorted as the server sends them; totals at the bottom." state={state} skeletonHeight={280}
        extra={rows.length ? <span className="text-[12px] tabular-nums text-muted-foreground">{num(rows.length)} {many(rows.length, "row", "rows")}</span> : null}>
        {rows.length ? (
          <Refreshing busy={query.isPlaceholderData}>
            <DataTable rows={rows} columns={columns} totals={totals} testId="report-table" caption={report.title} dense={columns.length > 6}
              rowKey={(row) => JSON.stringify([report.columns[0].value(row), report.columns[1]?.value(row), row.id, row.month, row.date, row.serial_no, row.fitted_on, row.trip_no, row.driver_id])} />
          </Refreshing>
        ) : (
          <EmptyState title={isMonth ? "Nothing in this month" : "Nothing in this period"}
            hint={`Closed trips, fuel and maintenance of the ${isMonth ? "month" : "period"} make this report. Change the ${isMonth ? "month" : "dates"}${report.filters.includes("vehicle") ? " or the vehicle" : ""}.`} />
        )}
      </ReportPanel>
    </ReportPage>
  )
}

function ReportsPage() {
  const router = useRouter()
  const params = useSearchParams()
  const { plantName } = useReportPlant()
  const key = params?.get("report") as ReportKey | null
  const report = key ? REPORT_BY_KEY[key] : null
  const pick = (next: ReportKey | null) => router.replace(next ? `/transport/reports?report=${next}` : "/transport/reports", { scroll: false })
  if (report) return <ReportView key={report.key} report={report} onBack={() => pick(null)} />
  return (
    <ReportPage title="Transport reports" purpose={HUB_PURPOSE} breadcrumb={[{ label: "Reports", href: "/workspace/reports" }]} plant={plantName}
      onPrint={null} hasNowFigures={false} testId="transport-reports">
      <Tiles onPick={pick} />
    </ReportPage>
  )
}

export default function Page() {
  return <RoleGate allow={[...TRANSPORT_ROLES.reports]}><ReportBoundary><ReportsPage /></ReportBoundary></RoleGate>
}
