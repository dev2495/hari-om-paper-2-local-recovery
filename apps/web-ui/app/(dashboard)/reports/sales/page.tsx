"use client"

import { useMemo } from "react"
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

import { ChartTooltip } from "@/components/erp/charts"

import { ClosuresByReason } from "@/components/sales/closures-by-reason"
import { RoleGate } from "@/components/workspace/role-gate"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import {
  DrillLink,
  KpiRail,
  LeadTimeAnatomy,
  NoteCallout,
  Panel,
  Pill,
  ReportFilterBar,
  ReportHero,
  FilterField,
  formatCurrency,
  formatNumber,
  formatPct,
} from "@/components/reports/primitives"
import { reportLoadNote } from "@/components/reports/report-load"
import { useAuth } from "@/context/AuthContext"
import { useCustomer360, useLeadtimeAnatomy, useSalesReport } from "@/hooks/use-analytics"
import { usePlantScopeLabel } from "@/hooks/use-plant-scope-label"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"


// "2026-11-03" → "3 Nov" (30 Nov 2026: no raw ISO month-day on the axis).
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
function dayLabel(value: unknown, index: number) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ""))
  return match ? `${Number(match[3])} ${MONTHS[Number(match[2]) - 1]}` : String(value || `Day ${index + 1}`)
}

export default function SalesReportsWrapper() {
  return (
    <RoleGate allow={["Sales", "Owner", "Admin", "PlantManager"]}>
      <SalesPulsePage />
    </RoleGate>
  )
}

const FLOW_STAGE = /order → released|released → last dispatch/i
const stageLabel = (label: unknown) => String(label || "Stage").replace(/^\d+\.\s*/, "")
const dayWords = (value: unknown) => {
  const day = new Date(`${String(value || "").slice(0, 10)}T00:00:00+05:30`)
  return Number.isNaN(day.getTime()) ? "—" : day.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
}

function SalesPulsePage() {
  const { activePlant } = useAuth()
  const activePlantLabel = usePlantScopeLabel(activePlant)
  const today = new Date().toISOString().split("T")[0]
  const startDate = new Date(Date.now() - 29 * 24 * 60 * 60 * 1000).toISOString().split("T")[0]
  const plant = activePlant || undefined

  // 30 Nov Stream E: the real sales report. OTIF, closed orders, lead time and dispatch qty follow this window;
  // backlog and delayed orders are right now. Each figure carries its own failure, never a 0.
  const salesQuery = useSalesReport({ startDate, endDate: today, plant, granularity: "day" })
  const leadtimeQuery = useLeadtimeAnatomy({ startDate, endDate: today, plant })
  const customersQuery = useCustomer360({ startDate, endDate: today, plant })
  const sales: any = salesQuery.data || {}
  const salesMeta = sales.meta
  const summary: any = sales.summary || {}
  const leadtime: any = leadtimeQuery.data || {}
  const customers = customersQuery.data
  const salesError = salesQuery.isError ? partErrorReason(salesQuery.error) : null
  const partError = (key: string) => salesError || kpiError(salesMeta, key)
  const leadError = leadtimeQuery.isError ? partErrorReason(leadtimeQuery.error) : kpiError(leadtime.meta, "orders") || kpiError(leadtime.meta, "stages")
  const customersNote = reportLoadNote(customersQuery.error)
  const retrySales = () => void salesQuery.refetch()
  const loading = salesQuery.isLoading

  const series = useMemo(() => (Array.isArray(sales.series) ? sales.series : []), [sales.series])
  const flowData = useMemo(
    () =>
      series.map((r: any, i: number) => ({
        label: dayLabel(r.bucket || r.label, i),
        booked: Number(r.orders_created || 0),
        closed: Number(r.orders_closed || 0),
        dispatched: Number(r.dispatch_qty || 0),
      })),
    [series],
  )

  const customerRows: any[] = Array.isArray((customers as any)?.rows) ? (customers as any).rows : []
  const customerSummary = (customers as any)?.summary || {}
  const delayedRows: any[] = Array.isArray(sales.delayed_rows) ? sales.delayed_rows : []

  // Order → release and release → last dispatch make the whole lead time; the floor stages sit inside the second.
  const leadStages: any[] = Array.isArray(leadtime.stages) ? leadtime.stages : []
  const flowStages = leadStages.filter((s) => FLOW_STAGE.test(String(s.label || ""))).map((s) => ({ label: stageLabel(s.label), days: Number(s.days || 0) }))
  const floorStages = leadStages.filter((s) => !FLOW_STAGE.test(String(s.label || "")))

  const otifMeasured = Number(summary.otif_measured || 0)
  const otifShown = isNum(summary.otif_percent) && otifMeasured > 0
  const num = (value: unknown, digits = 0) => (isNum(value) ? formatNumber(value, digits) : "—")

  return (
    <div className="space-y-5 pb-10" data-testid="reports-sales-page">
      <ReportHero
        eyebrow="Sales & commercial pulse"
        title="Sales pulse"
        description="Every customer-facing signal on one page. Click a row to drill into the order, customer, or specification."
        accent="emerald"
        chips={[
          { label: salesError ? `Orders: ${salesError}` : `${num(summary.orders_created)} orders this window`, tone: salesError ? "warn" : "neutral" },
          ...(salesError ? [] : [{ label: otifShown ? `OTIF ${formatPct(summary.otif_percent)} of ${formatNumber(otifMeasured)} closed` : "No closed orders to measure OTIF", tone: "neutral" as const }]),
          ...(customersNote ? [] : [{ label: `${customerRows.length} customers tracked`, tone: "neutral" as const }]),
          ...(salesError || !isNum(summary.order_to_dispatch_days) ? [] : [{ label: `Lead ${formatNumber(summary.order_to_dispatch_days, 1)} d`, tone: summary.order_to_dispatch_days > 21 ? ("warn" as const) : ("neutral" as const) }]),
        ]}
      />

      <ReportFilterBar>
        <FilterField label="Period">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">Last 30 days</span>
        </FilterField>
        <FilterField label="Plant">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">{activePlantLabel}</span>
        </FilterField>
      </ReportFilterBar>

      <KpiRail
        items={[
          { label: "Orders created", value: num(summary.orders_created), tone: "cyan", detail: "Entered in the window", info: kpiInfo("orders_created", salesMeta), error: partError("orders_created"), loading, onRetry: retrySales },
          { label: "Closed", value: num(summary.closed_orders), tone: "emerald", detail: "Last dispatch in the window", info: kpiInfo("closed_orders", salesMeta), error: partError("closed_orders"), loading, onRetry: retrySales },
          { label: "Released backlog", value: num(summary.backlog_orders), tone: "amber", detail: "Released, not yet fully dispatched", info: kpiInfo("backlog_orders", salesMeta), error: partError("backlog_orders"), loading, onRetry: retrySales },
          { label: "OTIF", value: otifShown ? formatPct(summary.otif_percent) : "No closures", tone: "emerald", detail: `${formatNumber(otifMeasured)} closed orders with a due date`, info: kpiInfo("otif_percent", salesMeta), error: partError("otif_percent"), loading, onRetry: retrySales },
          { label: "Delayed", value: num(summary.delayed_orders), tone: Number(summary.delayed_orders) ? "rose" : "emerald", detail: "Open and past the due date", info: kpiInfo("delayed_orders", salesMeta), error: partError("delayed_orders"), loading, onRetry: retrySales },
          {
            label: "Order → last dispatch",
            value: isNum(summary.order_to_dispatch_days) ? `${formatNumber(summary.order_to_dispatch_days, 1)} d` : "No closures",
            tone: "slate",
            detail: isNum(summary.release_to_dispatch_days) ? `Release → last dispatch ${formatNumber(summary.release_to_dispatch_days, 1)} d` : "Average on closed orders",
            info: kpiInfo("order_to_dispatch_days", salesMeta),
            error: partError("order_to_dispatch_days"),
            loading,
            onRetry: retrySales,
          },
        ]}
      />
      <DataLine notes={dataNotes(salesMeta)} className="-mt-2" />

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <Panel eyebrow="This window" title="Orders in and out" description="Booked and closed in the window, and pieces dispatched.">
          {loading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : salesError ? <PartError reason={salesError} onRetry={retrySales} /> : (
            <dl className="divide-y divide-border overflow-hidden rounded-lg border border-border text-[13px]">
              {([
                ["Orders created", num(summary.orders_created)],
                ["Orders closed", num(summary.closed_orders)],
                ["Closed with a due date (OTIF measured)", formatNumber(otifMeasured)],
                ["Dispatched", isNum(summary.dispatch_qty) ? `${formatNumber(summary.dispatch_qty)} pcs` : "—"],
                ["Waiting for approval now", num(summary.approval_queue)],
                ["Open orders now", num(summary.open_orders)],
              ] as Array<[string, string]>).map(([label, value]) => (
                <div key={label} className="flex min-h-11 items-center justify-between gap-3 px-3 py-2">
                  <dt className="text-foreground/85">{label}</dt>
                  <dd className="font-semibold tabular-nums text-foreground">{value}</dd>
                </div>
              ))}
            </dl>
          )}
        </Panel>
        <Panel eyebrow="Order flow" title="Booked, closed and dispatched" description="Orders booked and closed per day (bars) with pieces dispatched (line).">
          {loading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : partError("series") ? <PartError reason={partError("series") || undefined} onRetry={retrySales} /> : flowData.some((row: any) => row.booked + row.closed + row.dispatched > 0) ? (
            <div className="h-[260px]">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={flowData}>
                  <CartesianGrid vertical={false} strokeDasharray="3 3" />
                  <XAxis dataKey="label" tickLine={false} axisLine={false} minTickGap={14} />
                  <YAxis yAxisId="o" tickLine={false} axisLine={false} width={30} allowDecimals={false} />
                  <YAxis yAxisId="p" orientation="right" tickLine={false} axisLine={false} width={52} tickFormatter={(value) => Number(value).toLocaleString("en-IN")} />
                  <Tooltip content={<ChartTooltip />} />
                  <Bar yAxisId="o" dataKey="booked" name="Booked" fill="hsl(var(--chart-2))" radius={[3, 3, 0, 0]} maxBarSize={12} />
                  <Bar yAxisId="o" dataKey="closed" name="Closed" fill="hsl(var(--chart-7))" radius={[3, 3, 0, 0]} maxBarSize={12} />
                  <Line yAxisId="p" type="monotone" dataKey="dispatched" name="Dispatched pcs" stroke="hsl(var(--chart-1))" strokeWidth={2} dot={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          ) : <NoteCallout tone="neutral">No orders booked, closed or dispatched in this window.</NoteCallout>}
          {loading || salesError || !isNum(summary.dispatch_qty) ? null : <p className="mt-2 text-[12px] text-muted-foreground">{formatNumber(summary.dispatch_qty)} pcs dispatched in the window.</p>}
        </Panel>
      </div>

      <ClosuresByReason />

      <Panel eyebrow="Lead-time anatomy" title="Where the lead-time days are going" description={isNum(leadtime.samples) ? `Average days on the ${formatNumber(leadtime.samples)} orders closed in the window.` : "Average days on the orders closed in the window."}>
        {leadtimeQuery.isLoading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : leadError ? <PartError reason={leadError} onRetry={() => void leadtimeQuery.refetch()} /> : leadStages.length ? (
          <>
            {flowStages.length ? <LeadTimeAnatomy stages={flowStages} /> : null}
            {floorStages.length ? (
              <div className="mt-3">
                <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Inside production (days a card spends at each stage)</p>
                <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] text-muted-foreground md:grid-cols-3">
                  {floorStages.map((s: any) => (
                    <li key={s.label} className="flex justify-between gap-2">
                      <span>{stageLabel(s.label)} <span className="text-[11px]">({formatNumber(Number(s.samples || 0))} cards)</span></span>
                      <span className="font-semibold text-foreground">{formatNumber(Number(s.days || 0), 1)} d</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </>
        ) : <NoteCallout tone="neutral">Not enough closed orders for a lead-time breakdown yet.</NoteCallout>}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <Panel eyebrow="Customer 360" title="Top customers — risk-sorted" description={customersNote ? "Customer list could not be shown." : `${customerSummary.active_customers || customerRows.length} active · ${customerSummary.at_risk_customers || 0} at risk.`}>
          {customersNote ? <NoteCallout tone="warn">{customersNote}</NoteCallout> : customerRows.length ? (
            <div className="overflow-x-auto"><table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                  <th className="py-2 pr-3">Customer</th>
                  <th className="py-2 pr-3 text-right">Open ₹</th>
                  <th className="py-2 pr-3 text-right">Dispatched ₹</th>
                  <th className="py-2 pr-3 text-right">OTIF</th>
                  <th className="py-2 pr-3">Risk</th>
                  <th className="py-2 pr-3" />
                </tr>
              </thead>
              <tbody>
                {customerRows.slice(0, 10).map((c: any) => (
                  <tr key={c.customer_id} className="border-b border-border">
                    <td className="py-2 pr-3 font-medium text-foreground">{c.customer_name}</td>
                    <td className="py-2 pr-3 text-right">{formatCurrency(Number(c.open_value || 0))}</td>
                    <td className="py-2 pr-3 text-right">{formatCurrency(Number(c.dispatched_value || 0))}</td>
                    <td className="py-2 pr-3 text-right">{formatPct(Number(c.otif_percent || 0))}</td>
                    <td className="py-2 pr-3">
                      <Pill tone={c.risk === "critical" ? "critical" : c.risk === "watch" ? "warn" : "ok"}>
                        {c.risk === "critical" ? "CRITICAL" : c.risk === "watch" ? "WATCH" : "OK"}
                      </Pill>
                    </td>
                    <td className="py-2 pr-3">
                      <DrillLink href={`/reports/customer-360?customer=${encodeURIComponent(c.customer_id || "")}`}>Open</DrillLink>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : (
            <NoteCallout tone="neutral">No customer-360 data in this window.</NoteCallout>
          )}
        </Panel>
        <Panel eyebrow="Delayed orders" title="Open orders past their due date" description="Oldest due date first. Right now, not limited to the window.">
          {loading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : partError("delayed_orders") ? <PartError reason={partError("delayed_orders") || undefined} onRetry={retrySales} /> : delayedRows.length ? (
            <ul className="divide-y divide-border">
              {delayedRows.slice(0, 8).map((row: any) => (
                <li key={row.order_id} className="flex min-h-11 items-center justify-between gap-3 py-2 text-sm">
                  <span className="min-w-0">
                    <span className="block truncate font-medium text-foreground">{row.order_no || "Order"} · {row.customer_name || "—"}</span>
                    <span className="block text-[12px] text-muted-foreground">Due {dayWords(row.due_date)}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-2">
                    {isNum(row.days_late) ? <Pill tone={row.days_late > 7 ? "critical" : "warn"}>{formatNumber(row.days_late)} days late</Pill> : null}
                    {row.order_id ? <DrillLink href={`/sales-orders/${row.order_id}`}>Open</DrillLink> : null}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <NoteCallout tone="ok">No open order is past its due date.</NoteCallout>
          )}
        </Panel>
      </div>
    </div>
  )
}
