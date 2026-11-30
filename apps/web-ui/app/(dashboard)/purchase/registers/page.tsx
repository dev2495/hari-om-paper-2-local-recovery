"use client"

// Purchase registers: the export page. 30 Nov 2026 Reports R4: the report frame's header, period and KPI look;
// the preview shows the register's rows in the period, 25 at a time with Show more, the main columns on screen
// and every field in the row's drawer. Excel, CSV and the A3 / A4 prints still carry the whole register.
// On All plants it says to pick a plant (each register lists one plant's documents).
import { useMemo, useState } from "react"
import { Download, FileSpreadsheet, Printer } from "lucide-react"

import {
  DrawerFacts,
  EmptyState,
  KpiRow,
  KpiTile,
  ReportBoundary,
  ReportPage,
  ReportPanel,
  ReportTable,
  Refreshing,
  dateWords,
  daysBetween,
  num,
  partState,
  useReportPeriod,
  useReportPlant,
  words,
  type ReportColumn,
} from "@/components/reports/frame"
import { usePurchaseRegister } from "@/hooks/use-report-material"
import { purchaseApi } from "@/lib/api"
import { cn } from "@/lib/utils"

const registers = [
  { key: "receipts", title: "GRN receipt register", grain: "One received material line", date: "received_date", fields: "Manual or PO source, vendor, invoice, received quantity, approved and invoice rates, QC and commercial hold" },
  { key: "po-lines", title: "PO line register", grain: "One current saved PO line", date: "po_date", fields: "Series, revision, vendor, material/spec, ordered/received/open kg, expected and actual units, rate, amount, approval and fulfillment" },
  { key: "inward-lots", title: "Inward and lot register", grain: "One physical reel or coil (AIT / reel number)", date: "inward_date", fields: "PO/revision/GRN/invoice, vendor reel, AT, form, width, original/current kg, PO and invoice rates, QC and commercial state" },
  { key: "discrepancies", title: "Invoice difference register", grain: "One receipt-invoice allocation", date: "created_at", fields: "Vendor, PO, invoice, item, kg, both rates, signed delta, claimable value, owner and resolution" },
  { key: "debit-notes", title: "Debit note register", grain: "One commercial claim document", date: "created_at", fields: "Document, vendor, status, total, settled and open amount with immutable source lines" },
  { key: "schedule", title: "Monthly schedule", grain: "One dated material/vendor entry", date: "date", fields: "Plan, date/day, material, vendor, form, kg, expected units, converted quantity and state" },
  { key: "stock-policies", title: "Stock policy register", grain: "One material policy version", date: null, fields: "Safety, reorder, target, recovery, lead time, MOQ, multiple, recipients, creator and activation" },
  { key: "rm-costing", title: "RM cost register", grain: "One material current posture", date: null, fields: "Base and landed planning cost, currency, active/latest version, effective date and missing-state visibility" },
] as const

type Row = Record<string, unknown>
const DATE_KEYS = ["received_date", "po_date", "inward_date", "note_date", "date", "plan_date", "effective_date", "created_at"]
const IDENTITY = ["grn_no", "po_no", "at_no", "debit_note_no", "item_code", "plan"]
const isoDay = (value: unknown) => (typeof value === "string" && /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(0, 10) : null)
// Register columns come from the server's keys: say them as words, with the trade's own short forms.
const HEADER_WORDS: Record<string, string> = { grn: "GRN", po: "PO", gst: "GST", gstin: "GSTIN", ait: "AIT", at: "AT", qc: "QC", moq: "MOQ", rm: "RM", fg: "FG", uom: "Unit", inr: "₹", id: "ID", no: "no.", kg: "kg" }
const header = (column: string) => {
  const text = column.split("_").filter(Boolean).map((part) => HEADER_WORDS[part.toLowerCase()] ?? part.toLowerCase()).join(" ")
  return text.charAt(0).toUpperCase() + text.slice(1)
}
function cellText(column: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—"
  if (typeof value === "object") return JSON.stringify(value)
  const day = isoDay(value)
  if (day && (column.endsWith("_date") || column.endsWith("_at") || column === "date")) return dateWords(day)
  if (typeof value === "number") return num(value, 2)
  if (typeof value === "string" && /(^|_)(uom|unit)$/.test(column)) return value.toLowerCase()
  // status / kind codes (PO_LINKED, MANUAL, QC_HOLD) as words; codes with digits (AIT numbers, item codes) stay
  if (typeof value === "string" && /^[A-Z][A-Z_]+$/.test(value) && value.length > 2 && !column.endsWith("_code") && !column.endsWith("_no")) return words(value)
  return String(value)
}

function Registers() {
  const period = useReportPeriod()
  const { plantName, allPlants } = useReportPlant()
  const [selectedKey, setSelectedKey] = useState<(typeof registers)[number]["key"]>(registers[0].key)
  const selected = registers.find((row) => row.key === selectedKey) || registers[0]
  const q = usePurchaseRegister(selectedKey, !allPlants)
  const payload = q.data || { items: [], columns: [], row_count: 0 }
  const columnsAll: string[] = useMemo(() => payload.columns || [], [payload.columns])
  const dateKey = (selected.date && columnsAll.includes(selected.date) ? selected.date : DATE_KEYS.find((key) => columnsAll.includes(key))) || null
  const inPeriod: Row[] = useMemo(() => {
    const items = (payload.items || []) as Row[]
    const keyed = items.map((row, index) => ({ ...row, __key: String(index) }))
    if (!dateKey) return keyed
    return keyed.filter((row) => {
      const day = isoDay(row[dateKey])
      return day !== null && day >= period.from && day <= period.to
    })
  }, [payload.items, dateKey, period.from, period.to])
  const latest = useMemo(() => {
    if (!dateKey) return null
    return ((payload.items || []) as Row[]).reduce<string | null>((max, row) => {
      const day = isoDay(row[dateKey])
      return day && (!max || day > max) ? day : max
    }, null)
  }, [payload.items, dateKey])
  const state = partState(q)

  const shown = useMemo(() => {
    const identity = IDENTITY.filter((key) => columnsAll.includes(key))
    const rest = columnsAll.filter((key) => !identity.includes(key) && key !== "plant_id" && !key.endsWith("_id"))
    return [...identity, ...(dateKey && !identity.includes(dateKey) ? [dateKey] : []), ...rest.filter((key) => key !== dateKey)].slice(0, 7)
  }, [columnsAll, dateKey])
  const columns: Array<ReportColumn<Row>> = shown.map((column, index) => ({
    key: column,
    header: header(column),
    card: index === 0 ? "title" : column === dateKey ? "meta" : "fact",
    hideBelow: index >= 5 ? "xl" : index >= 3 ? "lg" : undefined,
    align: payload.items?.some((row: Row) => typeof row[column] === "number") ? "right" : undefined,
    sortValue: (row: Row) => {
      const value = row[column]
      return typeof value === "number" ? value : value === null || value === undefined ? null : String(value)
    },
    cell: (row: Row) => <span className={index === 0 ? "font-semibold" : undefined}>{cellText(column, row[column])}</span>,
  }))

  return (
    <ReportPage
      title="Purchase registers"
      purpose="The complete purchase records: preview the rows of the period here, export the whole register to Excel or CSV, or print it."
      breadcrumb={[{ label: "Purchase", href: "/purchase" }]}
      plant={plantName}
      period={allPlants ? undefined : period}
      compare={false}
      onRefresh={allPlants ? undefined : () => q.refetch()}
      refreshing={q.isFetching}
      onPrint={null}
      hasNowFigures={!allPlants}
      testId="purchase-registers-page"
    >
      {allPlants ? (
        <EmptyState title="Pick a plant at the top." hint="Each register lists one plant's documents, so the rows and their numbers never mix plants." />
      ) : (
        <>
          <ReportPanel title="Registers" hint="Pick a register to preview it. Excel and CSV carry every row and field; the prints repeat the document number on each section.">
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
              {registers.map((register) => (
                <article key={register.key} className={cn("rf-lift relative flex flex-col rounded-xl border p-3.5", selectedKey === register.key ? "border-primary/45 bg-accent/60" : "border-border bg-card")}>
                  <button type="button" onClick={() => setSelectedKey(register.key)} aria-pressed={selectedKey === register.key} className="rf-focus absolute inset-0 z-0 rounded-xl" aria-label={`Preview the ${register.title}`} />
                  <div className="pointer-events-none relative z-[1]">
                    <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
                    <h2 className="mt-2 text-[13.5px] font-semibold">{register.title}</h2>
                    <p className="text-[12px] font-semibold text-muted-foreground">{register.grain}</p>
                    <p className="mt-1.5 text-[12px] leading-5 text-muted-foreground">{register.fields}</p>
                  </div>
                  <div className="relative z-[1] mt-auto flex flex-wrap gap-1.5 pt-2.5">
                    <a className="erp-btn-secondary inline-flex min-h-8 items-center gap-1 rounded-lg px-2 text-[12px] font-semibold max-sm:min-h-11" href={purchaseApi.registerExportUrl(register.key, "xlsx")}><Download className="h-3.5 w-3.5" aria-hidden="true" />Excel</a>
                    <a className="erp-btn-secondary inline-flex min-h-8 items-center gap-1 rounded-lg px-2 text-[12px] font-semibold max-sm:min-h-11" href={purchaseApi.registerExportUrl(register.key, "csv")}><Download className="h-3.5 w-3.5" aria-hidden="true" />CSV</a>
                  </div>
                </article>
              ))}
            </div>
          </ReportPanel>

          <Refreshing busy={q.isPlaceholderData}>
            <KpiRow cols={3}>
              <KpiTile label={dateKey ? "Rows in the period" : "Rows"} scope={dateKey ? "period" : "now"} periodTag={period.tag} value={inPeriod.length} unit="rows" state={state}
                detail={dateKey ? <>by {header(dateKey).toLowerCase()}</> : "this register has no date; every row shows"} />
              <KpiTile label="All rows" scope="now" value={payload.row_count} unit="rows" state={state} detail="in the Excel, CSV and prints" />
              <KpiTile label="Latest entry" scope="now" value={latest ? Math.max(0, daysBetween(latest, period.today)) : null} unit="days ago" state={state}
                notMeasured={!latest ? { label: dateKey ? "No rows yet" : "No date", reason: dateKey ? "Nothing in this register yet" : "This register is a current list" } : null}
                detail={latest ? <>on <b>{dateWords(latest)}</b></> : null} />
            </KpiRow>
          </Refreshing>

          <ReportPanel
            title={selected.title}
            hint={`${selected.grain}. ${dateKey ? `Rows of ${period.label}, newest first.` : "Every row."} Tap a row for every field.`}
            state={state}
            extra={
              <span className="rf-print-hide flex gap-1.5">
                <a className="erp-btn-secondary inline-flex min-h-8 items-center gap-1 rounded-lg px-2 text-[12px] font-semibold max-sm:min-h-11" href={purchaseApi.registerPdfUrl(selectedKey, "A3")} target="_blank" rel="noreferrer"><Printer className="h-3.5 w-3.5" aria-hidden="true" />A3 · all rows</a>
                <a className="erp-btn-secondary inline-flex min-h-8 items-center gap-1 rounded-lg px-2 text-[12px] font-semibold max-sm:min-h-11" href={purchaseApi.registerPdfUrl(selectedKey, "A4")} target="_blank" rel="noreferrer">A4 · all rows</a>
              </span>
            }
          >
            <ReportTable
              key={selectedKey}
              caption={`${selected.title}, ${dateKey ? "newest first" : "as listed"}`}
              columns={columns}
              rows={inPeriod}
              rowKey={(row) => String(row.__key)}
              initialSort={dateKey ? { key: dateKey, dir: "desc" } : undefined}
              drawer={{
                title: (row) => cellText(shown[0] || "", row[shown[0] || ""]),
                subtitle: () => selected.title,
                body: (row) => <DrawerFacts items={columnsAll.map((column) => ({ label: header(column), value: cellText(column, row[column]) }))} />,
              }}
              empty={{ title: dateKey ? `No rows in ${period.label}.` : "No rows in this register.", hint: payload.row_count ? `The register has ${num(payload.row_count)} rows in other periods; Excel and CSV carry them all.` : "Nothing saved for this plant yet." }}
              testId="register-preview"
            />
          </ReportPanel>
        </>
      )}
    </ReportPage>
  )
}

export default function ProcurementRegistersPage() {
  return (
    <ReportBoundary>
      <Registers />
    </ReportBoundary>
  )
}
