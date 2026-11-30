"use client"

// 30 Nov 2026 Reports R4: Suppliers & paper (was Supplier & reels; decision 12, server addition 5).
// "Which paper mill gives us good paper, on time, at the right weight and rate?" Per supplier: paper received,
// first-pass QC, rejects, weight short (the 20 / 50 kg rule), on time against dated POs and ₹/kg, with the
// reels and GRNs behind each row; per grade; ₹/kg by month; loss % once winder shifts are reconciled.
import { useMemo, useState } from "react"
import Link from "next/link"

import { RoleGate } from "@/components/workspace/role-gate"
import { Pill } from "@/components/reports/material/bits"
import {
  BarList,
  CHART,
  CompareLine,
  DrawerFacts,
  EmptyState,
  KpiRow,
  KpiTile,
  MissingData,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Refreshing,
  SERIES,
  dateWords,
  exportReportExcel,
  inr,
  inrWords,
  num,
  partState,
  pct,
  qty,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { useAuth } from "@/context/AuthContext"
import { useGsmBfLoss, useSupplierLoss } from "@/hooks/use-analytics"
import { useSuppliersReport, type SupplierGrade, type SupplierReel, type SupplierRow } from "@/hooks/use-report-material"

const TARGET = 95
const rate = (value: number | null | undefined) => (value === null || value === undefined ? "—" : `₹${num(value, 2)}/kg`)

function ReelList({ reels }: { reels: SupplierReel[] }) {
  const columns: Array<ReportColumn<SupplierReel>> = [
    { key: "reel", header: "Reel", card: "title", sortValue: (row) => row.reel_code, cell: (row) => <span><b>{row.reel_code}</b><span className="block text-[11.5px] text-muted-foreground">{row.grade}</span></span> },
    { key: "grn", header: "GRN", card: "meta", sortValue: (row) => row.received_date, cell: (row) => <span>{row.grn_no || "—"}<span className="block text-[11.5px] text-muted-foreground">{dateWords(row.received_date)}</span></span> },
    { key: "kg", header: "Billed", align: "right", card: "value", sortValue: (row) => row.billed_kg, cell: (row) => qty(row.billed_kg, "kg") },
    { key: "short", header: "Short", align: "right", card: "fact", sortValue: (row) => row.short_kg, cell: (row) => (row.weighed_kg === null ? <span className="text-muted-foreground">Not weighed</span> : <span className={(row.short_kg || 0) >= 20 ? "font-semibold text-signal-rose-ink" : undefined}>{qty(row.short_kg, "kg")}</span>) },
    { key: "qc", header: "QC", card: "fact", sortValue: (row) => row.qc, cell: (row) => <Pill tone={row.qc === "Rejected" ? "alert" : row.qc === "Passed first time" ? "good" : row.qc === "Not inspected" ? "muted" : "warn"}>{row.qc}</Pill> },
  ]
  return (
    <ReportTable
      caption="Reels received"
      columns={columns}
      rows={reels}
      rowKey={(row) => row.reel_id}
      rowHref={(row) => `/inventory/genealogy?reel=${encodeURIComponent(row.reel_id)}`}
      pageSize={25}
      empty={{ title: "No reels received from this supplier in the period." }}
    />
  )
}

function Suppliers() {
  const period = useReportPeriod()
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const { activePlant } = useAuth()
  const q = useSuppliersReport({ from: period.from, to: period.to })
  const lossSupplier = useSupplierLoss(period.from, period.to, activePlant || undefined)
  const lossGsm = useGsmBfLoss(period.from, period.to, activePlant || undefined)
  const data = q.data
  const s = data?.summary
  const before = data?.compare?.summary || {}
  const beforeSuppliers = data?.compare?.suppliers || {}
  const meta = data?.meta
  const state = partState(q, "summary")
  const vs = { label: period.compareLabel }
  const tag = period.tag
  const [tab, setTab] = useState<"suppliers" | "grades">("suppliers")
  const [excelBusy, setExcelBusy] = useState(false)

  const suppliers = useMemo(() => data?.suppliers || [], [data])
  const grades = useMemo(() => data?.grades || [], [data])
  const reelsBySupplier = useMemo(() => {
    const map = new Map<string, SupplierReel[]>()
    for (const reel of data?.reels || []) {
      const list = map.get(reel.supplier_key) || []
      list.push(reel)
      map.set(reel.supplier_key, list)
    }
    return map
  }, [data])
  const grnsBySupplier = useMemo(() => {
    const map = new Map<string, NonNullable<typeof data>["grns"]>()
    for (const grn of data?.grns || []) {
      const list = map.get(grn.supplier_key) || []
      list.push(grn)
      map.set(grn.supplier_key, list)
    }
    return map
  }, [data])
  const trendGrades = (data?.rate_grades || []).slice(0, 5)

  const supplierColumns: Array<ReportColumn<SupplierRow>> = [
    {
      key: "name", header: "Supplier", card: "title", sortValue: (row) => row.supplier_name,
      cell: (row) => <span><b>{row.supplier_name}</b><span className="block text-[11.5px] text-muted-foreground">{row.grades.slice(0, 3).map((g) => g.grade).join(", ") || "No paper received"}{allPlants ? ` · ${row.plants.join(", ")}` : ""}</span></span>,
    },
    { key: "kg", header: "Received", align: "right", card: "value", sortValue: (row) => row.kg, cell: (row) => <span>{qty(row.kg, "kg")}<span className="block text-[11.5px] text-muted-foreground">{qty(row.reels, "reels")}</span></span> },
    {
      key: "fp", header: "First pass", align: "right", card: "fact", sortValue: (row) => row.first_pass_percent,
      cell: (row) => (row.lots ? <span><b className={(row.first_pass_percent ?? 100) < TARGET ? "text-signal-rose-ink" : "text-signal-emerald-ink"}>{pct(row.first_pass_percent)}</b><span className="block text-[11.5px] text-muted-foreground">{num(row.rejected)} rejected of {num(row.lots)}</span></span> : <span className="text-muted-foreground">Not inspected</span>),
    },
    {
      key: "short", header: "Weight short", align: "right", card: "fact", sortValue: (row) => row.short_kg,
      cell: (row) => (row.bills ? <span className={row.bills_short ? "font-semibold text-signal-rose-ink" : undefined}>{qty(row.short_kg, "kg")}<span className="block text-[11.5px] font-normal text-muted-foreground">{num(row.bills_short)} of {num(row.bills)} bills over 20 kg</span></span> : <span className="text-muted-foreground">No bill weighed</span>),
    },
    {
      key: "ot", header: "On time", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => row.on_time_percent,
      cell: (row) => (row.on_time_measured > 0 ? <span><b>{pct(row.on_time_percent)}</b><span className="block text-[11.5px] text-muted-foreground">{num(row.on_time_in_full)} of {num(row.on_time_measured)} dated POs</span></span> : <span className="text-muted-foreground">{row.open ? `${num(row.open)} still open` : "None due"}</span>),
    },
    {
      key: "rate", header: "₹/kg", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => row.rate_per_kg,
      cell: (row) => <span>{rate(row.rate_per_kg)}<CompareLine current={row.rate_per_kg} compare={{ ...vs, previous: beforeSuppliers[row.supplier_key]?.rate_per_kg ?? null, good: "down" }} className="font-semibold" /></span>,
    },
  ]

  const gradeColumns: Array<ReportColumn<SupplierGrade>> = [
    { key: "grade", header: "Grade", card: "title", sortValue: (row) => row.grade, cell: (row) => <span><b>{row.grade}</b><span className="block text-[11.5px] text-muted-foreground">{[row.gsm ? `${num(row.gsm)} GSM` : null, row.bf ? `BF ${num(row.bf)}` : null, row.suppliers.join(", ")].filter(Boolean).join(" · ")}</span></span> },
    { key: "kg", header: "Received", align: "right", card: "value", sortValue: (row) => row.kg, cell: (row) => <span>{qty(row.kg, "kg")}<span className="block text-[11.5px] text-muted-foreground">{qty(row.reels, "reels")}</span></span> },
    { key: "fp", header: "First pass", align: "right", card: "fact", sortValue: (row) => row.first_pass_percent, cell: (row) => (row.lots ? <b className={(row.first_pass_percent ?? 100) < TARGET ? "text-signal-rose-ink" : undefined}>{pct(row.first_pass_percent)}</b> : <span className="text-muted-foreground">Not inspected</span>) },
    { key: "short", header: "Short (reels)", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => row.short_kg, cell: (row) => qty(row.short_kg, "kg") },
    { key: "rate", header: "₹/kg", align: "right", card: "fact", sortValue: (row) => row.rate_per_kg, cell: (row) => rate(row.rate_per_kg) },
  ]

  const supplierDrawer = {
    title: (row: SupplierRow) => row.supplier_name,
    subtitle: (row: SupplierRow) => `${period.label}${allPlants ? ` · ${row.plants.join(", ")}` : ""}`,
    body: (row: SupplierRow) => {
      const grns = grnsBySupplier.get(row.supplier_key) || []
      return (
        <div className="space-y-4">
          <DrawerFacts
            items={[
              { label: "Paper received", value: `${qty(row.kg, "kg")} · ${qty(row.reels, "reels")}` },
              { label: "Value", value: <span title={inr(row.value_inr, 2)}>{inrWords(row.value_inr)}</span> },
              { label: "First pass", value: row.lots ? `${pct(row.first_pass_percent)} (${num(row.first_pass)} of ${num(row.lots)})` : "Not inspected" },
              { label: "Rejected / sent back", value: `${num(row.rejected)} / ${num(row.returned)}` },
              { label: "Weight short (bills)", value: row.bills ? `${qty(row.short_kg, "kg")} · ${num(row.bills_short)} of ${num(row.bills)} bills over 20 kg` : "No bill weighed" },
              { label: "On time", value: row.on_time_measured ? `${pct(row.on_time_percent)} · ${num(row.on_time_in_full)} of ${num(row.on_time_measured)} dated POs` : "No dated PO due" },
              { label: "Average rate", value: rate(row.rate_per_kg) },
            ]}
          />
          {row.grades.length ? (
            <div>
              <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Grades</p>
              <BarList unit="kg" rows={row.grades.map((grade, index) => ({ key: grade.grade, label: grade.grade, value: grade.kg, color: SERIES[index % SERIES.length], detail: qty(grade.reels, "reels") }))} />
            </div>
          ) : null}
          {grns.length ? (
            <div>
              <p className="mb-1 text-[12px] font-semibold text-muted-foreground">GRNs · {num(grns.length)}</p>
              <ul className="divide-y divide-border rounded-lg border border-border text-[12.5px]">
                {grns.slice(0, 12).map((grn) => (
                  <li key={grn.receipt_id}>
                    <Link href={`/purchase/receipts/${grn.receipt_id}`} className="rf-row rf-focus flex items-center justify-between gap-2 px-2.5 py-1.5 max-sm:min-h-11">
                      <span><b>{grn.grn_no}</b> · {dateWords(grn.received_date)}</span>
                      <span className="tabular-nums text-muted-foreground">{qty(grn.kg, "kg")} · {qty(grn.reels, "reels")}{grn.short_kg >= 20 ? ` · ${qty(grn.short_kg, "kg")} short` : ""}</span>
                    </Link>
                  </li>
                ))}
              </ul>
              {grns.length > 12 ? <p className="mt-1 text-[11.5px] text-muted-foreground">The latest 12 of {num(grns.length)}; all are in the reels below and in Purchase › Receipts.</p> : null}
            </div>
          ) : null}
          <div>
            <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Reels · {num((reelsBySupplier.get(row.supplier_key) || []).length)}</p>
            <ReelList reels={reelsBySupplier.get(row.supplier_key) || []} />
          </div>
        </div>
      )
    },
  }

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Suppliers and paper",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [
          { name: "Suppliers", rows: suppliers, columns: [
            { head: "Supplier", width: 28, value: (row: SupplierRow) => row.supplier_name },
            { head: "Reels", width: 8, value: (row: SupplierRow) => row.reels, fmt: "0" },
            { head: "Received kg", width: 12, value: (row: SupplierRow) => row.kg, fmt: "#,##0" },
            { head: "Value ₹", width: 14, value: (row: SupplierRow) => row.value_inr, fmt: "#,##0.00" },
            { head: "Lots inspected", width: 10, value: (row: SupplierRow) => row.lots, fmt: "0" },
            { head: "First pass %", width: 10, value: (row: SupplierRow) => row.first_pass_percent, fmt: "0.0" },
            { head: "Rejected", width: 9, value: (row: SupplierRow) => row.rejected, fmt: "0" },
            { head: "Weight short kg", width: 12, value: (row: SupplierRow) => row.short_kg, fmt: "#,##0.0" },
            { head: "Bills short", width: 9, value: (row: SupplierRow) => row.bills_short, fmt: "0" },
            { head: "On time %", width: 9, value: (row: SupplierRow) => row.on_time_percent, fmt: "0.0" },
            { head: "₹/kg", width: 9, value: (row: SupplierRow) => row.rate_per_kg, fmt: "0.00" },
          ] },
          { name: "Grades", rows: grades, columns: [
            { head: "Grade", width: 24, value: (row: SupplierGrade) => row.grade },
            { head: "Suppliers", width: 30, value: (row: SupplierGrade) => row.suppliers.join(", ") },
            { head: "Reels", width: 8, value: (row: SupplierGrade) => row.reels, fmt: "0" },
            { head: "Received kg", width: 12, value: (row: SupplierGrade) => row.kg, fmt: "#,##0" },
            { head: "First pass %", width: 10, value: (row: SupplierGrade) => row.first_pass_percent, fmt: "0.0" },
            { head: "₹/kg", width: 9, value: (row: SupplierGrade) => row.rate_per_kg, fmt: "0.00" },
          ] },
          { name: "Reels", rows: data?.reels || [], columns: [
            { head: "Reel", width: 12, value: (row: SupplierReel) => row.reel_code },
            { head: "Supplier", width: 26, value: (row: SupplierReel) => row.supplier_name },
            { head: "Grade", width: 18, value: (row: SupplierReel) => row.grade },
            { head: "GRN", width: 12, value: (row: SupplierReel) => row.grn_no },
            { head: "Received", width: 12, value: (row: SupplierReel) => dateWords(row.received_date) },
            ...(allPlants ? [{ head: "Plant", width: 12, value: (row: SupplierReel) => plantNameOf(row.plant_id) }] : []),
            { head: "Billed kg", width: 10, value: (row: SupplierReel) => row.billed_kg, fmt: "#,##0.0" },
            { head: "Weighed kg", width: 10, value: (row: SupplierReel) => row.weighed_kg, fmt: "#,##0.0" },
            { head: "Short kg", width: 9, value: (row: SupplierReel) => row.short_kg, fmt: "#,##0.0" },
            { head: "₹/kg", width: 8, value: (row: SupplierReel) => row.rate_per_kg, fmt: "0.00" },
            { head: "QC", width: 16, value: (row: SupplierReel) => row.qc },
          ] },
        ],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const lossRows = (lossSupplier.data?.rows || []).slice(0, 8)
  const gsmRows = (lossGsm.data?.rows || []).slice(0, 8)
  const noLoss = !lossSupplier.isLoading && !lossGsm.isLoading && !lossRows.length && !gsmRows.length

  return (
    <ReportPage
      title="Suppliers & paper"
      purpose="Which paper mill gives us good paper, on time, at the right weight and rate?"
      plant={plantName}
      period={period}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => q.refetch()}
      refreshing={q.isFetching}
      onExcel={suppliers.length ? excel : undefined}
      excelBusy={excelBusy}
      hasNowFigures={false}
      testId="suppliers-paper-page"
    >
      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={5}>
          <KpiTile
            label="Paper received"
            scope="period"
            periodTag={tag}
            value={s?.received_kg}
            unit="kg"
            state={state}
            detail={s ? <><b>{qty(s.received_reels, "reels")}</b> · {inrWords(s.received_value)}</> : null}
            compare={{ ...vs, previous: before.received_kg, good: "none" }}
            info={{ how: meta?.rules?.rate || "Reels on GRNs dated in the period, billed kg.", period: period.label, calculatedAt: meta?.calculated_at }}
          />
          <KpiTile
            label="First-pass QC"
            scope="period"
            periodTag={tag}
            value={s?.first_pass_percent}
            format="percent"
            state={state}
            tone={s?.first_pass_percent !== null && s?.first_pass_percent !== undefined && s.first_pass_percent < TARGET ? "alert" : null}
            notMeasured={s && !s.lots_inspected ? { reason: "No reel received in the period was inspected", fix: { href: "/quality/incoming", label: "Incoming QC" } } : null}
            detail={s ? <><b>{num(s.first_pass_lots)} of {num(s.lots_inspected)}</b> reels · {num(s.rejected_lots)} rejected · target {TARGET}%</> : null}
            compare={{ ...vs, previous: before.first_pass_percent }}
            info={{ how: meta?.rules?.first_pass || "", period: period.label }}
          />
          <KpiTile
            label="Weight short"
            scope="period"
            periodTag={tag}
            value={s?.weight_short_kg}
            unit="kg"
            state={state}
            tone={s?.bills_short ? "alert" : null}
            notMeasured={s && !s.bills_checked ? { label: "Not weighed", reason: "No bill was fully weighed in the period", fix: { href: "/quality/incoming", label: "Weigh the lots" } } : null}
            detail={s ? <><b>{num(s.bills_short)}</b> of {num(s.bills_checked)} bills over 20 kg</> : null}
            compare={{ ...vs, previous: before.weight_short_kg, good: "down" }}
            info={{ how: meta?.rules?.weight_short || "", period: period.label }}
          />
          <KpiTile
            label="On time"
            scope="period"
            periodTag={tag}
            value={s?.on_time_percent}
            format="percent"
            state={state}
            notMeasured={s && !s.dated_pos_decided ? { reason: s.dated_pos_due ? `${num(s.dated_pos_due)} dated POs are due but still open` : "No dated PO was due in these months", fix: { href: "/purchase/open-orders", label: "Open POs" } } : null}
            detail={s ? <><b>{num(s.on_time_in_full)} of {num(s.dated_pos_decided)}</b> dated POs in full by the date + 1 day</> : null}
            compare={{ ...vs, previous: before.on_time_percent }}
            info={{ how: meta?.rules?.on_time || "", period: "By delivery month" }}
          />
          <KpiTile
            label="Average rate"
            scope="period"
            periodTag={tag}
            value={s?.rate_per_kg}
            unit="₹/kg"
            digits={2}
            state={state}
            notMeasured={s && s.rate_per_kg === null && s.received_kg ? { reason: "No reel received in the period has a rate", fix: { href: "/inventory/rm-costing", label: "RM costing" } } : null}
            detail="GRN value ÷ kg, reels with a rate"
            compare={{ ...vs, previous: before.rate_per_kg, good: "down" }}
          />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />

      <ReportPanel
        title={tab === "suppliers" ? "Per supplier" : "Per grade"}
        hint={tab === "suppliers" ? "Most paper first. Tap a supplier for its grades, GRNs and reels." : "Each grade of paper received, with its suppliers."}
        state={state}
        tabs={[{ key: "suppliers", label: "Suppliers", count: suppliers.length }, { key: "grades", label: "Grades", count: grades.length }]}
        tab={tab}
        onTabChange={setTab}
      >
        {tab === "suppliers" ? (
          <ReportTable
            caption="Suppliers, most paper received first"
            columns={supplierColumns}
            rows={suppliers}
            rowKey={(row) => row.supplier_key}
            drawer={supplierDrawer}
            rowTone={(row) => ((row.first_pass_percent ?? 100) < TARGET || row.bills_short ? "warn" : null)}
            empty={{ title: "No paper received in this period.", hint: "GRNs dated in the period show here.", action: { href: "/purchase/receipts", label: "Receipts" } }}
            testId="suppliers-table"
          />
        ) : (
          <ReportTable caption="Paper grades received" columns={gradeColumns} rows={grades} rowKey={(row) => row.grade} empty={{ title: "No paper received in this period." }} />
        )}
      </ReportPanel>

      <ReportGrid>
        <ReportPanel title="Rate by month" hint="₹/kg per grade on the GRNs of each month (six months to the period's end). One unit." state={state}>
          <ReportBarChart
            data={data?.rate_trend || []}
            x="month"
            granularity="month"
            unit="₹/kg"
            height={220}
            series={trendGrades.map((grade, index) => ({ key: grade, label: grade, color: SERIES[index % SERIES.length] }))}
            emptyText="No rated paper received in these months."
            ariaLabel={`₹ per kg by month for ${trendGrades.join(", ")}`}
          />
        </ReportPanel>
        <ReportPanel title="Loss % per supplier and grade" hint="Theoretical yield against the winder reconciliation, per reel supplier and GSM / BF." state={partState(lossSupplier)}>
          {noLoss ? (
            <EmptyState title="No winder shift is reconciled in this period; loss % needs it." hint="Reconcile winder shifts to see the loss per supplier and per GSM / BF." action={{ href: "/production/reconciliation", label: "Month-end close" }} />
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <p className="mb-1 text-[12px] font-semibold text-muted-foreground">By supplier</p>
                <BarList unit="%" rows={lossRows.map((row: any) => ({ key: String(row.supplier_name || row.supplier_id), label: row.supplier_name || "Unknown supplier", value: row.loss_percentage, color: Number(row.loss_percentage) > 5 ? CHART.bad : CHART.neutral }))} emptyText="No reconciled shift." />
              </div>
              <div>
                <p className="mb-1 text-[12px] font-semibold text-muted-foreground">By GSM / BF</p>
                <BarList unit="%" rows={gsmRows.map((row: any) => ({ key: `${row.gsm}-${row.bf}`, label: `${row.gsm ?? "?"} GSM · BF ${row.bf ?? "?"}`, value: row.loss_percentage, color: Number(row.loss_percentage) > 5 ? CHART.bad : CHART.neutral }))} emptyText="No reconciled shift." />
              </div>
            </div>
          )}
          {[...(lossSupplier.data?.notes || [])].slice(0, 2).map((note) => <p key={note} className="mt-2 text-[12px] text-signal-amber-ink">{note}</p>)}
        </ReportPanel>
      </ReportGrid>
    </ReportPage>
  )
}

export default function SuppliersPaperPage() {
  return (
    <RoleGate allow={["Store", "PlantManager", "Purchase", "QC", "InwardQC", "Planner"]}>
      <ReportBoundary>
        <Suppliers />
      </ReportBoundary>
    </RoleGate>
  )
}
