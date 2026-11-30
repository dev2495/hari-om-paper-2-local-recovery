"use client"

// 30 Nov 2026 Reports R4: Material check (was Material variance), plan section 12 and decision 9.
// "Did we use what the recipes say, once the month is counted?" Each material says Counted or Count needed;
// until it is counted, issued against recipe is a grey provisional gap, never "Within the limit". The reasons
// in words (slitter cards missing, another paper in the recipe, a general recipe code matched by type),
// kg and pcs apart, no bridge chart, and the link to Month-end close to enter the count.
import { useMemo, useState } from "react"
import Link from "next/link"

import { RoleGate } from "@/components/workspace/role-gate"
import { Pill, Reasons, type PillTone, type Reason } from "@/components/reports/material/bits"
import {
  BarList,
  CHART,
  DrawerFacts,
  HeadlineBand,
  KpiRow,
  KpiTile,
  MissingData,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Refreshing,
  Segmented,
  exportReportExcel,
  num,
  partState,
  qty,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { useVarianceReport } from "@/hooks/use-analytics"

type Material = {
  plant_id: string
  code: string
  item_id: string | null
  name: string
  material_type: string | null
  material_label: string
  unit: string
  general_code: boolean
  recipe: number
  own_recipe: number
  issued: number
  actual: number | null
  counted: boolean
  count_source: "month_end_count" | "month_end_actual" | null
  status: "COUNT_NEEDED" | "WITHIN" | "OVER" | "UNDER" | "NO_USE" | "MATCHED"
  status_label: string
  gap: number | null
  provisional_gap: number | null
  matched_to: string | null
  matched_from: string[]
  reasons: Reason[]
  allowed_gap: number | null
}

type UnitTotal = {
  unit: string
  items: number
  active_items: number
  counted_items: number
  recipe: number
  issued: number
  provisional_gap: number
  all_counted: boolean
  actual: number | null
  gap: number | null
}

const STATUS_TONE: Record<Material["status"], PillTone> = { COUNT_NEEDED: "muted", WITHIN: "good", OVER: "alert", UNDER: "warn", NO_USE: "muted", MATCHED: "info" }

const signed = (value: number | null | undefined, unit: string) =>
  value === null || value === undefined ? "—" : `${value > 0 ? "+" : value < 0 ? "−" : ""}${qty(Math.abs(value), unit)}`

function GapCell({ row }: { row: Material }) {
  if (row.counted) {
    return <span className={row.status === "OVER" ? "font-semibold text-signal-rose-ink" : row.status === "UNDER" ? "font-semibold text-signal-amber-ink" : "font-semibold"}>{signed(row.gap, row.unit)}</span>
  }
  if (row.provisional_gap === null) return <span className="text-muted-foreground">—</span>
  return (
    <span className="text-muted-foreground" title="Issued less recipe use. Provisional until the month-end count gives the actual use.">
      {signed(row.provisional_gap, row.unit)}
      <span className="block text-[11px]">provisional</span>
    </span>
  )
}

function MaterialCheck() {
  const period = useReportPeriod()
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const q = useVarianceReport({ startDate: period.from, endDate: period.to, granularity: period.granularity })
  const data: any = q.data
  const s = data?.summary || {}
  const meta = data?.meta
  const [unit, setUnit] = useState<string>("kg")
  const [showIdle, setShowIdle] = useState(false)
  const [excelBusy, setExcelBusy] = useState(false)

  const materials: Material[] = useMemo(() => (data?.materials || []) as Material[], [data])
  const totals: UnitTotal[] = useMemo(() => (s.totals_by_unit || []) as UnitTotal[], [s.totals_by_unit])
  const units = totals.map((group) => group.unit)
  const shownUnit = units.includes(unit) ? unit : units[0] || "kg"
  const group = totals.find((row) => row.unit === shownUnit)
  const kg = totals.find((row) => row.unit === "kg")
  const pcs = totals.find((row) => row.unit === "pcs")
  const inUnit = materials.filter((row) => row.unit === shownUnit && row.status !== "MATCHED")
  const active = inUnit.filter((row) => row.status !== "NO_USE")
  const idle = inUnit.filter((row) => row.status === "NO_USE")
  const matched = materials.filter((row) => row.status === "MATCHED")
  const state = partState(q, "status")
  const monthWord = s.month_word || period.tag
  // The tiles' period tag in three letters ("Nov", as the period line at the top): a full month name squeezes the label on a phone.
  const tileTag = /^[A-Z][a-z]+$/.test(monthWord) ? monthWord.slice(0, 3) : monthWord
  const running = s.month_state === "RUNNING"
  const closed = s.month_state === "CLOSED" || s.month_state === "APPROVED"
  const closeHref = s.close_href || "/production/reconciliation"
  const counted = s.counted_items ?? null
  const total = s.total_items ?? null
  const slitReason = materials.flatMap((row) => row.reasons || []).find((reason) => reason.key === "slitting_card_missing")
  const gapRows = useMemo(
    () =>
      (kg ? materials.filter((row) => row.unit === "kg" && !row.counted && (row.provisional_gap || 0) !== 0) : [])
        .sort((a, b) => Math.abs(b.provisional_gap || 0) - Math.abs(a.provisional_gap || 0))
        .slice(0, 8),
    [materials, kg],
  )

  const sentence =
    total === null
      ? null
      : `${running ? `${monthWord} is still open. ` : closed ? `${monthWord} is closed. ` : ""}Actual use is counted for ${num(counted)} of ${num(total)} materials${
          s.active_items != null ? ` (${num(s.active_items)} used this month)` : ""
        }.${s.all_counted ? "" : " Until a material is counted, issued against recipe is a provisional gap, not a verdict."}`

  const columns: Array<ReportColumn<Material>> = [
    {
      key: "name",
      header: "Material",
      card: "title",
      sortValue: (row) => row.name,
      cell: (row) => (
        <span className="block min-w-0">
          <span className="block font-semibold">{row.name}</span>
          <span className="block text-[11.5px] text-muted-foreground">
            {row.code} · {row.material_label}
            {allPlants ? ` · ${plantNameOf(row.plant_id)}` : ""}
            {row.matched_from?.length ? ` · recipe also as ${row.matched_from.join(", ")}` : ""}
          </span>
        </span>
      ),
    },
    { key: "recipe", header: "Recipe use", align: "right", card: "fact", sortValue: (row) => row.recipe, cell: (row) => qty(row.recipe, row.unit) },
    { key: "issued", header: "Issued", align: "right", card: "fact", sortValue: (row) => row.issued, cell: (row) => qty(row.issued, row.unit) },
    {
      key: "actual",
      header: "Actual use",
      align: "right",
      card: "fact",
      sortValue: (row) => (row.counted ? row.actual : null),
      cell: (row) => (row.counted ? qty(row.actual, row.unit) : <span className="text-muted-foreground">Count needed</span>),
    },
    { key: "gap", header: "Gap", align: "right", card: "value", sortValue: (row) => Math.abs((row.counted ? row.gap : row.provisional_gap) || 0), cell: (row) => <GapCell row={row} /> },
    { key: "status", header: "Status", card: "meta", sortValue: (row) => row.status_label, cell: (row) => <Pill tone={STATUS_TONE[row.status]}>{row.status_label}</Pill> },
    { key: "why", header: "Why", hideBelow: "lg", width: "30%", cell: (row) => <Reasons compact reasons={row.reasons} /> },
  ]

  const drawer = {
    title: (row: Material) => row.name,
    subtitle: (row: Material) => `${row.code} · ${row.material_label}${allPlants ? ` · ${plantNameOf(row.plant_id)}` : ""}`,
    body: (row: Material) => (
      <div className="space-y-4">
        <DrawerFacts
          items={[
            { label: "Status", value: <Pill tone={STATUS_TONE[row.status]}>{row.status_label}</Pill> },
            { label: "Recipe use", value: qty(row.recipe, row.unit) },
            row.matched_from?.length ? { label: "Of which general code", value: `${row.matched_from.join(", ")}: ${qty(row.recipe - row.own_recipe, row.unit)}` } : null,
            { label: "Issued from the store", value: qty(row.issued, row.unit) },
            { label: "Actual use", value: row.counted ? qty(row.actual, row.unit) : "Count needed" },
            { label: row.counted ? "Gap (actual − recipe)" : "Provisional gap (issued − recipe)", value: row.counted ? signed(row.gap, row.unit) : signed(row.provisional_gap, row.unit) },
            row.allowed_gap !== null && row.allowed_gap !== undefined ? { label: "Allowed gap", value: qty(row.allowed_gap, row.unit) } : null,
            row.counted ? { label: "Counted from", value: row.count_source === "month_end_count" ? "The approved month-end count" : "The month-end actual entered" } : null,
          ]}
        />
        <div>
          <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Why recipe and issue differ</p>
          <Reasons reasons={row.reasons} />
        </div>
      </div>
    ),
    footer: (row: Material) => (
      <div className="flex flex-wrap gap-2">
        <Link href={closeHref} className="erp-btn-primary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">
          {row.counted ? "Month-end close ›" : "Enter the count in Month-end close ›"}
        </Link>
        {row.item_id ? (
          <Link href={`/inventory/ledger?item_id=${encodeURIComponent(row.item_id)}&start=${period.from.slice(0, 8)}01&end=${period.to}`} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">
            Stock book ›
          </Link>
        ) : null}
      </div>
    ),
  }

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Material check",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: s.month_label || period.label,
        sheets: [{
          name: "Materials",
          rows: materials.filter((row) => row.status !== "MATCHED"),
          columns: [
            { head: "Material", width: 28, value: (row: Material) => row.name },
            { head: "Code", width: 18, value: (row: Material) => row.code },
            { head: "Type", width: 12, value: (row: Material) => row.material_label },
            ...(allPlants ? [{ head: "Plant", width: 14, value: (row: Material) => plantNameOf(row.plant_id) }] : []),
            { head: "Unit", width: 6, value: (row: Material) => row.unit },
            { head: "Recipe use", width: 12, value: (row: Material) => row.recipe, fmt: "#,##0.00" },
            { head: "Issued", width: 12, value: (row: Material) => row.issued, fmt: "#,##0.00" },
            { head: "Actual use", width: 12, value: (row: Material) => (row.counted ? row.actual : "Count needed") },
            { head: "Gap", width: 12, value: (row: Material) => (row.counted ? row.gap : null), fmt: "#,##0.00" },
            { head: "Provisional gap", width: 14, value: (row: Material) => (row.counted ? null : row.provisional_gap), fmt: "#,##0.00" },
            { head: "Status", width: 18, value: (row: Material) => row.status_label },
            { head: "Why", width: 60, value: (row: Material) => (row.reasons || []).map((reason) => reason.text).join("; ") },
          ],
        }],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const countFix = { href: closeHref, label: "Enter the count in Month-end close" }
  const vs = { label: period.compareLabel }

  return (
    <ReportPage
      title="Material check"
      purpose="Did we use what the recipes say, once the month is counted? Per material, kg and pcs apart."
      plant={plantName}
      period={period}
      periodPresets={["this-month", "last-month", "custom"]}
      calculatedAt={meta?.calculated_at}
      onRefresh={() => q.refetch()}
      refreshing={q.isFetching}
      onExcel={materials.length ? excel : undefined}
      excelBusy={excelBusy}
      testId="material-check-page"
    >
      <HeadlineBand
        state={partState(q, "status")}
        title={s.month_label ? `${s.month_label}${running ? " · still open" : closed ? " · closed" : ""}` : "Material check"}
        sentence={sentence}
        chips={[
          { label: "Counted", value: total === null ? "—" : `${num(counted)} of ${num(total)}`, detail: s.all_counted ? "every material in use" : "materials", tone: s.all_counted ? "good" : "warn", href: closeHref },
          { label: "Count needed", value: num(s.count_needed_items), detail: "used this month, not counted", tone: s.count_needed_items ? "warn" : null, href: closeHref },
          ...(slitReason ? [{ label: "Slitting cards", value: "Missing", detail: slitReason.text.split(" issued")[0], tone: "alert" as const, href: "/reports/slitting" }] : []),
          ...(s.matched_codes ? [{ label: "General codes", value: num(s.matched_codes), detail: "matched to the item issued, by type", href: undefined }] : []),
        ]}
      />
      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={5}>
          <KpiTile
            label="Issued · kg"
            scope="period"
            periodTag={tileTag}
            value={kg?.issued}
            unit="kg"
            state={state}
            detail={kg ? <>paper, adhesive, parchment · <b>{num(kg.active_items)} materials</b></> : null}
            compare={{ ...vs, previous: data?.compare?.summary?.ledger_kg, good: "none" }}
            info={{ how: "Kilograms issued from the store in the month (the stock book), materials in kg only. Boxes and other pieces are counted apart.", period: s.month_label, calculatedAt: meta?.calculated_at }}
          />
          <KpiTile
            label="Recipe use · kg"
            scope="period"
            periodTag={tileTag}
            value={kg?.recipe}
            unit="kg"
            state={state}
            detail="what the job cards' recipes say, with normal wastage"
            info={{ how: "Recipe (spec) use of the job cards closed in the month, with the normal wastage allowed. A general recipe code such as ADHESIVE is counted on the adhesive issued, by type.", period: s.month_label, calculatedAt: meta?.calculated_at }}
          />
          <KpiTile
            label="Provisional gap · kg"
            scope="period"
            periodTag={tileTag}
            value={kg && kg.counted_items < kg.active_items ? kg.provisional_gap : null}
            unit="kg"
            state={state}
            notMeasured={kg && kg.active_items > 0 && kg.counted_items >= kg.active_items ? { label: "Counted", reason: "Every kg material in use is counted; see the gap per material" } : null}
            detail={<span className="text-muted-foreground">issued − recipe on materials not counted yet; grey until counted</span>}
            info={{ how: "Issued less recipe use, for the materials whose month-end count is missing. It is not a loss or a gain until the count gives the actual use.", period: s.month_label }}
          />
          <KpiTile
            label="Gap on counted"
            scope="period"
            periodTag={tileTag}
            value={s.all_counted ? s.variance_percent : s.counted_variance_percent}
            format="percent"
            state={state}
            notMeasured={
              s.all_counted || (s.counted_variance_percent !== null && s.counted_variance_percent !== undefined)
                ? null
                : { label: "Count needed", reason: total === null ? "No month-end figures" : `Actual use is counted for ${num(counted)} of ${num(total)} materials`, fix: countFix }
            }
            detail={s.all_counted ? "actual − recipe, every material counted" : <>on <b>{num(counted)} counted</b> {counted === 1 ? "material" : "materials"} only</>}
            info={{ how: "Actual use (month-end count) less recipe use, as a share of recipe use, in kg. Shown for all materials only once every material in use is counted; before that, only on the counted ones and labelled so.", period: s.month_label }}
          />
          <KpiTile
            label="Packing · pcs"
            scope="period"
            periodTag={tileTag}
            value={pcs?.issued}
            unit="pcs"
            state={state}
            notMeasured={!pcs || (pcs.active_items === 0 && pcs.recipe === 0) ? { label: "Not used", reason: "No boxes or other pieces in the recipes or issued this month" } : null}
            detail={pcs ? <>issued · recipe <b>{qty(pcs.recipe, "pcs")}</b> · never added to kg</> : null}
          />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />

      {/* The material table runs the full width: its "Why" column holds sentences (cut to a few letters beside the side panels). */}
      <ReportPanel
          title="Material by material"
          hint="Biggest gap first. Grey gaps are provisional until the month-end count. Tap a material for its figures and links."
          state={state}
          action={{ href: closeHref, label: "Month-end close" }}
          extra={units.length > 1 ? (
            <Segmented
              size="sm"
              ariaLabel="Unit"
              value={shownUnit}
              onChange={setUnit}
              options={totals.map((row) => ({ key: row.unit, label: row.unit, count: row.items }))}
            />
          ) : null}
        >
          <ReportTable
            caption={`Materials in ${shownUnit}, biggest gap first`}
            columns={columns}
            rows={active}
            rowKey={(row) => `${row.plant_id}:${row.code}`}
            drawer={drawer}
            rowTone={(row) => (row.status === "OVER" ? "alert" : row.status === "UNDER" ? "warn" : null)}
            empty={{ title: `No ${shownUnit} material was used this month.`, hint: "Recipe use and store issues show here as soon as there are any." }}
            testId="material-check-table"
          />
          {group ? (
            <p className="mt-2 text-[12px] text-muted-foreground tabular-nums">
              Total in {group.unit}: recipe {qty(group.recipe, group.unit)} · issued {qty(group.issued, group.unit)} ·{" "}
              {group.all_counted ? <>actual {qty(group.actual, group.unit)} · gap {signed(group.gap, group.unit)}</> : <>provisional gap {signed(group.provisional_gap, group.unit)} · {num(group.counted_items)} of {num(group.active_items)} counted</>}
            </p>
          ) : null}
          {idle.length ? (
            <div className="mt-2">
              <button type="button" onClick={() => setShowIdle((value) => !value)} aria-expanded={showIdle} className="rf-focus rounded text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
                {showIdle ? "Hide" : "Show"} {num(idle.length)} {idle.length === 1 ? "material" : "materials"} not used this month
              </button>
              {showIdle ? (
                <ul className="rf-swap mt-1.5 flex flex-wrap gap-1.5">
                  {idle.map((row) => (
                    <li key={`${row.plant_id}:${row.code}`}><Pill title={row.code}>{row.name}</Pill></li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </ReportPanel>

      <ReportGrid>
          <ReportPanel title="Where the provisional gap is" hint="kg issued less recipe use, materials not counted yet. One unit." state={state} reveal={false}>
            <BarList
              unit="kg"
              rows={gapRows.map((row) => ({
                key: `${row.plant_id}:${row.code}`,
                label: row.name,
                value: Math.abs(row.provisional_gap || 0),
                color: (row.provisional_gap || 0) > 0 ? CHART.neutral : CHART.plan,
                detail: `${(row.provisional_gap || 0) > 0 ? "more issued than the recipes use" : "recipes use more than was issued"}${row.reasons?.[0] ? ` · ${row.reasons[0].text}` : ""}`,
              }))}
              emptyText="No provisional gap: every kg material in use is counted, or nothing was used."
            />
          </ReportPanel>
          <ReportPanel title="How to read this" hint="The rules behind each status." reveal={false}>
            <ul className="space-y-1.5 text-[12.5px] leading-5 text-muted-foreground">
              <li><Pill>Count needed</Pill> the month-end actual use of this material is not counted yet; no verdict, never “Within the limit”.</li>
              <li><Pill tone="good">Within the limit</Pill> <Pill tone="alert">Over the limit</Pill> <Pill tone="warn">Under the limit</Pill> only once it is counted, against its usage limit.</li>
              <li><Pill tone="info">Counted under another code</Pill> a general recipe code (ADHESIVE, PARCHMENT) is counted on the item of that type that was issued.</li>
              {matched.length ? <li>This month: {matched.map((row) => `${row.code} → ${row.matched_to}`).join(", ")}.</li> : null}
              <li>
                Enter the count in <Link href={closeHref} className="font-semibold text-primary hover:underline">Month-end close</Link>
                {s.month_count_href ? <> (plan it in <Link href={s.month_count_href} className="font-semibold text-primary hover:underline">Stock counts</Link>)</> : null}.
              </li>
            </ul>
          </ReportPanel>
      </ReportGrid>
    </ReportPage>
  )
}

export default function MaterialCheckPage() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Owner", "Admin", "QC"]}>
      <ReportBoundary>
        <MaterialCheck />
      </ReportBoundary>
    </RoleGate>
  )
}
