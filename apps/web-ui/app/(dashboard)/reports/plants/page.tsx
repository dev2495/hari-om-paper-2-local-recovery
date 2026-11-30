"use client"

import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts"

import { AnalyticsFilters } from "@/components/erp/analytics-filters"
import { ChartBox, ChartEmptyState, ChartPanel, ChartTooltip } from "@/components/erp/charts"
import { DataGrid } from "@/components/erp/data-grid"
import { PageHeader } from "@/components/workspace/page-header"
import { LoadingState, ErrorState } from "@/components/workspace/query-state"
import { StatusBadge } from "@/components/erp/shell"
import { DataLine, KpiInfo, PartError, partErrorReason } from "@/components/reports/kpi-info"
import { useAnalyticsContext } from "@/components/providers/analytics-provider"
import { useSyncAnalyticsRange } from "@/hooks/use-analytics-range"
import { usePlantCompareReport } from "@/hooks/use-analytics"
import { ERP_CHART_THEME, MODULE_APPEARANCES } from "@/lib/erp-appearance"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"

// 30 Nov Stream E: the plant-compare report, one row per plant. A null is that plant's failed part: "Couldn't load", never 0.
const failed = <span className="text-[12px] font-medium text-signal-rose-ink">Couldn&apos;t load</span>
const count = (value: unknown) => (isNum(value) ? value.toLocaleString("en-IN") : failed)
const kg = (value: unknown) => (isNum(value) ? `${value.toLocaleString("en-IN", { maximumFractionDigits: 2 })} kg` : failed)
const rupees = (value: unknown) => (isNum(value) ? `₹${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : failed)
const compactRupees = (value: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", notation: "compact", maximumFractionDigits: 1 }).format(value)
const PART_LABELS: Record<string, string> = { job_cards: "Job cards", inventory_value: "Stock", ready_job_count: "Dispatch register", delayed_orders: "Sales orders" }

export default function PlantsReportsPage() {
  const { startDate, endDate, plantScope, granularity } = useAnalyticsContext()
  const plant = plantScope === "ALL" ? undefined : plantScope || undefined
  const { data, isLoading, isError, error, refetch } = usePlantCompareReport({ startDate, endDate, plant, granularity })
  useSyncAnalyticsRange((data as any)?.available_range)

  const meta = (data as any)?.meta
  const rows: any[] = Array.isArray((data as any)?.rows) ? (data as any).rows : []
  const valueRows = rows.filter((row) => isNum(row.inventory_value))
  const delayedRows = rows.filter((row) => isNum(row.delayed_orders))
  const partFailures = Object.keys(PART_LABELS).map((key) => [key, kpiError(meta, key)] as const).filter(([, reason]) => reason)

  return (
    <div className="space-y-6">
      <PageHeader
        variant="hero"
        appearance={MODULE_APPEARANCES.analytics}
        badge="Plant Compare"
        testId="analytics-plants-hero"
        title="Cross-plant comparison for stock value, delayed demand, and blocked stock"
        description="Owner and admin users can use this page to compare plants without losing transactional isolation on the operational screens."
        aside={<StatusBadge value="ACTIVE" label={`${rows.length} plants visible`} />}
      />

      <AnalyticsFilters />

      {isLoading ? <LoadingState label="Loading plant comparison…" /> : null}
      {isError ? (
        <ErrorState
          message={`Plant comparison could not be loaded: ${partErrorReason(error)} Values must not be read as zero.`}
          onRetry={() => {
            void refetch()
          }}
        />
      ) : null}
      {partFailures.length ? (
        <div className="space-y-1 rounded-xl border border-signal-rose-line bg-signal-rose-soft/40 px-4 py-3">
          {partFailures.map(([key, reason]) => (
            <PartError key={key} compact reason={`${PART_LABELS[key]}: ${reason}`} onRetry={() => void refetch()} />
          ))}
        </div>
      ) : null}
      <DataLine notes={dataNotes(meta)} />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <ChartPanel title="Stock value by plant" subtitle="Stock at its rate, in ₹ only. Items with no cost are left out and named above.">
          {valueRows.length > 0 ? (
            <ChartBox height={320}>
              <BarChart data={valueRows}>
                <CartesianGrid stroke={ERP_CHART_THEME.grid} vertical={false} />
                <XAxis dataKey="plant_name" stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} />
                <YAxis stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} tickFormatter={(value) => compactRupees(Number(value))} width={64} />
                <ChartTooltip />
                <Bar dataKey="inventory_value" fill={ERP_CHART_THEME.palette[0]} radius={[6, 6, 0, 0]} name="Stock value (₹)" />
              </BarChart>
            </ChartBox>
          ) : (
            <ChartEmptyState label={isLoading ? "Loading…" : rows.length ? "Stock value could not be loaded for these plants." : "No plant comparison rows are available yet."} />
          )}
        </ChartPanel>

        <ChartPanel title="Delayed orders by plant" subtitle="Open orders past their due date, right now.">
          {delayedRows.length > 0 ? (
            <ChartBox height={320}>
              <BarChart data={delayedRows}>
                <CartesianGrid stroke={ERP_CHART_THEME.grid} vertical={false} />
                <XAxis dataKey="plant_name" stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} />
                <YAxis stroke={ERP_CHART_THEME.axis} tick={{ fill: ERP_CHART_THEME.axis, fontSize: 12 }} tickLine={false} axisLine={false} allowDecimals={false} />
                <ChartTooltip />
                <Bar dataKey="delayed_orders" fill={ERP_CHART_THEME.palette[4]} radius={[6, 6, 0, 0]} name="Delayed orders" />
              </BarChart>
            </ChartBox>
          ) : (
            <ChartEmptyState label={isLoading ? "Loading…" : rows.length ? "Delayed orders could not be loaded for these plants." : "No delayed-order data is available for plant comparison."} />
          )}
        </ChartPanel>
      </div>

      <section className="erp-panel rounded-[1.7rem] p-6">
        <div className="flex items-center gap-1.5">
          <h2 className="text-xl font-semibold text-foreground">Plant Scoreboard</h2>
          <KpiInfo label="Plant Scoreboard" spec={kpiInfo("plant_rows", meta)} />
        </div>
        <p className="mt-1 text-sm text-muted-foreground">Work, stock, dispatch readiness and delayed demand by plant. Stock and orders are right now; OTIF and dispatched follow the period.</p>
        <div className="mt-5">
          <DataGrid
            rows={rows}
            emptyLabel={isLoading ? "Loading…" : "No plants are available in the current scope."}
            rowKey={(row: any) => row.plant_id}
            columns={[
              {
                key: "plant_name",
                label: "Plant",
                render: (row: any) => (
                  <div>
                    <p className="font-semibold text-foreground">{row.plant_name}</p>
                    <p className="text-xs text-muted-foreground">{row.plant_code}</p>
                  </div>
                ),
              },
              { key: "job_cards", label: "Open job cards", align: "right", render: (row: any) => count(row.job_cards) },
              { key: "blocked_jobs", label: "Blocked", align: "right", render: (row: any) => count(row.blocked_jobs) },
              { key: "inventory_value", label: "Stock value", align: "right", render: (row: any) => rupees(row.inventory_value) },
              { key: "no_cost_count", label: "No cost", align: "right", render: (row: any) => count(row.no_cost_count) },
              { key: "low_stock", label: "Low stock", align: "right", render: (row: any) => count(row.low_stock) },
              { key: "blocked_qty", label: "Paper on hold", align: "right", render: (row: any) => kg(row.blocked_qty) },
              { key: "qc_pending_kg", label: "Waiting for QC", align: "right", render: (row: any) => kg(row.qc_pending_kg) },
              { key: "ready_job_count", label: "Ready to dispatch", align: "right", render: (row: any) => count(row.ready_job_count) },
              { key: "delayed_orders", label: "Delayed", align: "right", render: (row: any) => count(row.delayed_orders) },
              { key: "otif_percent", label: "OTIF", align: "right", render: (row: any) => (isNum(row.otif_percent) ? `${row.otif_percent.toLocaleString("en-IN", { maximumFractionDigits: 1 })}%` : row.otif_percent === null && isNum(row.delayed_orders) ? "No closures" : failed) },
              { key: "dispatch_qty", label: "Dispatched", align: "right", render: (row: any) => (isNum(row.dispatch_qty) ? `${row.dispatch_qty.toLocaleString("en-IN")} pcs` : failed) },
            ]}
          />
        </div>
      </section>
    </div>
  )
}
