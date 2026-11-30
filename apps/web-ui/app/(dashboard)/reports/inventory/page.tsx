"use client"

import { useMemo } from "react"
import Link from "next/link"

import { RoleGate } from "@/components/workspace/role-gate"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import {
  DonutWithCenter,
  DrillLink,
  KpiRail,
  NoteCallout,
  Panel,
  Pill,
  ReportFilterBar,
  ReportHero,
  FilterField,
  VelocityMatrix,
  formatCurrency,
  formatNumber,
} from "@/components/reports/primitives"
import { reportLoadNote } from "@/components/reports/report-load"
import { useAuth } from "@/context/AuthContext"
import { useInventoryHealthReport, useInventoryValuation, useItemVelocity } from "@/hooks/use-analytics"
import { useInwardStockAsOn } from "@/hooks/use-inventory"
import { usePlantScopeLabel } from "@/hooks/use-plant-scope-label"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"

export default function InventoryReportsWrapper() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Store", "Owner", "Admin"]}>
      <InventoryIntelligencePage />
    </RoleGate>
  )
}

const TYPE_COLORS = ["hsl(var(--chart-1))", "hsl(var(--chart-3))", "hsl(var(--chart-6))", "hsl(var(--chart-7))", "hsl(var(--chart-5))", "hsl(var(--chart-8))"]
const HEALTH_COLORS: Record<string, string> = { Usable: "hsl(var(--chart-7))", Reserved: "hsl(var(--chart-1))", "Waiting for QC": "hsl(var(--chart-6))", "On hold": "hsl(var(--chart-5))" }
const rupees = (value: unknown) => (isNum(value) ? `₹${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—")
const kg = (value: unknown) => (isNum(value) ? `${formatNumber(value, 0)} kg` : "—")
const unitText = (unit: unknown) => String(unit || "").toLowerCase()

function InventoryIntelligencePage() {
  const { activePlant } = useAuth()
  const activePlantLabel = usePlantScopeLabel(activePlant)
  const plant = activePlant || undefined

  // 30 Nov Stream E: stock value in ₹ by type (never kg and pcs added), items with no cost listed, low stock by the
  // reorder rule, health and age from the inventory-health report. Each part shows its own failure, never a 0.
  const valuationQuery = useInventoryValuation(plant)
  const healthQuery = useInventoryHealthReport({ plant })
  const velocityQuery = useItemVelocity({ horizonDays: 30, plant })
  const inwardStockQuery = useInwardStockAsOn({ material: "ALL", limit: 20 })
  const valuation: any = valuationQuery.data || {}
  const velocity = velocityQuery.data
  const velLoading = velocityQuery.isLoading

  const health: any = healthQuery.data || {}
  const meta = health.meta
  const summary: any = health.summary || {}
  const healthError = healthQuery.isError ? partErrorReason(healthQuery.error) : null
  const partError = (key: string) => healthError || kpiError(meta, key)
  const retryHealth = () => void healthQuery.refetch()
  const healthLoading = healthQuery.isLoading
  const valuationError = valuationQuery.isError ? partErrorReason(valuationQuery.error) : kpiError(valuation.meta, "total_value")
  const velocityNote = reportLoadNote(velocityQuery.error)

  const breakdown = useMemo(() => {
    const raw: any[] = Array.isArray(valuation.breakdown) ? valuation.breakdown : []
    return raw
      .filter((row) => Number(row.value || 0) > 0)
      .map((row, i) => ({ label: String(row.label || row.type || "Other"), value: Number(row.value || 0), color: TYPE_COLORS[i % TYPE_COLORS.length], items: Number(row.items || 0), noCost: Number(row.no_cost_items || 0) }))
  }, [valuation.breakdown])
  const breakdownTotal = isNum(valuation.total_value) ? valuation.total_value : breakdown.reduce((acc, b) => acc + b.value, 0)
  const noCostItems: any[] = Array.isArray(valuation.no_cost_items) ? valuation.no_cost_items : Array.isArray(health.no_cost_items) ? health.no_cost_items : []
  const noCostCount = isNum(summary.no_cost_count) ? summary.no_cost_count : isNum(valuation.no_cost_count) ? valuation.no_cost_count : null

  const statusMix = (Array.isArray(health.status_mix) ? health.status_mix : []).map((row: any) => ({ label: String(row.stock_status), value: Number(row.weight_kg || 0), color: HEALTH_COLORS[String(row.stock_status)] || "hsl(var(--chart-2))" }))
  const statusTotal = statusMix.reduce((acc: number, row: any) => acc + row.value, 0)
  const agingRows: any[] = Array.isArray(health.aging_buckets) ? health.aging_buckets : []
  const lowStockRows: any[] = Array.isArray(health.risk_items?.low_stock) ? health.risk_items.low_stock : []

  const velRows: any[] = Array.isArray((velocity as any)?.rows) ? (velocity as any).rows : []
  const velSummary = (velocity as any)?.summary || {}
  const points = velRows.slice(0, 18).map((r: any) => ({
    code: r.item_code,
    daysOnHand: Number(r.days_on_hand || 0),
    valueINR: Number(r.value_inr || 0),
    burnRate: Number(r.burn_per_day || 0),
    tone: r.tone as any,
  }))
  const dead = Number(velSummary.dead || 0)
  const watch = Number(velSummary.watch || 0)
  const inwardStockRows = Array.isArray((inwardStockQuery.data as any)?.items)
    ? (inwardStockQuery.data as any).items
    : Array.isArray((inwardStockQuery.data as any)?.rows)
      ? (inwardStockQuery.data as any).rows
      : []
  // top movers from velocity (highest burn)
  const topMovers = [...velRows].sort((a, b) => Number(b.burn_per_day || 0) - Number(a.burn_per_day || 0)).slice(0, 8)
  const loadingLine = <NoteCallout tone="neutral">Loading…</NoteCallout>

  return (
    <div className="space-y-5 px-6 pb-10 pt-2" data-testid="reports-inventory-page">
      <ReportHero
        eyebrow="Inventory intelligence"
        title="Inventory intelligence"
        description="Stock value in ₹ by material type, items with no cost, low stock by reorder level, stock health and age. Click any row to open the ledger."
        accent="amber"
        chips={[
          partError("total_value") ? { label: "Value: couldn't load", tone: "warn" } : { label: isNum(summary.total_value) ? `${formatCurrency(summary.total_value)} value` : "Value: —", tone: "neutral" },
          ...(partError("low_stock_count") || !isNum(summary.low_stock_count) ? [] : [{ label: `${formatNumber(summary.low_stock_count)} below reorder`, tone: summary.low_stock_count ? ("critical" as const) : ("ok" as const) }]),
          ...(noCostCount ? [{ label: `${formatNumber(noCostCount)} with no cost`, tone: "warn" as const }] : []),
          ...(velocityNote
            ? [{ label: `Item velocity: ${velocityNote}`, tone: "warn" as const }]
            : [
                { label: `${watch} watch`, tone: watch ? ("warn" as const) : ("neutral" as const) },
                { label: `${dead} dead stock`, tone: dead ? ("warn" as const) : ("neutral" as const) },
              ]),
        ]}
      />

      <ReportFilterBar>
        <FilterField label="As of">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">
            {new Date().toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })}
          </span>
        </FilterField>
        <FilterField label="Plant">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">{activePlantLabel}</span>
        </FilterField>
      </ReportFilterBar>

      <KpiRail
        items={[
          { label: "Stock value", value: isNum(summary.total_value) ? formatCurrency(summary.total_value) : "—", tone: "violet", detail: "₹ only, at each reel's or lot's rate", info: kpiInfo("total_value", meta), error: partError("total_value"), loading: healthLoading, onRetry: retryHealth, href: "/inventory" },
          { label: "Items with no cost", value: isNum(summary.no_cost_count) ? formatNumber(summary.no_cost_count) : "—", tone: Number(summary.no_cost_count) ? "amber" : "emerald", detail: "Left out of the value", info: kpiInfo("no_cost_count", meta), error: partError("no_cost_count"), loading: healthLoading, onRetry: retryHealth, href: "/inventory/rm-costing" },
          { label: "Below reorder level", value: isNum(summary.low_stock_count) ? formatNumber(summary.low_stock_count) : "—", tone: Number(summary.low_stock_count) ? "rose" : "emerald", detail: `${isNum(summary.low_stock_critical) ? formatNumber(summary.low_stock_critical) : "—"} critical · ${isNum(summary.no_reorder_level_count) ? formatNumber(summary.no_reorder_level_count) : "—"} have no level`, info: kpiInfo("low_stock_count", meta), error: partError("low_stock_count"), loading: healthLoading, onRetry: retryHealth, href: "/inventory/stock-alerts" },
          { label: "Usable paper", value: kg(summary.usable_kg), tone: "emerald", detail: `${kg(summary.reserved_kg)} reserved`, info: kpiInfo("usable_kg", meta), error: partError("usable_kg"), loading: healthLoading, onRetry: retryHealth },
          { label: "Waiting for QC", value: kg(summary.qc_hold_qty), tone: Number(summary.qc_hold_qty) ? "amber" : "slate", detail: `${kg(summary.blocked_qty)} on hold`, info: kpiInfo("qc_hold_qty", meta), error: partError("qc_hold_qty"), loading: healthLoading, onRetry: retryHealth, href: "/quality/incoming" },
          { label: "Paper on hand", value: kg(summary.paper_kg), tone: "cyan", detail: `${isNum(summary.paper_reels) ? formatNumber(summary.paper_reels) : "—"} reels`, info: kpiInfo("paper_kg", meta), error: partError("paper_kg"), loading: healthLoading, onRetry: retryHealth },
        ]}
      />
      <DataLine notes={dataNotes(meta)} className="-mt-2" />

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel eyebrow="Stock composition" title="Value by material type" description="₹ only. Items with no cost are listed below, not counted as ₹0.">
          {valuationQuery.isLoading ? loadingLine : valuationError ? (
            <PartError reason={valuationError} onRetry={() => void valuationQuery.refetch()} />
          ) : breakdown.length ? (
            <>
              <DonutWithCenter slices={breakdown} centerTop={formatCurrency(breakdownTotal)} centerBottom="TOTAL" />
              <ul className="mt-3 divide-y divide-border rounded-lg border border-border text-[12.5px]">
                {breakdown.map((row) => (
                  <li key={row.label} className="flex items-center justify-between gap-3 px-3 py-2">
                    <span className="text-foreground/85">{row.label} <span className="text-muted-foreground">· {formatNumber(row.items)} items{row.noCost ? ` · ${formatNumber(row.noCost)} no cost` : ""}</span></span>
                    <span className="font-semibold tabular-nums">{rupees(row.value)}</span>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <NoteCallout tone="neutral">No stock with a cost for this plant.</NoteCallout>
          )}
        </Panel>
        <Panel eyebrow="Velocity matrix" title="Days-on-hand vs value — by SKU" description="Bottom-right = dead-stock; top-left = firefight zone. Reorder line at 10 days.">
          {velocityNote ? (
            <NoteCallout tone="warn">{velocityNote}</NoteCallout>
          ) : velLoading ? (
            loadingLine
          ) : points.length ? (
            <VelocityMatrix points={points} />
          ) : (
            <NoteCallout tone="neutral">No item movement data yet — wait for ledger entries.</NoteCallout>
          )}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel eyebrow="Stock health" title="Paper by stock state (kg)" description="Usable, reserved, waiting for QC and on hold, right now.">
          {healthLoading ? loadingLine : partError("usable_kg") ? (
            <PartError reason={partError("usable_kg") || undefined} onRetry={retryHealth} />
          ) : statusTotal > 0 ? (
            <DonutWithCenter slices={statusMix} centerTop={`${formatNumber(statusTotal)}`} centerBottom="KG" />
          ) : (
            <NoteCallout tone="neutral">No paper on hand.</NoteCallout>
          )}
        </Panel>
        <Panel eyebrow="Age of stock" title="Kg and ₹ by age" description="How long stock has been on hand since it came in.">
          {healthLoading ? loadingLine : partError("total_value") ? (
            <PartError reason={partError("total_value") || undefined} onRetry={retryHealth} />
          ) : agingRows.length ? (
            <div className="overflow-x-auto"><table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                  <th className="py-2 pr-3">Age</th>
                  <th className="py-2 pr-3 text-right">Kg</th>
                  <th className="py-2 pr-3 text-right">Value</th>
                </tr>
              </thead>
              <tbody>
                {agingRows.map((row) => (
                  <tr key={row.bucket} className="border-b border-border">
                    <td className="py-2 pr-3">{/^\d/.test(String(row.bucket)) && !String(row.bucket).includes("days") ? `${row.bucket} days` : row.bucket}</td>
                    <td className="py-2 pr-3 text-right">{kg(row.kg)}</td>
                    <td className="py-2 pr-3 text-right">{rupees(row.value_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : (
            <NoteCallout tone="neutral">No stock to age.</NoteCallout>
          )}
        </Panel>
      </div>

      <Panel eyebrow="Client stock-as-on" title="Amigo labels, source documents, locations, and QC status" description="Reel and batch rows use the same fields captured during inward. Use this for quick trace from Amigo no to bill/PO/location.">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[920px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                {["Type", "Date", "Amigo no", "Party/Mill", "Item/Variety", "Qty", "PO", "Bill", "Rate", "Location", "QC"].map((head) => (
                  <th key={head} className="py-2 pr-3">{head}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {inwardStockRows.map((row: any) => (
                <tr key={`${row.entity_type}-${row.entity_id}`} className="border-b border-border">
                  <td className="py-2 pr-3">{row.entity_type || "-"}</td>
                  <td className="py-2 pr-3">{row.date || "-"}</td>
                  <td className="py-2 pr-3 font-semibold text-foreground">{row.amigo_no || "-"}</td>
                  <td className="py-2 pr-3">{row.mill || row.party_name || "-"}</td>
                  <td className="py-2 pr-3">{row.variety || row.item_name || "-"}</td>
                  <td className="py-2 pr-3">{formatNumber(row.reel_weight || row.tank_weight || row.current_qty, 2)} {row.reel_weight || row.tank_weight ? "kg" : unitText(row.uom || row.unit)}</td>
                  <td className="py-2 pr-3">{row.po || "-"}</td>
                  <td className="py-2 pr-3">{row.bill || "-"}</td>
                  <td className="py-2 pr-3">{isNum(Number(row.rate)) && Number(row.rate) > 0 ? rupees(Number(row.rate)) : "No cost"}</td>
                  <td className="py-2 pr-3">{row.location || "-"}</td>
                  <td className="py-2 pr-3">{row.stock_status || "-"}</td>
                </tr>
              ))}
              {!inwardStockRows.length ? (
                <tr>
                  <td colSpan={11} className="py-6 text-center text-muted-foreground">No inward stock rows available yet.</td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel eyebrow="Top movers" title="Highest-velocity items (30d)" description="Burn rate × days-on-hand drives reorder pressure.">
          {velocityNote ? <NoteCallout tone="warn">{velocityNote}</NoteCallout> : velLoading ? loadingLine : topMovers.length ? (
            <div className="overflow-x-auto"><table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                  <th className="py-2 pr-3">Item</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3 text-right">Issued 30d</th>
                  <th className="py-2 pr-3 text-right">DOH</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3" />
                </tr>
              </thead>
              <tbody>
                {topMovers.map((row) => (
                  <tr key={row.item_code} className="border-b border-border">
                    <td className="py-2 pr-3 font-mono text-xs">{row.item_code}</td>
                    <td className="py-2 pr-3">{row.type}</td>
                    <td className="py-2 pr-3 text-right">{formatNumber(Number(row.issued_30d || 0))}</td>
                    <td className="py-2 pr-3 text-right">{formatNumber(Number(row.days_on_hand || 0), 1)} d</td>
                    <td className="py-2 pr-3">
                      <Pill tone={row.tone === "critical" ? "critical" : row.tone === "warn" ? "warn" : row.tone === "dead" ? "warn" : "ok"}>
                        {row.tone === "critical" ? "REORDER" : row.tone === "warn" ? "WATCH" : row.tone === "dead" ? "DEAD" : "OK"}
                      </Pill>
                    </td>
                    <td className="py-2 pr-3"><DrillLink href={`/inventory/items?code=${row.item_code}`}>Ledger</DrillLink></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : (
            <NoteCallout tone="neutral">No items in motion yet.</NoteCallout>
          )}
        </Panel>
        <Panel eyebrow="Below reorder level" title="Low stock by the reorder rule" description="Usable stock below the reorder level (active stock-alert rule, else the material's level). Critical first.">
          {healthLoading ? loadingLine : partError("low_stock_count") ? (
            <PartError reason={partError("low_stock_count") || undefined} onRetry={retryHealth} />
          ) : lowStockRows.length ? (
            <div className="overflow-x-auto"><table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                  <th className="py-2 pr-3">Item</th>
                  <th className="py-2 pr-3 text-right">Usable</th>
                  <th className="py-2 pr-3 text-right">Reorder at</th>
                  <th className="py-2 pr-3">Level</th>
                  <th className="py-2 pr-3" />
                </tr>
              </thead>
              <tbody>
                {lowStockRows.slice(0, 12).map((row) => (
                  <tr key={`${row.plant_id}-${row.item_id || row.item_code}`} className="border-b border-border">
                    <td className="py-2 pr-3">
                      <span className="font-medium text-foreground">{row.name || row.item_code}</span>
                      {row.name && row.item_code ? <span className="ml-1.5 text-[11.5px] text-muted-foreground">{row.item_code}</span> : null}
                    </td>
                    <td className="py-2 pr-3 text-right">{formatNumber(Number(row.usable_qty ?? row.available_qty ?? 0))} {unitText(row.unit)}</td>
                    <td className="py-2 pr-3 text-right">{formatNumber(Number(row.reorder_level || 0))} {unitText(row.unit)}</td>
                    <td className="py-2 pr-3"><Pill tone={row.severity === "CRITICAL" ? "critical" : "warn"}>{row.severity === "CRITICAL" ? "Critical" : "Warning"}</Pill></td>
                    <td className="py-2 pr-3"><DrillLink href="/purchase/scheduler?view=list">Demand and cover</DrillLink></td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          ) : (
            <NoteCallout tone="ok">No material is below its reorder level.</NoteCallout>
          )}
          {lowStockRows.length > 12 ? <p className="mt-2 text-[12px] text-muted-foreground">{formatNumber(lowStockRows.length - 12)} more on <Link href="/inventory/stock-alerts" className="font-semibold text-primary hover:underline">Stock alerts</Link>.</p> : null}
        </Panel>
      </div>

      <Panel eyebrow="Items with no cost" title={noCostCount ? `${formatNumber(noCostCount)} items have no cost` : "Items with no cost"} description="In stock with no rate on the reel, lot or material, so they are left out of the stock value. Set a rate to count them.">
        {valuationQuery.isLoading && healthLoading ? loadingLine : valuationError && healthError ? (
          <PartError reason={valuationError} onRetry={() => void valuationQuery.refetch()} />
        ) : noCostItems.length ? (
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                <th className="py-2 pr-3">Item</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3 text-right">On hand</th>
                <th className="py-2 pr-3" />
              </tr>
            </thead>
            <tbody>
              {noCostItems.slice(0, 15).map((row: any, index: number) => (
                <tr key={`${row.plant_id}-${row.item_id || row.item_code}-${index}`} className="border-b border-border">
                  <td className="py-2 pr-3">
                    <span className="font-medium text-foreground">{row.name || row.item_code}</span>
                    {row.name && row.item_code ? <span className="ml-1.5 text-[11.5px] text-muted-foreground">{row.item_code}</span> : null}
                  </td>
                  <td className="py-2 pr-3">{String(row.type || "—").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())}</td>
                  <td className="py-2 pr-3 text-right">{formatNumber(Number(row.qty || 0), 2)} {unitText(row.uom)}</td>
                  <td className="py-2 pr-3"><DrillLink href="/inventory/rm-costing">Set a rate</DrillLink></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        ) : (
          <NoteCallout tone="ok">Every item in stock has a cost.</NoteCallout>
        )}
      </Panel>
    </div>
  )
}
