"use client"

import { useMemo, useState } from "react"
import Link from "next/link"

import { RoleGate } from "@/components/workspace/role-gate"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import {
  DrillLink,
  KpiRail,
  MiniLadder,
  NoteCallout,
  Panel,
  ParetoChart,
  Pill,
  ReportFilterBar,
  ReportHero,
  FilterField,
  Waterfall,
  formatCurrency,
  formatNumber,
  formatPct,
} from "@/components/reports/primitives"
import { useAuth } from "@/context/AuthContext"
import { useScrapCostLadder, useVarianceReport } from "@/hooks/use-analytics"
import { usePlantScopeLabel } from "@/hooks/use-plant-scope-label"
import { isNum, kpiError, kpiInfo, dataNotes } from "@/lib/kpi-info-texts"
import { cn } from "@/lib/utils"

export default function VarianceWrapper() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Owner", "Admin", "QC"]}>
      <VarianceBridgePage />
    </RoleGate>
  )
}

const unitWord = (unit: unknown): string => (String(unit || "").toLowerCase() === "bamboo" ? "bamboos" : "pcs")
const money = (value: number) => `₹${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
const kg = (value: unknown) => (isNum(value) ? `${formatNumber(value, 0)} kg` : "—")

function monthWords(month: unknown, fallback: string) {
  const text = String(month || fallback).slice(0, 7)
  const day = new Date(`${text}-01T00:00:00+05:30`)
  return Number.isNaN(day.getTime()) ? text : day.toLocaleDateString("en-IN", { month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
}

function VarianceBridgePage() {
  const { activePlant } = useAuth()
  const activePlantLabel = usePlantScopeLabel(activePlant)
  const today = new Date().toISOString().split("T")[0]
  const startDate = new Date(Date.now() - 29 * 24 * 60 * 60 * 1000).toISOString().split("T")[0]
  const plant = activePlant || undefined

  // 30 Nov Stream E: variance from the month-end close of the window's last month; rejections from the floor log (quantities, not ₹).
  const varianceQuery = useVarianceReport({ startDate, endDate: today, plant })
  const scrapQuery = useScrapCostLadder({ startDate, endDate: today, plant })

  const report: any = varianceQuery.data || {}
  const meta = report.meta
  const summary: any = report.summary || {}
  const month = monthWords(summary.month, today)
  const requestError = varianceQuery.isError ? partErrorReason(varianceQuery.error) : null
  const partError = (key: string) => requestError || kpiError(meta, key)
  const loading = varianceQuery.isLoading
  const actualEntered = summary.actual_entered === true
  const plantNames = new Map<string, string>((Array.isArray(meta?.plants) ? meta.plants : []).map((row: any) => [String(row.plant_id), String(row.plant_name || row.plant_id)]))

  const bars = useMemo(() => {
    if (!isNum(summary.theoretical_kg)) return []
    const out: any[] = [{ label: "Theoretical", value: summary.theoretical_kg, total: true, tone: "anchor" }]
    // More issued or used than the spec needs is a loss (red); less is a gain (green).
    if (isNum(summary.issued_vs_theory_kg)) out.push({ label: "Issued vs theory", value: summary.issued_vs_theory_kg, tone: summary.issued_vs_theory_kg > 0 ? "negative" : "positive" })
    if (actualEntered && isNum(summary.count_vs_issued_kg)) {
      out.push({ label: "Count vs issued", value: summary.count_vs_issued_kg, tone: summary.count_vs_issued_kg > 0 ? "negative" : "positive" })
      if (isNum(summary.actual_kg)) out.push({ label: "Actual", value: summary.actual_kg, total: true, tone: "anchor" })
    } else if (isNum(summary.ledger_kg)) {
      out.push({ label: "Issued", value: summary.ledger_kg, total: true, tone: "anchor" })
    }
    return out
  }, [summary.theoretical_kg, summary.issued_vs_theory_kg, summary.count_vs_issued_kg, summary.actual_kg, summary.ledger_kg, actualEntered])

  const scrap: any = scrapQuery.data || {}
  const scrapError = scrapQuery.isError ? partErrorReason(scrapQuery.error) : kpiError(scrap.meta, "rows")
  const scrapRows: any[] = Array.isArray(scrap.rows) ? scrap.rows : []
  const units = Array.from(new Set(scrapRows.map((row) => unitWord(row.unit))))
  const totals = scrapRows.reduce((acc: Record<string, number>, row) => ({ ...acc, [unitWord(row.unit)]: (acc[unitWord(row.unit)] || 0) + Number(row.qty || 0) }), {})
  // Bamboos (Winding, Oven) and pieces are never added: the ladder shows one unit at a time.
  const [pickedUnit, setPickedUnit] = useState("")
  const unit = units.includes(pickedUnit) ? pickedUnit : units.includes("pcs") ? "pcs" : units[0] || "pcs"
  const unitRows = scrapRows.filter((row) => unitWord(row.unit) === unit)
  const unitTotal = unitRows.reduce((sum, row) => sum + Number(row.qty || 0), 0)
  let running = 0
  const ladderRows = unitRows.slice(0, 8).map((row: any) => {
    running += Number(row.qty || 0)
    const cumulative = unitTotal ? (running / unitTotal) * 100 : 0
    return { label: `${row.reason || "No reason"} · ${row.stage_label || row.stage || ""}`, value: Number(row.qty || 0), tone: cumulative <= 50 ? "critical" : cumulative <= 80 ? "warn" : "ok" }
  })
  const paretoBars = unitRows.slice(0, 8).map((row: any) => ({ label: String(row.reason || "No reason"), value: Number(row.qty || 0) }))
  const rejectedValue = totals.pcs ? `${formatNumber(totals.pcs)} pcs` : totals.bamboos ? `${formatNumber(totals.bamboos)} bamboos` : scrapRows.length ? "0" : "None"
  const rejectedDetail = totals.pcs && totals.bamboos ? `+ ${formatNumber(totals.bamboos)} bamboos at Winding and Oven` : `${formatNumber(Number(scrap.summary?.events || 0))} runs with a rejection`

  const itemRows: any[] = Array.isArray(report.items) ? report.items : []
  const variancePct = isNum(summary.variance_percent) ? Number(summary.variance_percent) : null
  const varianceValue = isNum(summary.variance_value) ? Number(summary.variance_value) : null
  const notEntered = "Not entered"

  return (
    <div className="space-y-5 px-6 pb-10 pt-2" data-testid="reports-variance-page">
      <ReportHero
        eyebrow="Quality & variance bridge"
        title="Material variance"
        description="Theoretical use → issued → actual use from the month-end close, the variance per material, and floor rejections by reason."
        accent="violet"
        chips={[
          { label: `Month: ${month}`, tone: "neutral" },
          { label: variancePct === null ? (actualEntered ? "Variance —" : "Actual use not entered") : `Variance ${formatPct(variancePct, 2)}`, tone: variancePct !== null && Math.abs(variancePct) > 5 ? "critical" : "neutral" },
          ...(varianceValue === null ? [] : [{ label: `${formatCurrency(varianceValue)} variance`, tone: Math.abs(varianceValue) > 100_000 ? ("critical" as const) : ("neutral" as const) }]),
          { label: `${formatNumber(scrapRows.length)} rejection reasons`, tone: "neutral" },
        ]}
      />

      <ReportFilterBar>
        <FilterField label="Window">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">Last 30 days · close of {month}</span>
        </FilterField>
        <FilterField label="Plant">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">{activePlantLabel}</span>
        </FilterField>
      </ReportFilterBar>

      <KpiRail
        items={[
          { label: "Theoretical kg", value: kg(summary.theoretical_kg), tone: "slate", info: kpiInfo("theoretical_kg", meta), error: partError("theoretical_kg"), loading, onRetry: () => void varianceQuery.refetch() },
          { label: "Issued kg", value: kg(summary.ledger_kg), tone: "cyan", info: kpiInfo("ledger_kg", meta), error: partError("ledger_kg"), loading, onRetry: () => void varianceQuery.refetch() },
          { label: "Actual kg", value: actualEntered ? kg(summary.actual_kg) : notEntered, tone: "cyan", detail: actualEntered ? undefined : `Month-end count for ${month}`, info: kpiInfo("actual_kg", meta), error: partError("actual_kg"), loading, onRetry: () => void varianceQuery.refetch() },
          { label: "Variance %", value: variancePct === null ? (actualEntered ? "—" : notEntered) : formatPct(variancePct, 2), tone: variancePct === null ? "slate" : Math.abs(variancePct) > 5 ? "rose" : "emerald", info: kpiInfo("variance_percent", meta), error: partError("variance_percent"), loading, onRetry: () => void varianceQuery.refetch() },
          { label: "Variance ₹", value: varianceValue === null ? (actualEntered ? "—" : notEntered) : formatCurrency(varianceValue), tone: "amber", detail: isNum(summary.rows_over_tolerance) ? `${formatNumber(summary.rows_over_tolerance)} materials over the limit` : undefined, info: kpiInfo("variance_value", meta), error: partError("variance_value"), loading, onRetry: () => void varianceQuery.refetch() },
          { label: "Rejected qty", value: rejectedValue, tone: "rose", detail: scrapRows.length ? rejectedDetail : "No rejections logged", info: kpiInfo("rejected_qty", scrap.meta), error: scrapError, loading: scrapQuery.isLoading, onRetry: () => void scrapQuery.refetch() },
        ]}
      />
      <DataLine notes={dataNotes(meta)} className="-mt-2" />

      <Panel eyebrow="The bridge" title={`Theoretical → actual (kg), ${month}`} description="What the spec needed, what the stock book issued, and what the month-end count says was used.">
        {loading ? (
          <NoteCallout tone="neutral">Loading…</NoteCallout>
        ) : partError("theoretical_kg") ? (
          <PartError reason={partError("theoretical_kg") || undefined} onRetry={() => void varianceQuery.refetch()} />
        ) : (
          <>
            {bars.length >= 2 ? <Waterfall bars={bars} unit="kg" /> : <NoteCallout tone="neutral">No month-end close figures for {month} yet.</NoteCallout>}
            {!actualEntered ? (
              <NoteCallout tone="warn">
                Month-end actual use is not entered for {month} yet, so the bridge stops at what was issued.{" "}
                <Link href="/production/reconciliation" className="font-semibold underline underline-offset-2">Open the month-end close</Link>
              </NoteCallout>
            ) : null}
          </>
        )}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <Panel
          eyebrow="Rejections (Pareto)"
          title="Where the rejections are concentrated"
          description="Rejected quantity by reason from the floor log, in the stage's own unit."
          actions={units.length > 1 ? (
            <div className="tube-segment max-sm:[&>button]:!h-11" role="group" aria-label="Unit">
              {units.map((value) => (
                <button key={value} type="button" aria-pressed={unit === value} onClick={() => setPickedUnit(value)}>{value === "bamboos" ? "Bamboos" : "Pieces"}</button>
              ))}
            </div>
          ) : undefined}
        >
          {scrapQuery.isLoading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : scrapError ? <PartError reason={scrapError} onRetry={() => void scrapQuery.refetch()} /> : paretoBars.length ? <ParetoChart bars={paretoBars} unit={unit} /> : <NoteCallout tone="ok">No rejections logged in this window.</NoteCallout>}
        </Panel>
        <Panel eyebrow="Rejection ladder" title="By reason and stage" description={unitRows.length ? `${formatNumber(unitTotal)} ${unit} rejected in this window.` : "Rejected quantity per reason."}>
          {scrapQuery.isLoading ? <NoteCallout tone="neutral">Loading…</NoteCallout> : scrapError ? <PartError reason={scrapError} onRetry={() => void scrapQuery.refetch()} /> : ladderRows.length ? (
            <MiniLadder rows={ladderRows} formatter={(v) => `${formatNumber(v)} ${unit}`} />
          ) : (
            <NoteCallout tone="ok">No rejections logged in this window.</NoteCallout>
          )}
        </Panel>
      </div>

      <Panel eyebrow="Per material" title={`Theoretical, issued and actual use, ${month}`} description="Where the spec maths, the stock book and the month-end count part ways. Largest variance first.">
        {loading ? (
          <NoteCallout tone="neutral">Loading…</NoteCallout>
        ) : requestError || kpiError(meta, "theoretical_kg") ? (
          <PartError reason={(requestError || kpiError(meta, "theoretical_kg")) ?? undefined} onRetry={() => void varianceQuery.refetch()} />
        ) : itemRows.length ? (
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                <th className="py-2 pr-3">Material</th>
                {plantNames.size > 1 ? <th className="py-2 pr-3">Plant</th> : null}
                <th className="py-2 pr-3 text-right">Theoretical</th>
                <th className="py-2 pr-3 text-right">Issued</th>
                <th className="py-2 pr-3 text-right">Actual</th>
                <th className="py-2 pr-3 text-right">Variance</th>
                <th className="py-2 pr-3 text-right">Variance ₹</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3" />
              </tr>
            </thead>
            <tbody>
              {itemRows.slice(0, 20).map((row: any, i: number) => {
                const uom = String(row.uom || "kg").toLowerCase()
                const variance = isNum(row.variance_kg) ? Number(row.variance_kg) : null
                const tone: "ok" | "warn" | "critical" = row.over_tolerance ? "critical" : row.needs_explanation ? "warn" : "ok"
                return (
                  <tr key={`${row.plant_id}-${row.item_code}-${i}`} className="border-b border-border">
                    <td className="py-2 pr-3">
                      <span className="font-medium text-foreground">{row.name || row.item_code}</span>
                      {row.name && row.item_code ? <span className="ml-1.5 text-[11.5px] text-muted-foreground">{row.item_code}</span> : null}
                    </td>
                    {plantNames.size > 1 ? <td className="py-2 pr-3">{plantNames.get(String(row.plant_id)) || "—"}</td> : null}
                    <td className="py-2 pr-3 text-right">{isNum(row.theoretical) ? `${formatNumber(row.theoretical)} ${uom}` : "—"}</td>
                    <td className="py-2 pr-3 text-right">{isNum(row.ledger) ? `${formatNumber(row.ledger)} ${uom}` : "—"}</td>
                    <td className="py-2 pr-3 text-right">{isNum(row.actual) && actualEntered ? `${formatNumber(row.actual)} ${uom}` : <span className="text-muted-foreground">{notEntered}</span>}</td>
                    <td className={cn("py-2 pr-3 text-right font-bold", variance !== null && variance > 0 && "text-signal-rose-ink", variance !== null && variance < 0 && "text-signal-emerald-ink")}>
                      {variance === null || !actualEntered ? "—" : `${variance > 0 ? "+" : ""}${formatNumber(variance)} ${uom}`}
                    </td>
                    <td className="py-2 pr-3 text-right">{isNum(row.variance_cost) && actualEntered ? money(row.variance_cost) : "—"}</td>
                    <td className="py-2 pr-3"><Pill tone={tone}>{tone === "critical" ? "Over the limit" : tone === "warn" ? "Needs a reason" : "Within the limit"}</Pill></td>
                    <td className="py-2 pr-3"><DrillLink href={`/inventory/items?code=${encodeURIComponent(row.item_code || "")}`}>Ledger</DrillLink></td>
                  </tr>
                )
              })}
            </tbody>
          </table></div>
        ) : (
          <NoteCallout tone="neutral">No materials in the month-end close for {month} yet.</NoteCallout>
        )}
      </Panel>
    </div>
  )
}
