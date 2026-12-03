"use client"

import Link from "next/link"
import { useParams } from "next/navigation"
import { useEffect, useMemo, useState } from "react"
import {
  Download,
  Factory,
  Flame,
  IndianRupee,
  Info,
  Layers,
  Lock,
  Package,
  Printer,
  RefreshCw,
  Scale,
  Search,
} from "lucide-react"

import { BackLink, Chip, EmptyBlock, PickPlant } from "@/components/inventory/stock-ui"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { useAuth } from "@/context/AuthContext"
import { useCount, useSinglePlant } from "@/hooks/use-stock"
import { fgAuditApi, type WipCardRow, type WipSummaryResponse } from "@/lib/api"
import { errorText, rupees } from "@/lib/api-stock"
import { cn } from "@/lib/utils"

const STAGE_META = {
  WINDER_TO_OVEN: {
    title: "After Winder → Waiting for Oven",
    short: "Winder → Oven",
    icon: Factory,
    accent: "from-sky-500/15 to-blue-500/5 border-sky-200 dark:border-sky-900/60",
    bar: "bg-sky-500",
    pill: "bg-sky-100 text-sky-900 dark:bg-sky-950/60 dark:text-sky-200",
  },
  OVEN_TO_PROCESS: {
    title: "After Oven → Waiting for Process",
    short: "Oven → Process",
    icon: Flame,
    accent: "from-amber-500/15 to-orange-500/5 border-amber-200 dark:border-amber-900/60",
    bar: "bg-amber-500",
    pill: "bg-amber-100 text-amber-900 dark:bg-amber-950/60 dark:text-amber-200",
  },
  PROCESS_UNBOXED: {
    title: "In Process → Unboxed Tubes",
    short: "Process Unboxed",
    icon: Package,
    accent: "from-violet-500/15 to-purple-500/5 border-violet-200 dark:border-violet-900/60",
    bar: "bg-violet-500",
    pill: "bg-violet-100 text-violet-900 dark:bg-violet-950/60 dark:text-violet-200",
  },
} as const

type StageFilter = "ALL" | "WINDER_TO_OVEN" | "OVEN_TO_PROCESS" | "PROCESS_UNBOXED"

const fmtNum = (val: number, digits = 0) =>
  Number(val || 0).toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })

function exportWipCsv(countNo: string, cards: WipCardRow[]) {
  const headers = [
    "Job Card",
    "Customer",
    "Size",
    "Colour",
    "Stage",
    "Released Qty (context)",
    "Winder->Oven Bamboos",
    "Winder->Oven Pcs",
    "Winder->Oven Kg",
    "Oven->Process Bamboos",
    "Oven->Process Pcs",
    "Oven->Process Kg",
    "Process Unboxed Pcs",
    "Process Unboxed Kg",
    "Total Stuck Pcs",
    "Total Stuck Kg",
    "Est WIP Value (INR)",
    "Cost Basis",
    "Age (Days)",
  ]
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`
  const lines = [
    headers.map(esc).join(","),
    ...cards.map((r) =>
      [
        r.job_card_no,
        r.customer_name,
        r.size_label,
        r.colour,
        r.current_stage,
        r.released_qty,
        r.winder_wip_bamboos,
        r.winder_wip_pcs,
        r.winder_wip_kg,
        r.oven_wip_bamboos,
        r.oven_wip_pcs,
        r.oven_wip_kg,
        r.process_unboxed_pcs,
        r.process_unboxed_kg,
        r.stuck_pcs,
        r.stuck_kg,
        r.est_wip_value_inr,
        r.cost_basis,
        r.age_days,
      ]
        .map(esc)
        .join(","),
    ),
  ]
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" })
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = `floor-wip-snapshot-${countNo.replace(/[^A-Za-z0-9_-]/g, "_")}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

export default function OpenCountWipSnapshotPage() {
  const params = useParams<{ id: string }>()
  const countId = String(params.id)
  const single = useSinglePlant()
  const { activePlant } = useAuth()
  const plantId = activePlant && activePlant !== "ALL" ? activePlant : undefined
  const countQuery = useCount(countId, 20000)

  const [wip, setWip] = useState<WipSummaryResponse | null>(null)
  const [wipLoading, setWipLoading] = useState(false)
  const [wipError, setWipError] = useState("")
  const [stageFilter, setStageFilter] = useState<StageFilter>("ALL")
  const [search, setSearch] = useState("")

  const count = countQuery.data
  const isCountOpen = Boolean(count && (count.status === "DRAFT" || count.status === "SUBMITTED"))

  const loadWip = async () => {
    setWipLoading(true)
    setWipError("")
    try {
      const res = await fgAuditApi.getWipSummary(plantId)
      setWip(res.data)
    } catch (err: any) {
      setWipError(errorText(err, "Could not load floor WIP snapshot."))
    } finally {
      setWipLoading(false)
    }
  }

  useEffect(() => {
    if (isCountOpen) {
      void loadWip()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCountOpen, plantId])

  const filteredCards = useMemo(() => {
    const list = wip?.cards || []
    const needle = search.trim().toLowerCase()
    return list.filter((c) => {
      if (stageFilter === "WINDER_TO_OVEN" && c.winder_wip_pcs <= 0) return false
      if (stageFilter === "OVEN_TO_PROCESS" && c.oven_wip_pcs <= 0) return false
      if (stageFilter === "PROCESS_UNBOXED" && c.process_unboxed_pcs <= 0) return false
      if (needle) {
        const hay = `${c.job_card_no} ${c.customer_name} ${c.size_label} ${c.colour} ${c.product_code}`.toLowerCase()
        if (!hay.includes(needle)) return false
      }
      return true
    })
  }, [wip, stageFilter, search])

  if (!single) return <PickPlant what="the WIP snapshot" />
  if (countQuery.isLoading) return <LoadingState label="Checking stock count session…" />
  if (!count) {
    return (
      <ErrorState
        title="Stock count not found"
        message={errorText(countQuery.error, "Open an active stock count session to view floor WIP.")}
        onRetry={() => void countQuery.refetch()}
      />
    )
  }

  // Strictly enforce: WIP Stock Value & Kgs ONLY shows while the Stock Count is OPEN
  if (!isCountOpen) {
    return (
      <div className="mx-auto max-w-2xl space-y-4 py-6">
        <BackLink href={`/inventory/counts/${countId}`}>Back to {count.count_no}</BackLink>
        <EmptyBlock
          icon={Lock}
          title="Floor WIP Snapshot is only available while a Stock Count is open"
          message={`Stock count ${count.count_no} is currently ${count.status_word.toLowerCase()}. Start or open an active stock count session to review read-only floor WIP kgs and valuation alongside physical store counting.`}
          action={
            <Link href={`/inventory/counts/${countId}`} className="erp-btn-primary !h-11">
              Return to {count.count_no}
            </Link>
          }
        />
      </div>
    )
  }

  const totals = wip?.totals || {
    cards_with_wip: 0,
    total_stuck_pcs: 0,
    total_stuck_bamboos: 0,
    total_stuck_kg: 0,
    total_est_value_inr: 0,
  }
  const totalKgForBar = Math.max(totals.total_stuck_kg, 0.001)

  return (
    <div className="mx-auto max-w-7xl space-y-6 pb-20">
      <div className="flex flex-wrap items-center justify-between gap-2 print:hidden">
        <BackLink href={`/inventory/counts/${countId}`}>Back to {count.count_no}</BackLink>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void loadWip()} disabled={wipLoading}>
            <RefreshCw className={cn("mr-1.5 h-3.5 w-3.5", wipLoading && "animate-spin")} />
            Refresh
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!filteredCards.length}
            onClick={() => exportWipCsv(count.count_no, filteredCards)}
          >
            <Download className="mr-1.5 h-3.5 w-3.5" />
            Export CSV
          </Button>
          <Button variant="outline" size="sm" onClick={() => window.print()}>
            <Printer className="mr-1.5 h-3.5 w-3.5" />
            Print
          </Button>
        </div>
      </div>

      {/* Hero Header */}
      <header className="rounded-2xl border border-border bg-gradient-to-br from-card via-card to-muted/30 p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Chip tone="blue" icon={Layers}>
                Read-Only · Open Count {count.count_no}
              </Chip>
              <Chip tone="emerald">Produced Qty Only · Unstarted Releases Excluded</Chip>
              <Chip tone="slate">Kept Outside RM Stock Book</Chip>
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              Floor Work-in-Progress (WIP) — Kgs &amp; Valuation
            </h1>
            <p className="max-w-3xl text-sm text-muted-foreground">
              Live stage-by-stage breakdown of semi-finished tubes physically produced on the shop floor that have not
              yet been packed into Finished Goods boxes. Strictly excludes released job cards that have not started
              winding.
            </p>
          </div>
        </div>

        {/* 4 Hero KPI Cards */}
        <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/60 p-4 dark:border-emerald-900/60 dark:bg-emerald-950/30">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
              <span>Est. WIP Stock Value</span>
              <IndianRupee className="h-4 w-4 text-emerald-600" />
            </div>
            <p className="mt-2 text-2xl font-bold tabular-nums text-emerald-950 dark:text-emerald-100">
              {rupees(totals.total_est_value_inr)}
            </p>
            <p className="mt-1 text-xs text-emerald-900/75 dark:text-emerald-200/75">
              Valued from BOM RM standard/avg rates
            </p>
          </div>

          <div className="rounded-xl border border-sky-200/80 bg-sky-50/60 p-4 dark:border-sky-900/60 dark:bg-sky-950/30">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-sky-800 dark:text-sky-300">
              <span>Total Stuck WIP Weight</span>
              <Scale className="h-4 w-4 text-sky-600" />
            </div>
            <p className="mt-2 text-2xl font-bold tabular-nums text-sky-950 dark:text-sky-100">
              {fmtNum(totals.total_stuck_kg, 2)} kg
            </p>
            <p className="mt-1 text-xs text-sky-900/75 dark:text-sky-200/75">
              {fmtNum(totals.total_stuck_bamboos, 1)} equiv. bamboos on floor
            </p>
          </div>

          <div className="rounded-xl border border-border bg-background/80 p-4">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              <span>Total Stuck Tubes</span>
              <Package className="h-4 w-4 text-primary" />
            </div>
            <p className="mt-2 text-2xl font-bold tabular-nums text-foreground">
              {fmtNum(totals.total_stuck_pcs)} pcs
            </p>
            <p className="mt-1 text-xs text-muted-foreground">Across all 3 floor stages</p>
          </div>

          <div className="rounded-xl border border-border bg-background/80 p-4">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              <span>Active Job Cards in WIP</span>
              <Factory className="h-4 w-4 text-primary" />
            </div>
            <p className="mt-2 text-2xl font-bold tabular-nums text-foreground">
              {fmtNum(totals.cards_with_wip)}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">Cards with &gt; 0 produced &amp; unboxed</p>
          </div>
        </div>
      </header>

      {wipError ? (
        <div className="rounded-xl border border-rose-300 bg-rose-50 p-4 text-sm text-rose-800">{wipError}</div>
      ) : null}

      {wipLoading && !wip ? (
        <LoadingState label="Calculating stage-by-stage WIP kgs & RM valuation…" />
      ) : (
        <>
          {/* Stage-by-Stage Breakdown */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-foreground">Breakdown by Production Stage</h2>
              {stageFilter !== "ALL" ? (
                <button
                  type="button"
                  onClick={() => setStageFilter("ALL")}
                  className="text-xs font-semibold text-primary hover:underline"
                >
                  Show all stages
                </button>
              ) : null}
            </div>

            {/* Proportional stacked bar */}
            {totals.total_stuck_kg > 0 ? (
              <div className="flex h-3 w-full overflow-hidden rounded-full bg-muted">
                {(wip?.stages || []).map((stg) => {
                  const pct = (stg.weight_kg / totalKgForBar) * 100
                  const meta = STAGE_META[stg.stage_key]
                  if (pct <= 0) return null
                  return (
                    <div
                      key={stg.stage_key}
                      style={{ width: `${pct}%` }}
                      className={cn("h-full transition-all", meta.bar)}
                      title={`${meta.short}: ${fmtNum(stg.weight_kg, 2)} kg (${pct.toFixed(1)}%)`}
                    />
                  )
                })}
              </div>
            ) : null}

            <div className="grid gap-4 md:grid-cols-3">
              {(wip?.stages || []).map((stg) => {
                const meta = STAGE_META[stg.stage_key]
                const Icon = meta.icon
                const share = totals.total_stuck_kg > 0 ? (stg.weight_kg / totals.total_stuck_kg) * 100 : 0
                const selected = stageFilter === stg.stage_key
                return (
                  <button
                    key={stg.stage_key}
                    type="button"
                    onClick={() => setStageFilter(selected ? "ALL" : stg.stage_key)}
                    className={cn(
                      "rounded-2xl border bg-gradient-to-br p-5 text-left transition-all hover:shadow-md",
                      meta.accent,
                      selected && "ring-2 ring-primary ring-offset-2",
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className={cn("grid h-9 w-9 place-items-center rounded-xl", meta.pill)}>
                          <Icon className="h-4 w-4" />
                        </span>
                        <div>
                          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                            {stg.card_count} {stg.card_count === 1 ? "card" : "cards"}
                          </p>
                          <h3 className="text-sm font-bold text-foreground">{meta.title}</h3>
                        </div>
                      </div>
                      <span className="rounded-full bg-background/80 px-2 py-0.5 text-xs font-bold tabular-nums text-foreground">
                        {share.toFixed(0)}%
                      </span>
                    </div>

                    <div className="mt-4 grid grid-cols-3 gap-2 border-t border-border/60 pt-3">
                      <div>
                        <p className="text-[11px] font-medium text-muted-foreground">Weight</p>
                        <p className="text-base font-bold tabular-nums text-foreground">{fmtNum(stg.weight_kg, 2)} kg</p>
                      </div>
                      <div>
                        <p className="text-[11px] font-medium text-muted-foreground">Est. Value</p>
                        <p className="text-base font-bold tabular-nums text-foreground">{rupees(stg.est_value_inr)}</p>
                      </div>
                      <div>
                        <p className="text-[11px] font-medium text-muted-foreground">Stuck Qty</p>
                        <p className="text-base font-bold tabular-nums text-foreground">{fmtNum(stg.pcs)} pcs</p>
                        {stg.stage_key !== "PROCESS_UNBOXED" ? (
                          <p className="text-[11px] text-muted-foreground">{fmtNum(stg.bamboos)} bamboos</p>
                        ) : null}
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>
          </section>

          {/* Valuation Note */}
          {wip && !wip.rm_rates_available ? (
            <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-xs text-amber-900">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              <span>
                No RM standard rates are set yet — ₹ valuation will populate automatically as soon as purchase rates
                or <Link href="/inventory/rm-costing" className="font-semibold underline">RM Costing</Link> rates exist.
              </span>
            </div>
          ) : null}

          {/* Per-Job-Card Breakdown Table */}
          <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-muted/30 px-5 py-3.5">
              <div>
                <h2 className="text-sm font-bold text-foreground">Job-Card Floor WIP Detail</h2>
                <p className="text-xs text-muted-foreground">
                  Showing {filteredCards.length} of {wip?.cards.length || 0} active cards with produced semi-finished stock
                </p>
              </div>
              <div className="relative w-full sm:w-72 print:hidden">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search card, customer, size, colour…"
                  className="h-9 pl-9 text-xs"
                />
              </div>
            </div>

            {filteredCards.length === 0 ? (
              <div className="px-6 py-14 text-center text-sm text-muted-foreground">
                No produced tubes are currently stuck in WIP for this filter. All produced work is either boxed into FG
                or not yet started on Winder.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th className="px-4 py-3">Job Card &amp; Customer</th>
                      <th className="px-3 py-3">Size &amp; Colour</th>
                      <th className="px-3 py-3 text-right">Released (ref)</th>
                      <th className="px-3 py-3 text-right">Winder → Oven</th>
                      <th className="px-3 py-3 text-right">Oven → Process</th>
                      <th className="px-3 py-3 text-right">Process Unboxed</th>
                      <th className="px-3 py-3 text-right">Total Stuck</th>
                      <th className="px-3 py-3 text-right">WIP Weight</th>
                      <th className="px-4 py-3 text-right">Est. Value</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {filteredCards.map((row) => (
                      <tr key={row.job_card_id} className="hover:bg-muted/25">
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-sm font-bold text-foreground">{row.job_card_no}</span>
                            <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-semibold text-muted-foreground">
                              {row.age_days}d
                            </span>
                          </div>
                          <p className="mt-0.5 max-w-[200px] truncate text-muted-foreground">{row.customer_name}</p>
                        </td>
                        <td className="px-3 py-3">
                          <p className="font-medium text-foreground">{row.size_label}</p>
                          <p className="text-[11px] text-muted-foreground">
                            {row.colour || "Plain"} · {row.tube_weight_g > 0 ? `${row.tube_weight_g} g/pc` : "wt n/a"}
                          </p>
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums text-muted-foreground">
                          {fmtNum(row.released_qty)} pcs
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          {row.winder_wip_pcs > 0 ? (
                            <div>
                              <span className="font-semibold text-sky-700 dark:text-sky-300">
                                {fmtNum(row.winder_wip_pcs)} pcs
                              </span>
                              <p className="text-[11px] text-muted-foreground">
                                {fmtNum(row.winder_wip_bamboos)}b · {fmtNum(row.winder_wip_kg, 1)} kg
                              </p>
                            </div>
                          ) : (
                            <span className="text-muted-foreground/50">—</span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          {row.oven_wip_pcs > 0 ? (
                            <div>
                              <span className="font-semibold text-amber-700 dark:text-amber-300">
                                {fmtNum(row.oven_wip_pcs)} pcs
                              </span>
                              <p className="text-[11px] text-muted-foreground">
                                {fmtNum(row.oven_wip_bamboos)}b · {fmtNum(row.oven_wip_kg, 1)} kg
                              </p>
                            </div>
                          ) : (
                            <span className="text-muted-foreground/50">—</span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          {row.process_unboxed_pcs > 0 ? (
                            <div>
                              <span className="font-semibold text-violet-700 dark:text-violet-300">
                                {fmtNum(row.process_unboxed_pcs)} pcs
                              </span>
                              <p className="text-[11px] text-muted-foreground">
                                {fmtNum(row.process_unboxed_kg, 1)} kg
                              </p>
                            </div>
                          ) : (
                            <span className="text-muted-foreground/50">—</span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right font-bold tabular-nums text-foreground">
                          {fmtNum(row.stuck_pcs)} pcs
                        </td>
                        <td className="px-3 py-3 text-right font-bold tabular-nums text-sky-900 dark:text-sky-200">
                          {fmtNum(row.stuck_kg, 2)} kg
                        </td>
                        <td className="px-4 py-3 text-right font-bold tabular-nums text-emerald-800 dark:text-emerald-300">
                          {rupees(row.est_wip_value_inr)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot className="border-t-2 border-border bg-muted/50 font-bold text-foreground">
                    <tr>
                      <td colSpan={6} className="px-4 py-3 text-right uppercase tracking-wide text-muted-foreground">
                        Filtered WIP Total ({filteredCards.length} cards)
                      </td>
                      <td className="px-3 py-3 text-right tabular-nums">
                        {fmtNum(filteredCards.reduce((s, r) => s + r.stuck_pcs, 0))} pcs
                      </td>
                      <td className="px-3 py-3 text-right tabular-nums text-sky-900 dark:text-sky-200">
                        {fmtNum(filteredCards.reduce((s, r) => s + r.stuck_kg, 2), 2)} kg
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums text-emerald-800 dark:text-emerald-300">
                        {rupees(filteredCards.reduce((s, r) => s + r.est_wip_value_inr, 0))}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
