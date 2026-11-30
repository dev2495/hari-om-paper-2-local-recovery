"use client"

// 30 Nov 2026 Reports R0: the living reference of the report frame, at /reports/_frame (the folder is
// %5Fframe because Next keeps "_" folders private). Owner / Admin only, not in the sidebar. Every part with
// sample data in every state (loading, Couldn't load, Not measured / Count needed, normal, compare up / down);
// switch the theme with the button to see dark. The report streams copy from here.
import { useMemo, useState } from "react"
import Link from "next/link"
import { Moon, Sun } from "lucide-react"

import {
  BarList,
  CHART,
  CountUp,
  Donut,
  DrawerFacts,
  HeadlineBand,
  KpiRow,
  KpiTile,
  MiniBar,
  MissingData,
  READY,
  Refreshing,
  ReportBarChart,
  ReportBoundary,
  ReportDrawer,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  ScopeTag,
  Segmented,
  Sparkline,
  StackedBar,
  StatBlock,
  TabStrip,
  dateShort,
  dateWords,
  days,
  exportReportExcel,
  hours,
  inr,
  inrExact,
  inrTick,
  inrWords,
  materialTypeWords,
  num,
  pct,
  priorityWords,
  qty,
  rangeWords,
  stageWords,
  statusWords,
  stockStatusWords,
  useReportPeriod,
  useReportPlant,
  type PartState,
  type ReportColumn,
} from "@/components/reports/frame"
import { RoleGate } from "@/components/workspace/role-gate"
import { setThemeChoice, useTheme } from "@/lib/theme"

// ── sample data (shaped like the server answers) ──────────────────────────────────────────────────

const LOADING: PartState = { loading: true, error: null, retry: () => undefined }
const FAILED: PartState = { loading: false, error: "The sales service took too long to answer.", retry: () => undefined }

const WEEKS = [
  { date: "2026-09-28", booked: 8_40_000, dispatched: 6_10_000 },
  { date: "2026-10-05", booked: 10_20_000, dispatched: 7_80_000 },
  { date: "2026-10-12", booked: 9_10_000, dispatched: 8_90_000 },
  { date: "2026-10-19", booked: 12_60_000, dispatched: 9_70_000 },
  { date: "2026-10-26", booked: 7_30_000, dispatched: 8_20_000 },
  { date: "2026-11-02", booked: 11_80_000, dispatched: 9_10_000 },
  { date: "2026-11-09", booked: 13_40_000, dispatched: 10_60_000 },
  { date: "2026-11-16", booked: 9_90_000, dispatched: 9_40_000 },
  { date: "2026-11-23", booked: 11_10_000, dispatched: 9_50_000 },
]

const PACKED_DAYS = Array.from({ length: 12 }, (_, index) => ({
  date: `2026-11-${String(index + 19).padStart(2, "0")}`,
  packed: [11200, 12400, 0, 9800, 12900, 13100, 11800, 12600, 0, 10900, 12300, 11400][index],
  plan: 12000,
}))

type LateRow = { id: string; order: string; customer: string; city: string; due: string; daysLate: number; stage: string; value: number; pcs: number; priority: string }

const CUSTOMERS = ["Sunrise Textiles", "Vardhman Yarns", "Arvind Spinning Mills", "Nahar Industrial", "Trident Group", "Welspun Living", "KPR Mill", "Sutlej Textiles"]
const CITIES = ["Ludhiana", "Surat", "Ahmedabad", "Coimbatore", "Bhilwara", "Panipat", "Tiruppur", "Indore"]
const STAGES = ["WINDER", "OVEN", "PROCESS", "PACKING", "DISPATCH"]
const LATE: LateRow[] = Array.from({ length: 31 }, (_, index) => ({
  id: `so-${index}`,
  order: `SO/26/11/${String(40 - index).padStart(2, "0")}`,
  customer: CUSTOMERS[index % CUSTOMERS.length],
  city: CITIES[(index * 3) % CITIES.length],
  due: `2026-11-${String(28 - (index % 26)).padStart(2, "0")}`,
  daysLate: (index * 7) % 19 + 1,
  stage: STAGES[index % STAGES.length],
  value: 48_000 + ((index * 37_919) % 6_20_000),
  pcs: 4_000 + ((index * 1_733) % 38_000),
  priority: index % 5 === 0 ? "URGENT" : index % 3 === 0 ? "HIGH" : "NORMAL",
}))

const LATE_COLUMNS: Array<ReportColumn<LateRow>> = [
  {
    key: "customer",
    header: "Customer",
    card: "title",
    sortValue: (row) => row.customer,
    cell: (row) => (
      <span>
        <span className="font-semibold">{row.customer}</span>
        <span className="block text-[11.5px] text-muted-foreground">{row.order} · {row.city}</span>
      </span>
    ),
  },
  { key: "due", header: "Due", card: "meta", sortValue: (row) => row.due, cell: (row) => dateWords(row.due) },
  {
    key: "late",
    header: "Late",
    align: "right",
    card: "value",
    sortValue: (row) => row.daysLate,
    cell: (row) => <span className={row.daysLate >= 7 ? "font-semibold text-signal-rose-ink" : "font-semibold text-signal-amber-ink"}>{days(row.daysLate, 0)}</span>,
  },
  { key: "stage", header: "Stage", card: "fact", sortValue: (row) => row.stage, cell: (row) => stageWords(row.stage) },
  { key: "pcs", header: "Pieces", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => row.pcs, cell: (row) => qty(row.pcs, "pcs") },
  { key: "value", header: "Value", align: "right", card: "fact", sortValue: (row) => row.value, cell: (row) => inr(row.value) },
  { key: "priority", header: "Priority", hideBelow: "lg", sortValue: (row) => row.priority, cell: (row) => priorityWords(row.priority) },
]

// ── the page ──────────────────────────────────────────────────────────────────────────────────────

function Section({ title, code, children }: { title: string; code: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2.5 border-t border-dashed border-border pt-4">
      <h2 className="flex flex-wrap items-baseline gap-2 text-[14px] font-semibold">
        {title}
        <code className="rounded bg-muted px-1.5 py-0.5 text-[11.5px] font-normal text-muted-foreground">{code}</code>
      </h2>
      {children}
    </section>
  )
}

function FrameReference() {
  const period = useReportPeriod()
  const plant = useReportPlant()
  const { theme } = useTheme()
  const [tab, setTab] = useState<"bar" | "list" | "ring">("bar")
  const [seg, setSeg] = useState<"all" | "late" | "risk">("all")
  const [count, setCount] = useState(3_08_400)
  const [busy, setBusy] = useState(false)
  const [drawer, setDrawer] = useState(false)
  const [excelBusy, setExcelBusy] = useState(false)
  const calculatedAt = useMemo(() => new Date().toISOString(), [])
  const info = (how: string) => ({ how, period: period.label, calculatedAt, rowsHref: "/reports/_frame", rowsLabel: "See the rows" })

  const simulateRefresh = () => {
    setBusy(true)
    window.setTimeout(() => {
      setCount((value) => (value === 3_08_400 ? 3_41_250 : 3_08_400))
      setBusy(false)
    }, 900)
  }

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Report frame sample",
        plant: plant.plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [{ name: "Late orders", rows: LATE, columns: [
          { head: "Order", width: 16, value: (row: LateRow) => row.order },
          { head: "Customer", width: 28, value: (row: LateRow) => row.customer },
          { head: "Due", width: 13, value: (row: LateRow) => dateWords(row.due) },
          { head: "Days late", width: 10, value: (row: LateRow) => row.daysLate, fmt: "0" },
          { head: "Stage", width: 12, value: (row: LateRow) => stageWords(row.stage) },
          { head: "Pieces", width: 12, value: (row: LateRow) => row.pcs, fmt: "#,##0" },
          { head: "Value ₹", width: 14, value: (row: LateRow) => row.value, fmt: "#,##0.00" },
        ] }],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const compare = { label: period.compareLabel }
  const tag = period.tag

  return (
    <ReportPage
      title="Report frame"
      purpose="Every part of the report frame with sample numbers, in every state. Copy from here; the README in components/reports/frame says how."
      breadcrumb={[{ label: "Reports", href: "/workspace/reports" }]}
      plant={plant.plantName}
      period={period}
      calculatedAt={calculatedAt}
      onRefresh={simulateRefresh}
      refreshing={busy}
      onExcel={excel}
      excelBusy={excelBusy}
      actions={
        <button
          type="button"
          onClick={() => setThemeChoice(theme === "dark" ? "light" : "dark")}
          className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11"
        >
          {theme === "dark" ? <Sun className="h-3.5 w-3.5" aria-hidden="true" /> : <Moon className="h-3.5 w-3.5" aria-hidden="true" />}
          {theme === "dark" ? "Light" : "Dark"}
        </button>
      }
      testId="report-frame-reference"
    >
      <HeadlineBand
        title={`Today, ${dateShort(period.today)}`}
        sentence={<>Packed <b>95%</b> of today&apos;s plan, 3 challans out, and 1 card is stopped at Process.</>}
        chips={[
          { label: "Packed", value: num(11_400), unit: "pcs", detail: "plan 12,000 · 95%" },
          { label: "Dispatched", value: "₹1.21", unit: "lakh", detail: "3 challans · 9,600 pcs" },
          { label: "Paper received", value: num(6_120), unit: "kg", detail: "10 reels · 5 wait for QC" },
          { label: "Stopped", value: "1", unit: "card", detail: "26/11/20 at Process", tone: "alert", href: "/reports/_frame" },
        ]}
      />

      <Refreshing busy={busy}>
        <KpiRow>
          <KpiTile
            label="Dispatched"
            scope="period"
            periodTag={tag}
            value={38_60_000}
            format="inr"
            detail={<><b>{qty(count, "pcs")}</b> · 142 challans</>}
            compare={{ ...compare, previous: 34_50_000 }}
            visual={<Sparkline values={[21.2, 24.8, 30.1, 34.5, 38.6]} color={CHART.c1} label="Dispatched ₹ by week, rising" />}
            info={info("₹ of every challan sealed in the period, at the order's rate.")}
            href="/reports/_frame"
            testId="kpi-dispatched"
          />
          <KpiTile
            label="Order book"
            scope="now"
            value={1_42_00_000}
            format="inr"
            detail={<><b>27 orders</b> · 11,36,000 pcs</>}
            note="₹16.8 lakh waits for approval"
            visual={<MiniBar parts={[{ label: "Waiting approval", value: 15, color: CHART.neutral }, { label: "Approved", value: 30, color: CHART.c2 }, { label: "In production", value: 40, color: CHART.c1 }, { label: "At the gate", value: 15, color: CHART.good }]} />}
            info={info("Open orders not yet dispatched, at their rates, as of now.")}
            onOpen={() => setDrawer(true)}
          />
          <KpiTile
            label="On time, in full"
            scope="period"
            periodTag={tag}
            value={86}
            format="percent"
            detail={<><b>43 of 50</b> closed orders · target 95%</>}
            compare={{ ...compare, previous: 90 }}
            tone="warn"
            visual={<MiniBar parts={[{ label: "On time", value: 86, color: CHART.warn }]} total={100} />}
            info={info("Closed orders dispatched in full by their due date.")}
          />
          <KpiTile
            label="Packed"
            scope="period"
            periodTag={tag}
            value={3_12_500}
            unit="pcs"
            detail={<>plan 3,40,000 · <b>92%</b></>}
            compare={{ ...compare, previous: 2_94_800 }}
            visual={<Sparkline values={[61, 72, 78, 69, 32.5]} color={CHART.c2} label="Packed pcs by week" />}
          />
          <KpiTile
            label="Late orders"
            scope="now"
            value={6}
            unit="orders"
            detail="₹4.2 lakh · oldest 18 days"
            compare={{ ...compare, previous: 9, good: "down" }}
            info={info("Open orders past their due date, as of now. Fewer is better: the arrow is green when it falls.")}
          />
          <KpiTile
            label="Stock value"
            scope="now"
            value={1_26_29_916}
            format="inr"
            detail={<>paper <b>16 days</b> of cover</>}
            note="1 item has no cost"
            noteTone="warn"
            visual={<MiniBar parts={[{ label: "Paper", value: 95, color: CHART.c1 }, { label: "Adhesive", value: 3, color: CHART.c3 }, { label: "Packaging", value: 2, color: CHART.c4 }]} />}
          />
        </KpiRow>
      </Refreshing>
      <MissingData
        notes={[
          { key: "close", text: "November not closed: actual use not entered, so material variance is not final", href: "/production/reconciliation" },
          { key: "untimed_runs", text: "91 floor runs have no start or end time, so machine use is not measured", href: "/production/job-cards" },
          { key: "no_cost", text: "1 item has no cost", href: "/inventory/rm-costing" },
          "1 open order has no rate",
          { key: "no_cost", text: "1 item has no cost (shown once)" },
        ]}
      />

      <Section title="KPI tile: the honest states" code="<KpiTile state notMeasured compare />">
        <KpiRow>
          <KpiTile label="Lead time" scope="period" periodTag={tag} value={null} state={LOADING} />
          <KpiTile label="Booked" scope="period" periodTag={tag} value={null} state={FAILED} info={info("₹ of orders booked in the period.")} />
          <KpiTile label="Machine use" scope="period" periodTag={tag} value={0} notMeasured={{ reason: "91 runs have no start or end time", fix: { href: "/production/job-cards", label: "Add run times" } }} />
          <KpiTile label="Kraft 350 use" scope="period" periodTag={tag} value={0} notMeasured={{ label: "Count needed", reason: "The November month-end count is not entered", fix: { href: "/production/reconciliation", label: "Enter the count" } }} />
          <KpiTile label="Slitting wastage" scope="period" periodTag={tag} value={null} notMeasured={{ label: "Not recorded", reason: "No slitting card was written for 70 reels" }} />
          <KpiTile label="Rejected" scope="period" periodTag={tag} value={2.4} format="percent" detail="1,284 checked" compare={{ ...compare, previous: 2.4, good: "down" }} />
        </KpiRow>
        <p className="text-[12px] text-muted-foreground">Loading · Couldn&apos;t load · Not measured · Count needed · Not recorded · compare flat. A missing figure is never a 0 or a green tick.</p>
      </Section>

      <Section title="Panels, charts and tabs" code="<ReportGrid> <ReportPanel tabs> <ReportBarChart unit>">
        <ReportGrid wide>
          <ReportPanel
            title="Orders booked and dispatched, by week"
            hint="₹ of new orders and ₹ dispatched each week. One unit on the chart: ₹."
            action={{ href: "/reports/_frame", label: "Sales" }}
          >
            <ReportBarChart
              data={WEEKS}
              x="date"
              granularity="week"
              unit="₹"
              series={[{ key: "booked", label: "Booked", color: CHART.c2 }, { key: "dispatched", label: "Dispatched", color: CHART.c1 }]}
              ariaLabel="Booked and dispatched ₹ per week, last 9 weeks"
            />
            <p className="mt-2 flex flex-wrap gap-x-4 text-[12px] text-muted-foreground">
              <span>Booked in Nov <b className="text-foreground">{inrWords(46_20_000)}</b> (58 orders)</span>
              <span>Dispatched in Nov <b className="text-foreground">{inrWords(38_60_000)}</b></span>
            </p>
          </ReportPanel>
          <ReportPanel
            title="Order book by step"
            hint="Parts of one whole: a stacked bar, not a ring."
            tabs={[{ key: "bar", label: "Steps" }, { key: "list", label: "Customers", count: 5 }, { key: "ring", label: "Ring rule" }]}
            tab={tab}
            onTabChange={setTab}
          >
            {tab === "bar" ? (
              <StackedBar
                format={(value) => inrWords(value)}
                parts={[
                  { label: "Waiting approval", value: 16_80_000, color: CHART.neutral },
                  { label: "Approved", value: 34_20_000, color: CHART.c2 },
                  { label: "In production", value: 69_40_000, color: CHART.c1 },
                  { label: "At the gate", value: 21_60_000, color: CHART.good },
                ]}
              />
            ) : tab === "list" ? (
              <BarList
                unit="₹"
                rows={CUSTOMERS.slice(0, 5).map((name, index) => ({ key: name, label: name, value: [9_40_000, 7_10_000, 6_60_000, 4_20_000, 2_90_000][index], detail: index === 1 ? "3 late now" : `on time ${[96, 81, 92, 100, 88][index]}%` }))}
                onRowClick={() => setDrawer(true)}
              />
            ) : (
              <div className="grid gap-4 sm:grid-cols-2">
                <Donut centerLabel="Inspections" format={(value) => num(value)} stacked size={130} slices={[{ label: "Passed", value: 1_186, color: CHART.good }, { label: "Failed", value: 98, color: CHART.bad }]} />
                <Donut centerLabel="Challans" format={(value) => `${num(value)} challans`} slices={[{ label: "Sealed", value: 142, color: CHART.c1 }, { label: "Open", value: 0, color: CHART.c6 }]} />
              </div>
            )}
          </ReportPanel>
        </ReportGrid>
        <ReportGrid cols={3}>
          <ReportPanel title="Packed per day" hint="pcs, with the plan line (12,000 a day).">
            <ReportBarChart data={PACKED_DAYS} x="date" granularity="day" unit="pcs" height={200} series={[{ key: "packed", label: "Packed", color: CHART.c1 }]} target={{ value: 12000, label: "Plan" }} ariaLabel="Packed pieces per day against a plan of 12,000" />
          </ReportPanel>
          <ReportPanel title="Panel loading" hint="The frame stays; the shimmer has the chart's height." state={LOADING} skeletonHeight={200}>
            <span />
          </ReportPanel>
          <ReportPanel title="Panel failed" hint="The reason and a Retry, never an empty chart." state={FAILED}>
            <span />
          </ReportPanel>
        </ReportGrid>
        <ReportGrid cols={3}>
          <ReportPanel title="Nothing this period" hint="Empty is said, with what to do.">
            <ReportBarChart data={[]} x="date" unit="kg" series={[{ key: "kg", label: "kg" }]} height={160} emptyText="No paper received in this period." ariaLabel="Paper received per day" />
          </ReportPanel>
          <ReportPanel title="A stat instead of a 1-point chart" hint="Sparkline needs 2 points; a 1-slice ring becomes a stat.">
            <div className="flex items-end gap-6">
              <StatBlock value={pct(92.4)} label="QC pass rate" detail="1,284 checks · 98 failed" />
              <div className="w-32"><Sparkline values={[4]} label="one point" /><span className="text-[11.5px] text-muted-foreground">(1 point: no line)</span></div>
            </div>
          </ReportPanel>
          <ReportPanel title="Motion" hint="Count-up from the old value; Refresh dims and cross-fades.">
            <p className="text-[28px] font-bold"><CountUp value={count} format={(value) => num(value)} /> <small className="text-[13px] text-muted-foreground">pcs</small></p>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" onClick={() => setCount((value) => (value === 3_08_400 ? 3_41_250 : 3_08_400))} className="erp-btn-secondary min-h-9 rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Change the value</button>
              <button type="button" onClick={simulateRefresh} className="erp-btn-secondary min-h-9 rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">{busy ? "Loading…" : "Simulate a period switch"}</button>
            </div>
          </ReportPanel>
        </ReportGrid>
      </Section>

      <Section title="Table with drawer" code="<ReportTable columns rows drawer rowTone>">
        <ReportPanel title="Late orders" hint="Oldest first. Sort by any header; tap a row for the order. 25 at a time." action={{ href: "/reports/_frame", label: "All orders" }}>
          <ReportTable
            caption="Late orders, most days late first"
            columns={LATE_COLUMNS}
            rows={LATE}
            rowKey={(row) => row.id}
            initialSort={{ key: "late", dir: "desc" }}
            rowTone={(row) => (row.daysLate >= 14 ? "alert" : row.daysLate >= 7 ? "warn" : null)}
            maxHeight={520}
            drawer={{
              title: (row) => row.customer,
              subtitle: (row) => `${row.order} · due ${dateWords(row.due)}`,
              body: (row) => (
                <div className="space-y-4">
                  <DrawerFacts
                    items={[
                      { label: "Days late", value: days(row.daysLate, 0) },
                      { label: "At stage", value: stageWords(row.stage) },
                      { label: "Pieces", value: qty(row.pcs, "pcs") },
                      { label: "Value", value: <span title={inrExact(row.value)}>{inr(row.value)}</span> },
                      { label: "Priority", value: priorityWords(row.priority) },
                    ]}
                  />
                  <ReportBarChart data={PACKED_DAYS.slice(0, 7)} x="date" granularity="day" unit="pcs" height={150} series={[{ key: "packed", label: "Packed" }]} ariaLabel="Packed per day for this order" />
                </div>
              ),
              footer: () => <Link href="/sales-orders" className="erp-btn-primary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] font-semibold">Open the order ›</Link>,
            }}
          />
        </ReportPanel>
        <ReportGrid>
          <ReportPanel title="Table loading">
            <ReportTable caption="Loading" columns={LATE_COLUMNS} rows={[]} rowKey={(row) => row.id} state={LOADING} />
          </ReportPanel>
          <ReportPanel title="Table empty">
            <ReportTable caption="Empty" columns={LATE_COLUMNS} rows={[]} rowKey={(row) => row.id} state={READY} empty={{ title: "No late orders.", hint: "Every open order is within its due date.", action: { href: "/sales-orders", label: "Open orders" } }} />
          </ReportPanel>
        </ReportGrid>
      </Section>

      <Section title="Tags, segments, tabs" code="<ScopeTag> <Segmented> <TabStrip>">
        <div className="flex flex-wrap items-center gap-3">
          <ScopeTag scope="period" label={tag} />
          <ScopeTag scope="now" />
          <Segmented ariaLabel="Customers" value={seg} onChange={setSeg} options={[{ key: "all", label: "All", count: 48 }, { key: "late", label: "Late now", count: 3 }, { key: "risk", label: "At risk", count: 2 }]} />
        </div>
        <TabStrip ariaLabel="Production" value={tab} onChange={setTab} tabs={[{ key: "bar", label: "Output" }, { key: "list", label: "Machines", count: 14 }, { key: "ring", label: "Operators" }]} />
      </Section>

      <Section title="Words for numbers, money, dates and codes" code="format.ts">
        <div className="erp-panel overflow-x-auto rounded-xl p-3">
          <table className="w-full text-[12.5px]">
            <tbody className="divide-y divide-border">
              {[
                ["inrWords(1_26_29_915.75)", inrWords(1_26_29_915.75)],
                ["inrWords(38_60_000)", inrWords(38_60_000)],
                ["inr(1_26_29_915.75) / inrExact", `${inr(1_26_29_915.75)} / ${inrExact(1_26_29_915.75)}`],
                ["inrTick(3_80_000) / inrTick(1_20_00_000)", `${inrTick(3_80_000)} / ${inrTick(1_20_00_000)}`],
                ["qty(134400, \"pcs\") / qty(42690, \"kg\")", `${qty(134400, "pcs")} / ${qty(42690, "kg")}`],
                ["pct(92.44) / pct(null)", `${pct(92.44)} / ${pct(null)}`],
                ["days(2.44) / hours(3.33)", `${days(2.44)} / ${hours(3.33)}`],
                ["dateWords / rangeWords", `${dateWords("2026-11-30")} / ${rangeWords("2026-11-01", "2026-11-30")} / ${rangeWords("2026-10-28", "2026-11-03")}`],
                ["stageWords(\"WINDER\") / statusWords(\"SHORT_CLOSED\")", `${stageWords("WINDER")} / ${statusWords("SHORT_CLOSED")}`],
                ["materialTypeWords(\"RAW_PAPER\") / stockStatusWords(\"UNRESTRICTED\")", `${materialTypeWords("RAW_PAPER")} / ${stockStatusWords("UNRESTRICTED")}`],
                ["useReportPeriod()", `${period.presetLabel}: ${period.label}; compared with ${period.compareRangeLabel} ("vs ${period.compareLabel}"); tag ${period.tag}; ${period.granularity} bars`],
              ].map(([code, words]) => (
                <tr key={code}>
                  <td className="py-1.5 pr-3 font-mono text-[11.5px] text-muted-foreground">{code}</td>
                  <td className="py-1.5 font-semibold tabular-nums">{words}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      <ReportDrawer open={drawer} onClose={() => setDrawer(false)} title="Order book" subtitle={`As it stands at ${new Date(calculatedAt).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" })}`}>
        <DrawerFacts items={[{ label: "Open orders", value: "27" }, { label: "Pieces", value: qty(11_36_000, "pcs") }, { label: "Value", value: inrWords(1_42_00_000) }, { label: "Waiting approval", value: inrWords(16_80_000) }]} />
      </ReportDrawer>
    </ReportPage>
  )
}

export default function ReportFrameReferencePage() {
  return (
    <RoleGate allow={["Owner", "Admin"]}>
      <ReportBoundary>
        <FrameReference />
      </ReportBoundary>
    </RoleGate>
  )
}
