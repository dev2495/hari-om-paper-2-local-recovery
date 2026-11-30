"use client"

import { CalendarClock, ClipboardList, PackageCheck, TrendingUp } from "lucide-react"
import { Bar, BarChart, CartesianGrid, Line, XAxis, YAxis } from "recharts"

import { AnalyticsFilters } from "@/components/erp/analytics-filters"
import { ChartBox, ChartEmptyState, ChartPanel, ChartTooltip } from "@/components/erp/charts"
import { DataGrid } from "@/components/erp/data-grid"
import { ExecutiveHero, ExportActions, MetricCard, MetricRail, Panel, StatusBadge } from "@/components/erp/shell"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import { LeadTimeAnatomy } from "@/components/reports/primitives"
import { useAnalyticsContext } from "@/components/providers/analytics-provider"
import { useSyncAnalyticsRange } from "@/hooks/use-analytics-range"
import { useLeadtimeAnatomy, useSalesReport } from "@/hooks/use-analytics"
import { ERP_CHART_THEME, MODULE_APPEARANCES } from "@/lib/erp-appearance"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"
import { downloadCsv } from "@/lib/reporting"

const FLOW_STAGE = /order → released|released → last dispatch/i
const stageLabel = (label: unknown) => String(label || "Stage").replace(/^\d+\.\s*/, "")
const num = (value: unknown, digits = 0) => (isNum(value) ? value.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits }) : "—")
const dayWords = (value: unknown) => {
  const day = new Date(`${String(value || "").slice(0, 10)}T00:00:00+05:30`)
  return Number.isNaN(day.getTime()) ? "—" : day.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
}

function hasSeries(rows: any[]) {
  return rows.some((row) => ["orders_created", "orders_closed", "dispatch_qty"].some((key) => Number(row?.[key] || 0) > 0))
}

export default function SalesAnalyticsPage() {
  const { startDate, endDate, plantScope, granularity } = useAnalyticsContext()
  const plant = plantScope === "ALL" ? undefined : plantScope || undefined
  // 30 Nov Stream E: the real sales report; OTIF, closed orders, lead time and dispatch qty follow the chosen period.
  const query = useSalesReport({ startDate, endDate, plant, granularity })
  const leadQuery = useLeadtimeAnatomy({ startDate, endDate, plant })
  const data: any = query.data
  useSyncAnalyticsRange(data?.available_range)

  const meta = data?.meta
  const summary: any = data?.summary || {}
  const series = Array.isArray(data?.series) ? data.series.map((row: any) => ({ ...row, label: dayWords(row.bucket).replace(/ \d{4}$/, "") })) : []
  const delayedRows = Array.isArray(data?.delayed_rows) ? data.delayed_rows : []
  const plantNames = new Map<string, string>((Array.isArray(meta?.plants) ? meta.plants : []).map((row: any) => [String(row.plant_id), String(row.plant_name || row.plant_id)]))
  const requestError = query.isError ? partErrorReason(query.error) : null
  const partError = (key: string) => requestError || kpiError(meta, key)
  const retry = () => void query.refetch()
  const loading = query.isLoading
  const otifMeasured = Number(summary.otif_measured || 0)
  const otifShown = isNum(summary.otif_percent) && otifMeasured > 0
  const lead: any = leadQuery.data || {}
  const leadError = leadQuery.isError ? partErrorReason(leadQuery.error) : kpiError(lead.meta, "orders") || kpiError(lead.meta, "stages")
  const leadStages: any[] = Array.isArray(lead.stages) ? lead.stages : []
  const flowStages = leadStages.filter((s) => FLOW_STAGE.test(String(s.label || ""))).map((s) => ({ label: stageLabel(s.label), days: Number(s.days || 0) }))
  const floorStages = leadStages.filter((s) => !FLOW_STAGE.test(String(s.label || "")))

  const snapshot = (label: string, value: string, text: string, key: string) => (
    <div className="rounded-[1.2rem] border border-border bg-muted p-4">
      <p className="text-[12px] text-muted-foreground">{label}</p>
      {partError(key) ? <div className="mt-2"><PartError reason={partError(key) || undefined} onRetry={retry} /></div> : <p className="mt-2 text-3xl font-semibold text-foreground">{loading ? "Loading…" : value}</p>}
      <p className="mt-2 text-sm text-muted-foreground">{text}</p>
    </div>
  )

  return (
    <div className="space-y-6">
      <ExecutiveHero
        appearance={MODULE_APPEARANCES.analytics}
        badge="Sales and OTIF"
        testId="analytics-sales-hero"
        title="Sales release discipline, OTIF, lead time, and delayed-order pressure"
        description="This surface follows the full commercial path from order creation to dispatch close, using the same timeline truth that feeds production and dispatch."
        aside={
          <div className="space-y-3">
            <div className="rounded-[1.15rem] border border-border/10 bg-card/10 p-4">
              <p className="text-[12px] text-muted-foreground">Release to last dispatch</p>
              <p className="mt-2 text-3xl font-semibold">{loading ? "Loading…" : partError("release_to_dispatch_days") ? "Couldn't load" : isNum(summary.release_to_dispatch_days) ? `${num(summary.release_to_dispatch_days, 1)} days` : "No closures"}</p>
            </div>
            {isNum(summary.delayed_orders) ? <StatusBadge value={summary.delayed_orders > 0 ? "BLOCKED" : "ACTIVE"} label={`${num(summary.delayed_orders)} delayed orders`} /> : null}
          </div>
        }
      />

      <AnalyticsFilters />

      <MetricRail>
        <MetricCard label="Backlog orders" value={num(summary.backlog_orders)} detail="Released or part dispatched, not closed" icon={ClipboardList} tone="amber" info={kpiInfo("backlog_orders", meta)} error={partError("backlog_orders")} loading={loading} onRetry={retry} />
        <MetricCard label="Closed orders" value={num(summary.closed_orders)} detail="Last dispatch in the period" icon={PackageCheck} tone="emerald" info={kpiInfo("closed_orders", meta)} error={partError("closed_orders")} loading={loading} onRetry={retry} />
        <MetricCard label="OTIF" value={otifShown ? `${num(summary.otif_percent, 1)}%` : "No closures"} detail={`${num(otifMeasured)} closed orders with a due date`} icon={TrendingUp} tone="cyan" info={kpiInfo("otif_percent", meta)} error={partError("otif_percent")} loading={loading} onRetry={retry} />
        <MetricCard label="Delayed orders" value={num(summary.delayed_orders)} detail="Still open beyond the due date" icon={CalendarClock} tone="rose" info={kpiInfo("delayed_orders", meta)} error={partError("delayed_orders")} loading={loading} onRetry={retry} />
      </MetricRail>
      <DataLine notes={dataNotes(meta)} className="-mt-3" />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]">
        <ChartPanel title="Order Lifecycle Velocity" subtitle="Orders created and closed (bars) and pieces dispatched (line) by period.">
          {loading ? (
            <p className="py-16 text-center text-[13px] text-muted-foreground" role="status">Loading…</p>
          ) : partError("series") ? (
            <div className="py-12"><PartError reason={partError("series") || undefined} onRetry={retry} /></div>
          ) : hasSeries(series) ? (
            <ChartBox height={340}>
              <BarChart data={series}>
                <CartesianGrid stroke={ERP_CHART_THEME.grid} vertical={false} />
                <XAxis dataKey="label" stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} />
                <YAxis yAxisId="left" stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} />
                <YAxis yAxisId="right" orientation="right" stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} />
                <ChartTooltip />
                <Bar yAxisId="left" dataKey="orders_created" fill={ERP_CHART_THEME.palette[0]} radius={[6, 6, 0, 0]} name="Created" />
                <Bar yAxisId="left" dataKey="orders_closed" fill={ERP_CHART_THEME.palette[2]} radius={[6, 6, 0, 0]} name="Closed" />
                <Line yAxisId="right" type="monotone" dataKey="dispatch_qty" stroke={ERP_CHART_THEME.palette[4]} strokeWidth={2.5} dot={false} name="Dispatched pcs" />
              </BarChart>
            </ChartBox>
          ) : (
            <ChartEmptyState label="No sales lifecycle activity is available in the selected window." />
          )}
        </ChartPanel>

        <Panel title="Commercial Snapshot" subtitle="Order health for the selected period and plant.">
          <div className="space-y-3">
            {snapshot("OTIF", otifShown ? `${num(summary.otif_percent, 1)}%` : "No closures", "Closed orders that went on time and in full, out of those with a due date.", "otif_percent")}
            {snapshot("Order to last dispatch", isNum(summary.order_to_dispatch_days) ? `${num(summary.order_to_dispatch_days, 1)} days` : "No closures", "Average days from the order date to its last dispatch, for orders closed in the period.", "order_to_dispatch_days")}
            {snapshot("Release backlog", num(summary.backlog_orders), "Orders released or part released into production and not yet fully dispatched.", "backlog_orders")}
          </div>
        </Panel>
      </div>

      <Panel title="Lead time by stage" subtitle={isNum(lead.samples) ? `Average days on the ${num(lead.samples)} orders closed in the period.` : "Average days on the orders closed in the period."}>
        {leadQuery.isLoading ? (
          <p className="py-6 text-center text-[13px] text-muted-foreground" role="status">Loading…</p>
        ) : leadError ? (
          <PartError reason={leadError} onRetry={() => void leadQuery.refetch()} />
        ) : leadStages.length ? (
          <>
            {flowStages.length ? <LeadTimeAnatomy stages={flowStages} /> : null}
            {floorStages.length ? (
              <div className="mt-3">
                <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Inside production (days a card spends at each stage)</p>
                <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] text-muted-foreground md:grid-cols-3">
                  {floorStages.map((s: any) => (
                    <li key={s.label} className="flex justify-between gap-2">
                      <span>{stageLabel(s.label)} <span className="text-[11px]">({num(Number(s.samples || 0))} cards)</span></span>
                      <span className="font-semibold text-foreground">{num(Number(s.days || 0), 1)} d</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </>
        ) : (
          <p className="py-6 text-center text-[13px] text-muted-foreground">Not enough closed orders for a lead-time breakdown yet.</p>
        )}
      </Panel>

      <Panel
        title="Delayed Orders"
        subtitle="Open orders already beyond due date and still waiting on production or dispatch completion."
        actions={<ExportActions onExportCsv={() => downloadCsv("sales-delayed-orders.csv", delayedRows)} />}
      >
        {loading ? (
          <p className="py-6 text-center text-[13px] text-muted-foreground" role="status">Loading…</p>
        ) : partError("delayed_orders") ? (
          <PartError reason={partError("delayed_orders") || undefined} onRetry={retry} />
        ) : (
          <DataGrid
            rows={delayedRows}
            emptyLabel="No delayed sales orders were found for the current filter set."
            rowKey={(row: any) => row.order_id}
            columns={[
              {
                key: "order_no",
                label: "Order",
                render: (row: any) => (
                  <div>
                    <p className="font-semibold text-foreground">{row.order_no || "Order"}</p>
                    <p className="text-xs text-muted-foreground">{row.customer_name || "-"}</p>
                  </div>
                ),
              },
              { key: "due_date", label: "Due Date", render: (row: any) => dayWords(row.due_date) },
              { key: "days_late", label: "Days late", align: "right", render: (row: any) => num(row.days_late) },
              { key: "plant_id", label: "Plant", render: (row: any) => plantNames.get(String(row.plant_id)) || "—" },
              { key: "status", label: "Status", render: (row: any) => <StatusBadge value={row.status} /> },
            ]}
          />
        )}
      </Panel>
    </div>
  )
}
