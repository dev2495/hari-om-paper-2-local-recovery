# The report frame (30 Nov 2026, reports redo R0)

Every report page is built from these parts so they all look and behave the same (the Stock overview look).
Import everything from `@/components/reports/frame`. See every part in every state at **/reports/_frame**
(Owner / Admin; the route folder is `app/(dashboard)/reports/%5Fframe` because Next keeps `_` folders private).
Spec: `Hari-Om-ERP-plan-reports-redo-30-Nov-2026.html` §3; samples beside it.

## A page in 40 lines

```tsx
"use client"
import { useSalesReport } from "@/hooks/use-analytics"
import {
  KpiRow, KpiTile, MissingData, ReportBarChart, ReportBoundary, ReportGrid, ReportPage, ReportPanel, ReportTable,
  CHART, Refreshing, partState, useReportPeriod, useReportPlant, qty, inr, dateWords,
} from "@/components/reports/frame"

function Sales() {
  const period = useReportPeriod()                       // ?period=&from=&to= ; This month by default
  const { plantName } = useReportPlant()
  const q = useSalesReport({ startDate: period.from, endDate: period.to, granularity: period.granularity })
  const s = q.data?.summary, before = q.data?.compare?.summary, meta = q.data?.meta
  const vs = { label: period.compareLabel }               // "Oct", "yesterday", "1–15 Oct"
  return (
    <ReportPage title="Sales" purpose="What we booked, what we sent, and what is late." plant={plantName}
      period={period} calculatedAt={meta?.calculated_at} onRefresh={() => q.refetch()} refreshing={q.isFetching}>
      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={6}>
          <KpiTile label="Dispatched" scope="period" periodTag={period.tag} format="inr" value={s?.dispatch_value}
            detail={<><b>{qty(s?.dispatch_qty, "pcs")}</b></>} compare={{ ...vs, previous: before?.dispatch_value }}
            state={partState(q, "dispatch_qty")} href="/logistics/dispatch" />
          <KpiTile label="On time" scope="period" periodTag={period.tag} format="percent" value={s?.otif_percent}
            compare={{ ...vs, previous: before?.otif_percent }} state={partState(q, "otif_percent")}
            notMeasured={s?.otif_measured === 0 ? { reason: "No order closed in this period" } : null} />
          <KpiTile label="Order book" scope="now" format="inr" value={s?.open_value} state={partState(q, "open_value")} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={meta?.data_notes || []} />
      <ReportGrid wide>
        <ReportPanel title="Dispatched by week" hint="₹ each week." state={partState(q, "series")} action={{ href: "/reports/dispatch", label: "Dispatch" }}>
          <ReportBarChart data={q.data?.series || []} x="date" granularity={period.granularity} unit="₹"
            series={[{ key: "dispatch_value", label: "Dispatched", color: CHART.c1 }]} ariaLabel={`Dispatched ₹ per ${period.granularity}, ${period.label}`} />
        </ReportPanel>
        <ReportPanel title="Late orders" hint="Oldest first. Tap a row for the order.">
          <ReportTable caption="Late orders" rows={q.data?.delayed_rows || []} rowKey={(r: any) => r.id} state={partState(q)}
            columns={[{ key: "c", header: "Customer", card: "title", cell: (r: any) => r.customer_name, sortValue: (r: any) => r.customer_name },
                      { key: "d", header: "Due", card: "meta", cell: (r: any) => dateWords(r.due_date), sortValue: (r: any) => r.due_date }]}
            rowHref={(r: any) => `/sales-orders/${r.id}`} />
        </ReportPanel>
      </ReportGrid>
    </ReportPage>
  )
}
export default function SalesPage() { return <ReportBoundary><Sales /></ReportBoundary> }
```

`ReportBoundary` is required: `useReportPeriod` reads the address and Next needs a Suspense boundary for that
(a page without it breaks `next build`). Keep the RoleGate the page already has outside it.

## Period and compare

- `useReportPeriod({ defaultPreset? })` → `{ preset, from, to, label ("1–30 Nov 2026"), tag ("Nov"), compareFrom,
  compareTo, compareLabel ("Oct"), compareRangeLabel, granularity (day ≤ 14 d, week ≤ 92 d, month), params
  ({start_date, end_date, granularity}), today, setPeriod(preset, range?) }`. Presets: `today`, `7d`, `30d`,
  `this-month` (default), `last-month`, `quarter`, `custom`; `3-months` for Customer 360
  (`useReportPeriod({ defaultPreset: "3-months" })` and `periodPresets={[..., "3-months"]}` on ReportPage).
  Other query parameters (tab, customer) are kept when the period changes. `periodQuery(period)` gives
  `period=…` for links to another report (always explicit, the next page may have another default).
- The server answers every period report with `compare` (default `compare=previous`; `compare=none` skips it):
  `{ mode, period: {start_date, end_date}, ok, error, summary: {key: value before}, change: {key: {previous,
  current, delta, delta_percent, kind: "points"|"relative"}}, now_keys: [...] }`. The owner pack also has
  `compare.headline`-style keys at `compare.summary` plus `compare.sections.{production,sales,quality,dispatch,variance}`
  and `pack.<section>.compare`; plant-compare has `compare.rows[plant_id]`; stock health and exceptions say
  `period: null` with every key in `now_keys`. Only period figures are compared; never pass a "Now" figure a
  compare. The period before = same length: a whole month → the whole month before; a period from the 1st →
  the same days that many months before; anything else → the same number of days just before
  (`previousPeriod()` here = `previous_period()` in `analytics-service/src/report_builder.py`).
- `KpiTile compare={{ label, previous, kind?, good? }}`: percent tiles default to points ("▼ 4 points vs Oct");
  `good: "down"` for late, rejects, lead time, wastage (green when it falls); `good: "none"` keeps it grey.
  No previous (null) → no line; previous 0 → no % line (a % of nothing means nothing).

## Honest states (never a false 0)

- `partState(query, key?)` → `{loading, error, retry}`: loading until data, "Couldn't load · Retry" with the
  server's reason when the request failed or when `meta.parts[key].ok === false` (only the tiles reading
  that part fail). Pass it as `state` to `KpiTile`, `ReportPanel`, `ReportTable`, `HeadlineBand`.
- Not measured: `notMeasured={{ label?: "Count needed" | "Not recorded" | …, reason, fix?: {href, label} }}` on
  KpiTile, or `<NotMeasured>` anywhere. Use it when the server sends `null` for "no data" (machine use with
  untimed runs, a month with no count, slitting with no card) — not `value={0}`.
- `<MissingData notes={meta.data_notes}>`: one amber line under the KPIs, items link to the fix, duplicates
  (same key or text) shown once; renders nothing when nothing is missing.
- Empty: `ReportTable empty={{title, hint, action}}`, `ReportBarChart emptyText`, `<EmptyState>`.

## Parts (API)

| Part | Props (main) |
|---|---|
| `ReportPage` | `title, purpose, breadcrumb?: Crumb[], plant?, period?, periodPresets?, calculatedAt?, onRefresh?, refreshing?, onExcel?, excelBusy?, onPrint? (null hides), actions?, hasNowFigures?, compare? (false: no "compared with …" on a page with no compare), testId?` |
| `ReportBoundary` | Suspense wrapper with the page skeleton |
| `useReportPlant()` | `{ plantId, plantName, allPlants, plantNameOf(id) }` |
| `PeriodPicker` | `period, presets?` (ReportPage renders it) |
| `ScopeTag` | `scope: "now" \| "period", label?` |
| `KpiTile` | `label, scope?, periodTag?, value, format?: "inr"\|"percent"\|"number", unit?, digits?, detail?, compare?, note?, noteTone?, visual?, info?: KpiInfoSpec, href? \| onOpen?, state?, notMeasured?, tone?: "warn"\|"alert", testId?` |
| `KpiRow` | `cols?: 3\|4\|5\|6` (2 across on a phone, 3 on a laptop, all from 1536 px) |
| `CompareLine` | `current, compare, format?, unit?` |
| `HeadlineBand` | `title, sentence?, chips: {label, value, unit?, detail?, tone?, href?}[], state?` |
| `MissingData` | `notes: (DataNote \| {key?, text, href?} \| string \| null)[]` |
| `ReportPanel` | `title, hint?, action?: {href,label}\|{onClick,label}, extra?, tabs?, tab?, onTabChange?, state?, skeletonHeight?, id?, reveal?` |
| `ReportGrid` | `cols?: 1\|2\|3, wide?` (first column 1.6×) — children rise 40 ms apart |
| `ReportTable<T>` | `columns: ReportColumn<T>[], rows, rowKey, caption, pageSize? (25), initialSort?, onRowClick? \| rowHref? \| drawer?: {title, subtitle?, body, footer?}, rowTone?, state?, empty?, maxHeight?` |
| `ReportColumn<T>` | `key, header, cell, sortValue?, align?, hideBelow?: "md"\|"lg"\|"xl", card?: "title"\|"meta"\|"value"\|"fact", width?` |
| `ReportDrawer` | `open, onClose, title, subtitle?, footer?, width?` ; `DrawerFacts items={[{label, value}]}` |
| `Segmented` / `TabStrip` | `options\|tabs: {key, label, count?, title?, disabled?}[], value, onChange, ariaLabel` |
| `ReportBarChart` | `data, x, series: {key,label,color?,stack?}[], unit: "₹"\|"%"\|"pcs"\|"kg"\|…, granularity?, xFormat?, target?: {value,label}, line?: {key,label,color?,dashed?} (same unit), height?, emptyText?, ariaLabel` |
| `Sparkline` | `values, color?, height?, area?, label` — < 2 numbers renders nothing |
| `MiniBar` / `StackedBar` | `parts: {label, value, color}[], total?, format?` — StackedBar for 2–5 parts of a whole |
| `BarList` | `rows: {key, label, value, detail?, color?}[], unit, onRowClick?` |
| `Donut` | as erp `Donut`; < 2 non-zero slices → `StatBlock` |
| `exportReportExcel` | `{report, plant, from, to, periodLabel, sheets: [{name, columns: {head, width?, value, fmt?}[], rows}]}` |
| Palette | `CHART.c1…c8, good, bad, warn, neutral, plan`, `SERIES`, `STAGE_COLORS` |
| Format | `inrShort/inrWords` (tiles), `inr/inrExact` (tables, ⓘ), `inrTick`, `num`, `qty(v, unit)`, `pct`, `share`, `days`, `hours`, `dateWords`, `dateShort`, `monthWords`, `rangeWords`, `timeIst`, `whenIst`, `todayIst`, `stageWords`, `statusWords`, `priorityWords`, `materialTypeWords`, `stockStatusWords`, `typeWords`, `words(code, map)`, `compareWords` |

Hooks: `hooks/use-analytics.ts` report hooks take `compare?: "previous" | "none"` and keep the previous data on
a period/plant switch (`placeholderData: keepPreviousData`). New hooks go in `hooks/use-report-<area>.ts`; give
them `placeholderData: keepPreviousData` too and wrap the tiles in `<Refreshing busy={q.isPlaceholderData}>`.

## Rules

- One unit per chart; bamboos, pcs, kg and ₹ never share an axis or a total. Stages get small charts side by side.
- ₹ in lakh / crore on tiles and charts, exact rupees in tables and Excel; never "K". en-IN numbers with units.
- Names, never codes (`stageWords`, `statusWords`…); dates like 30 Nov 2026.
- Every figure is marked `Now` or the period (`scope`).
- Rows that need action first; 25 at a time; a tap opens the record or the drawer.
- Phone: 2 tiles across, panels one under the other, tables become cards (mark `card` on columns), 44 px targets.
- Print: `ReportPage` prints plant, period and time on top; buttons and the drawer hide (`rf-print-hide`);
  panels and tiles do not split across A4 pages. Add `rf-print-hide` to anything else that should not print.

## Motion: do and don't

Do: use `KpiRow` / `ReportGrid` / `ReportPanel` (they already fade and rise, 40 ms apart), `KpiTile` (counts up
from the previous value), recharts through `ReportBarChart` (draws in; `useChartMotion()` for your own recharts),
`Refreshing` around figures that change with the period, `ReportDrawer` (slides from the right / bottom),
`Segmented` / `TabStrip` (sliding indicator), `rf-lift` on any clickable card, `rf-row` on clickable rows,
`Skeleton` / `PanelSkeleton` sized like the content.

Don't: nest your own entrance animations inside a `Stagger` (a `Reveal` inside one stays still on purpose), loop
anything except the loading shimmer, animate layout (width/height) of the page, or add a motion package. Everything
is instant under `prefers-reduced-motion` and still in print (frame.css).
