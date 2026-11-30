"use client"

import { ClipboardCheck, PackageSearch, PauseCircle, ShieldAlert, Truck } from "lucide-react"

import { AnalyticsFilters } from "@/components/erp/analytics-filters"
import { DataGrid } from "@/components/erp/data-grid"
import { ExecutiveHero, MetricCard, MetricRail, Panel, StatusBadge } from "@/components/erp/shell"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import { useAnalyticsContext } from "@/components/providers/analytics-provider"
import { useSyncAnalyticsRange } from "@/hooks/use-analytics-range"
import { useExceptionReport } from "@/hooks/use-analytics"
import { MODULE_APPEARANCES } from "@/lib/erp-appearance"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"

const num = (value: unknown) => (isNum(value) ? value.toLocaleString("en-IN", { maximumFractionDigits: 2 }) : "—")
const dayWords = (value: unknown) => {
  const day = new Date(`${String(value || "").slice(0, 10)}T00:00:00+05:30`)
  return Number.isNaN(day.getTime()) ? "—" : day.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
}
const STAGE_WORDS: Record<string, string> = { SLITTING: "Slitting", WINDER: "Winding", OVEN: "Oven", PROCESS: "Process", PACKING: "Packing", QC: "QC", DISPATCH: "Dispatch" }
const stageWord = (value: unknown) => STAGE_WORDS[String(value || "").toUpperCase()] || String(value || "—")

export default function ExceptionCenterPage() {
  const { startDate, endDate, plantScope, granularity } = useAnalyticsContext()
  const plant = plantScope === "ALL" ? undefined : plantScope || undefined
  // 30 Nov Stream E: the exceptions report itself (no overstock: low stock follows reorder levels only).
  const query = useExceptionReport({ startDate, endDate, plant, granularity })
  const data: any = query.data
  useSyncAnalyticsRange(data?.available_range)

  const meta = data?.meta
  const summary: any = data?.summary || {}
  const loading = query.isLoading
  const requestError = query.isError ? partErrorReason(query.error) : null
  const partError = (key: string) => requestError || kpiError(meta, key)
  const retry = () => void query.refetch()
  const list = (key: string) => (Array.isArray(data?.[key]) ? data[key] : [])
  const delayedOrders = list("delayed_orders")
  const lowStock = list("low_stock")
  const blockedJobs = list("blocked_jobs")
  const activeHolds = list("active_holds")
  const floorEntries = list("unscheduled_entries")

  // A list whose part failed shows the failure; while loading it says so.
  const listState = (key: string) => (loading ? <p className="py-6 text-center text-[13px] text-muted-foreground" role="status">Loading…</p> : partError(key) ? <PartError reason={partError(key) || undefined} onRetry={retry} /> : null)

  return (
    <div className="space-y-6">
      <ExecutiveHero
        appearance={MODULE_APPEARANCES.analytics}
        badge="Exception Center"
        testId="analytics-exceptions-hero"
        title="Delayed, blocked, held, and low-stock signals in one queue"
        description="This page collapses commercial, production, inventory, and QC exceptions into a single owner-ready action surface."
        aside={isNum(summary.active_qc_holds) ? <StatusBadge value={summary.active_qc_holds > 0 ? "QC_HOLD" : "ACTIVE"} label={`${num(summary.active_qc_holds)} active holds`} /> : undefined}
      />

      <AnalyticsFilters />

      <MetricRail className="2xl:grid-cols-5">
        <MetricCard label="Delayed orders" value={num(summary.delayed_orders)} detail="Open beyond the due date" icon={Truck} tone="rose" info={kpiInfo("delayed_orders", meta)} error={partError("delayed_orders")} loading={loading} onRetry={retry} />
        <MetricCard label="Low stock" value={num(summary.low_stock_items)} detail="Usable below the reorder level" icon={PackageSearch} tone="amber" info={kpiInfo("low_stock_items", meta)} error={partError("low_stock_items")} loading={loading} onRetry={retry} />
        <MetricCard label="Blocked jobs" value={num(summary.blocked_jobs)} detail="On a QC hold or not started" icon={ShieldAlert} tone="rose" info={kpiInfo("blocked_jobs", meta)} error={partError("blocked_jobs")} loading={loading} onRetry={retry} />
        <MetricCard label="Active QC holds" value={num(summary.active_qc_holds)} detail="Not yet released" icon={PauseCircle} tone="violet" info={kpiInfo("active_qc_holds", meta)} error={partError("active_qc_holds")} loading={loading} onRetry={retry} />
        <MetricCard label="Floor entries to review" value={num(summary.floor_entries_to_review)} detail="Saved with a flag" icon={ClipboardCheck} tone="amber" info={kpiInfo("floor_entries_to_review", meta)} error={partError("floor_entries_to_review")} loading={loading} onRetry={retry} />
      </MetricRail>
      <DataLine notes={dataNotes(meta)} className="-mt-3" />

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel title="Delayed Orders" subtitle="Orders already late and still open.">
          {listState("delayed_orders") ?? (
            <DataGrid
              rows={delayedOrders}
              emptyLabel="No delayed orders are currently flagged."
              rowKey={(row: any) => row.order_id}
              columns={[
                { key: "order_no", label: "Order" },
                { key: "customer_name", label: "Customer" },
                { key: "due_date", label: "Due Date", render: (row: any) => dayWords(row.due_date) },
                { key: "days_late", label: "Days late", align: "right", render: (row: any) => num(row.days_late) },
                { key: "status", label: "Status", render: (row: any) => <StatusBadge value={row.status} /> },
              ]}
            />
          )}
        </Panel>

        <Panel title="Blocked Jobs" subtitle="Open cards on a QC hold, or whose current stage is planned but not started.">
          {listState("blocked_jobs") ?? (
            <DataGrid
              rows={blockedJobs}
              emptyLabel="No blocked job cards are currently flagged."
              rowKey={(row: any) => row.job_card_id}
              columns={[
                { key: "job_card_no", label: "Job Card" },
                { key: "customer_name", label: "Customer" },
                { key: "current_stage", label: "Stage", render: (row: any) => stageWord(row.current_stage) },
                { key: "reason", label: "Why", render: (row: any) => row.reason || row.status || "-" },
              ]}
            />
          )}
        </Panel>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel title="Low Stock" subtitle="Usable stock below the reorder level (stock-alert rule, else the material's level). No reorder level: never low.">
          {listState("low_stock_items") ?? (
            <DataGrid
              rows={lowStock}
              emptyLabel="No material is below its reorder level."
              rowKey={(row: any) => `${row.plant_id}-${row.item_id || row.id}`}
              columns={[
                { key: "name", label: "Item", render: (row: any) => row.name || row.item_code || "-" },
                { key: "usable_qty", label: "Usable", align: "right", render: (row: any) => `${num(row.usable_qty ?? row.available_qty)} ${String(row.unit || "").toLowerCase()}`.trim() },
                { key: "reorder_level", label: "Reorder at", align: "right", render: (row: any) => `${num(row.reorder_level)} ${String(row.unit || "").toLowerCase()}`.trim() },
                { key: "severity", label: "Level", render: (row: any) => <StatusBadge value={row.severity === "CRITICAL" ? "BLOCKED" : "PENDING"} label={row.severity === "CRITICAL" ? "Critical" : "Warning"} /> },
              ]}
            />
          )}
        </Panel>

        <Panel title="QC Holds and Floor Entries" subtitle="Quality holds still open, and floor entries saved with a flag for review.">
          <div className="space-y-4">
            {listState("active_qc_holds") ?? (
              <DataGrid
                rows={activeHolds}
                emptyLabel="No active QC holds are currently flagged."
                rowKey={(row: any, index) => String(row.id || row.job_card_id || index)}
                columns={[
                  { key: "job_card_no", label: "Job card", render: (row: any) => row.job_card_no || "-" },
                  { key: "stage_type", label: "Stage", render: (row: any) => stageWord(row.stage_type) },
                  { key: "reason", label: "Reason", render: (row: any) => row.reason || row.hold_reason || "-" },
                ]}
              />
            )}
            {listState("floor_entries_to_review") ?? (
              <DataGrid
                rows={floorEntries}
                emptyLabel="No floor entries are waiting for review."
                rowKey={(row: any, index) => `${row.entry_no || row.job_card_id || "entry"}-${index}`}
                columns={[
                  { key: "check", label: "Check" },
                  { key: "job_card_no", label: "Job card", render: (row: any) => row.job_card_no || "-" },
                  { key: "stage", label: "Stage", render: (row: any) => stageWord(row.stage) },
                  { key: "business_date", label: "Date", render: (row: any) => dayWords(row.business_date) },
                ]}
              />
            )}
          </div>
        </Panel>
      </div>
    </div>
  )
}
