"use client"

import { useMemo, useState } from "react"

import { RoleGate } from "@/components/workspace/role-gate"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import {
  CalendarHeatmap,
  DrillLink,
  KpiRail,
  MiniLadder,
  NoteCallout,
  Panel,
  Pill,
  ReportFilterBar,
  ReportHero,
  FilterField,
  formatNumber,
  formatPct,
} from "@/components/reports/primitives"
import { useAuth } from "@/context/AuthContext"
import { useMachineUtilization, useOperatorProductivity, useProductionReport } from "@/hooks/use-analytics"
import { useDataEntryLag, useDowntime, useShortCloses } from "@/hooks/use-production"
import { usePlantScopeLabel } from "@/hooks/use-plant-scope-label"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"
import { cn } from "@/lib/utils"

export default function OperationsCommandWrapper() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Owner", "Admin"]}>
      <OperationsCommandPage />
    </RoleGate>
  )
}

const STAGE_WORDS: Record<string, string> = { SLITTING: "Slitting", WINDER: "Winding", OVEN: "Oven", PROCESS: "Process", PACKING: "Packing", QC: "QC", DISPATCH: "Dispatch" }
const stageWord = (value: unknown) => STAGE_WORDS[String(value || "").toUpperCase()] || String(value || "Stage").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())
const unitWord = (unit: unknown) => (String(unit || "").toLowerCase() === "bamboo" ? "bamboos" : "pcs")

function OperationsCommandPage() {
  const { activePlant } = useAuth()
  const activePlantLabel = usePlantScopeLabel(activePlant)
  // 30 Nov Stream E: the last 7 days including today, from the production report and the floor log (no owner pack).
  const today = new Date().toISOString().split("T")[0]
  const startDate = new Date(Date.now() - 6 * 24 * 60 * 60 * 1000).toISOString().split("T")[0]
  const plant = activePlant || undefined

  const prodQuery = useProductionReport({ startDate, endDate: today, plant, granularity: "day" })
  const utilQuery = useMachineUtilization({ startDate, endDate: today, plant })
  const operatorsQuery = useOperatorProductivity({ startDate, endDate: today, plant })
  const { data: lag } = useDataEntryLag({ start_date: startDate, end_date: today, threshold_hours: 6 })
  const { data: downtimeRows } = useDowntime({ start_date: startDate, end_date: today })
  const { data: shortCloses } = useShortCloses({ start_date: startDate, end_date: today })

  const production: any = prodQuery.data || {}
  const prodMeta = production.meta
  const prodSum: any = production.summary || {}
  const util: any = utilQuery.data || {}
  const operators: any = operatorsQuery.data || {}
  const prodError = prodQuery.isError ? partErrorReason(prodQuery.error) : null
  const utilError = utilQuery.isError ? partErrorReason(utilQuery.error) : kpiError(util.meta, "machines")
  const operatorsError = operatorsQuery.isError ? partErrorReason(operatorsQuery.error) : kpiError(operators.meta, "rows")
  const prodPartError = (key: string) => prodError || kpiError(prodMeta, key)
  const blockedRows: any[] = Array.isArray(production.blocked_rows) ? production.blocked_rows : []
  const operatorRows: any[] = Array.isArray(operators.rows) ? operators.rows : []
  const operatorSummary = operators.summary || {}
  const adherence = isNum(prodSum.schedule_adherence_percent) ? Number(prodSum.schedule_adherence_percent) : null
  const machineUse = isNum(prodSum.avg_machine_utilization_percent) ? Number(prodSum.avg_machine_utilization_percent) : null

  const machines: any[] = Array.isArray(util.machines) ? util.machines : []
  const dayLabels: string[] = Array.isArray(util.day_labels) ? util.day_labels : ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
  const hourLabels: string[] = Array.isArray(util.hour_labels) ? util.hour_labels : Array.from({ length: 24 }).map((_, i) => `${i.toString().padStart(2, "0")}`)

  // The heat map shows one machine: the one picked, else the busiest (the server sorts by use).
  const [machineKey, setMachineKey] = useState("")
  const shownMachine = machines.find((m) => m.key === machineKey) || machines[0]
  const heatmapValues = useMemo(() => {
    if (!shownMachine?.heatmap) return Array.from({ length: 7 * 24 }).map(() => 0)
    const flat: number[] = []
    for (const row of shownMachine.heatmap) {
      for (const cell of row) flat.push(Number(cell) || 0)
    }
    return flat
  }, [shownMachine])
  const machineName = (m: any) => m?.machine_name || m?.label || m?.machine || "Machine"

  const stagePipeline = Array.isArray(production.stage_pipeline)
    ? production.stage_pipeline.map((row: any) => ({
        label: stageWord(row.stage_type || row.stage),
        value: Number(row.count || 0),
        tone: Number(row.count || 0) > 12 ? "warn" : "ok",
      }))
    : []
  const notes = useMemo(() => {
    const seen = new Set<string>()
    return [...dataNotes(prodMeta), ...dataNotes(util.meta)].filter((note) => (seen.has(note.text) ? false : (seen.add(note.text), true)))
  }, [prodMeta, util.meta])
  const loadingLine = <NoteCallout tone="neutral">Loading…</NoteCallout>

  return (
    <div className="space-y-5 px-6 pb-10 pt-2" data-testid="reports-operations-page">
      <ReportHero
        eyebrow="Operations command"
        title="Operations command"
        description="Plant head and planner view: machine use by hour, open work by stage, schedule adherence, operator output and live blockers."
        accent="cyan"
        chips={[
          { label: isNum(prodSum.active_job_cards) ? `${formatNumber(prodSum.active_job_cards)} active jobs` : "Active jobs: —", tone: "neutral" },
          { label: isNum(prodSum.blocked_jobs) ? `${formatNumber(prodSum.blocked_jobs)} blocked` : "Blocked: —", tone: Number(prodSum.blocked_jobs) ? "critical" : "ok" },
          { label: isNum(util.summary?.machines_tracked) ? `${formatNumber(util.summary.machines_tracked)} machines tracked` : "Machines: —", tone: "neutral" },
        ]}
      />

      <ReportFilterBar>
        <FilterField label="Window">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">Last 7 days</span>
        </FilterField>
        <FilterField label="Plant">
          <span className="rounded-md border border-border bg-muted px-2 py-1 text-sm font-semibold text-muted-foreground">{activePlantLabel}</span>
        </FilterField>
      </ReportFilterBar>

      <KpiRail
        items={[
          { label: "Active jobs", value: isNum(prodSum.active_job_cards) ? formatNumber(prodSum.active_job_cards) : "—", tone: "cyan", detail: "Open job cards on the route", info: kpiInfo("active_job_cards", prodMeta), error: prodPartError("active_job_cards"), loading: prodQuery.isLoading, onRetry: () => void prodQuery.refetch() },
          { label: "Blocked", value: isNum(prodSum.blocked_jobs) ? formatNumber(prodSum.blocked_jobs) : "—", tone: Number(prodSum.blocked_jobs) ? "rose" : "emerald", detail: "On a QC hold or not started", info: kpiInfo("blocked_jobs", prodMeta), error: prodPartError("blocked_jobs"), loading: prodQuery.isLoading, onRetry: () => void prodQuery.refetch() },
          { label: "Adherence", value: adherence === null ? "No finished slots" : formatPct(adherence), tone: adherence === null ? "slate" : adherence >= 92 ? "emerald" : "rose", detail: isNum(prodSum.planned_slots) ? `${formatNumber(prodSum.planned_slots)} planned slots` : "Slots done in their own slot", info: kpiInfo("schedule_adherence_percent", prodMeta), error: prodPartError("schedule_adherence_percent"), loading: prodQuery.isLoading, onRetry: () => void prodQuery.refetch() },
          { label: "Machine use", value: machineUse === null ? "No machines" : formatPct(machineUse), tone: "violet", detail: isNum(prodSum.run_hours) && isNum(prodSum.available_hours) ? `${formatNumber(prodSum.run_hours, 1)} h run of ${formatNumber(prodSum.available_hours)} h` : "Run h ÷ available h", info: kpiInfo("avg_machine_utilization_percent", prodMeta), error: prodPartError("avg_machine_utilization_percent"), loading: prodQuery.isLoading, onRetry: () => void prodQuery.refetch() },
          { label: "Machines tracked", value: isNum(util.summary?.machines_tracked) ? formatNumber(util.summary.machines_tracked) : "—", tone: "slate", detail: isNum(util.summary?.untimed_runs) && util.summary.untimed_runs ? `${formatNumber(util.summary.untimed_runs)} runs with no times` : "Active machines", info: kpiInfo("machines_tracked", util.meta), error: utilError, loading: utilQuery.isLoading, onRetry: () => void utilQuery.refetch() },
          { label: "Operators", value: isNum(operatorSummary.operators) ? formatNumber(operatorSummary.operators) : "—", tone: "amber", detail: isNum(operatorSummary.runs) ? `${formatNumber(operatorSummary.runs)} runs logged` : "Logged floor runs", info: kpiInfo("operator_count", operators.meta), error: operatorsError, loading: operatorsQuery.isLoading, onRetry: () => void operatorsQuery.refetch() },
        ]}
      />
      <DataLine notes={notes} className="-mt-2" />

      <Panel
        eyebrow="Machine use by hour (7 × 24)"
        title={shownMachine ? `${machineName(shownMachine)} · run hours by hour of the week` : "Machine use by hour"}
        description="Darker = more run hours logged in that hour. Machine use = run hours ÷ available shift hours (24 h a day)."
        actions={machines.length > 1 ? (
          <label className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
            Machine
            <select
              aria-label="Machine shown in the heat map"
              value={shownMachine?.key || ""}
              onChange={(event) => setMachineKey(event.target.value)}
              className="h-11 max-w-[16rem] rounded-lg border border-input bg-card px-2 text-[13px] text-foreground sm:h-9"
            >
              {machines.map((m) => (
                <option key={m.key} value={m.key}>{machineName(m)} · {isNum(m.use_percent) ? formatPct(m.use_percent) : "—"}</option>
              ))}
            </select>
          </label>
        ) : undefined}
      >
        {utilQuery.isLoading ? loadingLine : utilError ? (
          <PartError reason={utilError ?? undefined} onRetry={() => void utilQuery.refetch()} />
        ) : shownMachine ? (
          <>
            <p className="mb-2 text-[12.5px] text-muted-foreground">
              Use <span className="font-semibold text-foreground">{isNum(shownMachine.use_percent) ? formatPct(shownMachine.use_percent) : "—"}</span> · {formatNumber(Number(shownMachine.total_hours || 0), 1)} h run of {formatNumber(Number(shownMachine.available_hours || 0))} h · {formatNumber(Number(shownMachine.runs || 0))} runs
              {Number(shownMachine.untimed_runs || 0) ? ` · ${formatNumber(shownMachine.untimed_runs)} with no times` : ""}
            </p>
            <CalendarHeatmap rows={7} cols={24} values={heatmapValues} rowLabels={dayLabels} colLabels={hourLabels} unit=" h" />
          </>
        ) : (
          <NoteCallout tone="neutral">No active machines for this plant.</NoteCallout>
        )}
        {!utilError && machines.length > 1 ? (
          <div className="mt-4 grid gap-2 text-xs md:grid-cols-2 xl:grid-cols-3">
            {machines.map((m) => (
              <button
                key={m.key}
                type="button"
                aria-pressed={m.key === shownMachine?.key}
                onClick={() => setMachineKey(m.key)}
                className={cn("min-h-11 rounded-xl border px-3 py-2 text-left transition-colors hover:border-primary/40", m.key === shownMachine?.key ? "border-primary/50 bg-primary/[.06]" : "border-border bg-muted")}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate font-semibold text-foreground">{machineName(m)}</span>
                  <span className="shrink-0 font-semibold tabular-nums text-foreground">{isNum(m.use_percent) ? formatPct(m.use_percent) : "—"}</span>
                </span>
                <span className="mt-1 block text-muted-foreground">{formatNumber(Number(m.total_hours || 0), 1)} h run of {formatNumber(Number(m.available_hours || 0))} h · {stageWord(m.stage)}</span>
              </button>
            ))}
          </div>
        ) : null}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <Panel eyebrow="Stage queue" title="Open work by stage" description="Open job cards at each stage. A rising queue needs the planner.">
          {prodQuery.isLoading ? loadingLine : prodPartError("active_job_cards") ? (
            <PartError reason={prodPartError("active_job_cards") || undefined} onRetry={() => void prodQuery.refetch()} />
          ) : stagePipeline.length ? (
            <MiniLadder rows={stagePipeline} formatter={(v) => `${formatNumber(v)} cards`} />
          ) : (
            <NoteCallout tone="neutral">No open job cards.</NoteCallout>
          )}
        </Panel>
        <Panel eyebrow="Adherence" title="Schedule adherence" description="Planned machine slots done in their own slot, out of the finished ones.">
          {prodQuery.isLoading ? loadingLine : prodPartError("schedule_adherence_percent") ? (
            <PartError reason={prodPartError("schedule_adherence_percent") || undefined} onRetry={() => void prodQuery.refetch()} />
          ) : (
            <div className="text-center">
              <p className="text-5xl font-extrabold text-foreground">{adherence === null ? "—" : formatPct(adherence)}</p>
              <p className="mt-1 text-sm text-muted-foreground">
                {adherence === null ? "No planned slot finished in this window." : `Target ≥ 92% · ${formatNumber(Number(prodSum.planned_slots || 0))} planned slots`}
              </p>
              <DrillLink href="/reports/planning">Planning performance</DrillLink>
            </div>
          )}
        </Panel>
      </div>

      <Panel
        eyebrow="Operators"
        title="Operator output (window)"
        description={isNum(operatorSummary.runs) ? `${formatNumber(operatorSummary.runs)} runs · ${formatNumber(Number(operatorSummary.rejected || 0))} rejected. Winding and Oven count bamboos, other stages pcs.` : "Runs, good and rejected output per operator and stage."}
      >
        {operatorsQuery.isLoading ? loadingLine : operatorsError ? (
          <PartError reason={operatorsError ?? undefined} onRetry={() => void operatorsQuery.refetch()} />
        ) : operatorRows.length ? (
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                <th className="py-2 pr-3">Operator</th>
                <th className="py-2 pr-3">Stage</th>
                <th className="py-2 pr-3 text-right">Runs</th>
                <th className="py-2 pr-3 text-right">Good</th>
                <th className="py-2 pr-3 text-right">Rejected</th>
                <th className="py-2 pr-3 text-right">Reject %</th>
                <th className="py-2 pr-3 text-right">Hours</th>
                <th className="py-2 pr-3 text-right">Cards</th>
                <th className="py-2 pr-3" />
              </tr>
            </thead>
            <tbody>
              {operatorRows.map((o) => (
                <tr key={`${o.operator_key}-${o.stage || o.stage_label}`} className="border-b border-border">
                  <td className="py-2 pr-3 font-medium text-foreground">{o.operator || "Not recorded"}</td>
                  <td className="py-2 pr-3 text-muted-foreground">{o.stage_label || stageWord(o.stage)}</td>
                  <td className="py-2 pr-3 text-right">{formatNumber(Number(o.runs || 0))}</td>
                  <td className="py-2 pr-3 text-right font-bold">{formatNumber(Number(o.good || 0))} <span className="font-normal text-muted-foreground">{unitWord(o.unit)}</span></td>
                  <td className="py-2 pr-3 text-right">{formatNumber(Number(o.rejected || 0))}</td>
                  <td className="py-2 pr-3 text-right">
                    {isNum(o.reject_pct) ? <Pill tone={o.reject_pct > 5 ? "critical" : o.reject_pct > 2 ? "warn" : "ok"}>{formatPct(o.reject_pct)}</Pill> : <span className="text-muted-foreground">—</span>}
                  </td>
                  <td className="py-2 pr-3 text-right">{isNum(o.hours) ? `${formatNumber(o.hours, 1)} h` : <span className="text-muted-foreground" title="No run had a start and end time">—</span>}</td>
                  <td className="py-2 pr-3 text-right">{formatNumber(Number(o.cards || 0))}</td>
                  <td className="py-2 pr-3"><DrillLink href={`/production/job-cards?operator=${encodeURIComponent(o.operator || "")}`}>Detail</DrillLink></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        ) : (
          <NoteCallout tone="neutral">No floor runs with an operator in this window.</NoteCallout>
        )}
      </Panel>

      <Panel eyebrow="Live blockers" title={prodQuery.isLoading || prodPartError("blocked_jobs") ? "Live blockers" : `${blockedRows.length} active blockers`} description="Cards on a QC hold, or whose current stage is planned but not started.">
        {prodQuery.isLoading ? loadingLine : prodPartError("blocked_jobs") ? (
          <PartError reason={prodPartError("blocked_jobs") || undefined} onRetry={() => void prodQuery.refetch()} />
        ) : blockedRows.length ? (
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                <th className="py-2 pr-3">Job card</th>
                <th className="py-2 pr-3">Customer</th>
                <th className="py-2 pr-3">Stage</th>
                <th className="py-2 pr-3">Reason</th>
                <th className="py-2 pr-3" />
              </tr>
            </thead>
            <tbody>
              {blockedRows.slice(0, 12).map((row: any, i: number) => (
                <tr key={row.job_card_id || i} className="border-b border-border">
                  <td className="py-2 pr-3 font-mono text-xs">{row.job_card_no || "—"}</td>
                  <td className="py-2 pr-3">{row.customer_name || "—"}</td>
                  <td className="py-2 pr-3">{stageWord(row.current_stage || row.stage)}</td>
                  <td className="py-2 pr-3 text-signal-rose-ink">{row.reason || row.blocker_reason || "Waiting"}</td>
                  <td className="py-2 pr-3">{row.job_card_id ? <DrillLink href={`/production/job-cards/${row.job_card_id}`}>Open</DrillLink> : null}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        ) : (
          <NoteCallout tone="ok">Nothing blocked right now.</NoteCallout>
        )}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          eyebrow="Data-entry lag"
          title="How late is stage-output entry?"
          description="Lag = when the output was entered minus when the stage actually ended. Median and p90 over the window, and how many rows were more than 6 h late."
        >
          {(lag as any)?.summary?.sample_size > 0 ? (
            <>
              <div className="grid grid-cols-3 gap-2 mb-3">
                <div className="rounded-lg border border-border bg-muted px-3 py-2">
                  <div className="text-[11.5px] font-semibold text-muted-foreground">Median</div>
                  <div className="text-lg font-bold">{Math.round(Number((lag as any).summary.median_minutes || 0))} min</div>
                </div>
                <div className={`rounded-lg border px-3 py-2 ${Number((lag as any).summary.p90_minutes || 0) > 360 ? "border-signal-amber-line bg-signal-amber-soft" : "border-border bg-muted"}`}>
                  <div className="text-[11.5px] font-semibold text-muted-foreground">p90</div>
                  <div className="text-lg font-bold">{Math.round(Number((lag as any).summary.p90_minutes || 0))} min</div>
                </div>
                <div className={`rounded-lg border px-3 py-2 ${Number((lag as any).summary.late_count || 0) ? "border-signal-rose-line bg-signal-rose-soft" : "border-signal-emerald-line bg-signal-emerald-soft"}`}>
                  <div className="text-[11.5px] font-semibold text-muted-foreground">&gt; 6h late</div>
                  <div className="text-lg font-bold">{(lag as any).summary.late_count} / {(lag as any).summary.sample_size}</div>
                </div>
              </div>
              <div className="overflow-x-auto"><table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                    <th className="py-2 pr-3">Job card</th>
                    <th className="py-2 pr-3">Stage</th>
                    <th className="py-2 pr-3">Actual end</th>
                    <th className="py-2 pr-3">Entered at</th>
                    <th className="py-2 pr-3 text-right">Lag</th>
                  </tr>
                </thead>
                <tbody>
                  {((lag as any).laggard_rows || []).slice(0, 8).map((r: any, i: number) => (
                    <tr key={i} className="border-b border-border">
                      <td className="py-2 pr-3 font-mono text-xs">{r.job_card_id ? <DrillLink href={`/production/job-cards/${r.job_card_id}`}>{r.job_card_no || "Job card"}</DrillLink> : "—"}</td>
                      <td className="py-2 pr-3 text-xs">{stageWord(r.stage_type)}</td>
                      <td className="py-2 pr-3 text-xs">{r.actual_end ? new Date(r.actual_end).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—"}</td>
                      <td className="py-2 pr-3 text-xs">{r.entered_at ? new Date(r.entered_at).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—"}</td>
                      <td className={`py-2 pr-3 text-right font-bold ${Number(r.lag_minutes) > 360 ? "text-signal-rose-ink" : Number(r.lag_minutes) > 60 ? "text-signal-amber-ink" : "text-muted-foreground"}`}>
                        {Math.round(Number(r.lag_minutes || 0))} min
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            </>
          ) : (
            <NoteCallout tone="neutral">No stage entries with both an end time and an entry time yet.</NoteCallout>
          )}
        </Panel>

        <Panel
          eyebrow="Short-close + downtime"
          title="Where the planned qty went"
          description="Job-card short-close events + machine downtime events in this window. Drives the OEE Availability denominator."
        >
          <div className="space-y-3">
            <div>
              <p className="text-[12px] font-semibold text-muted-foreground mb-1">Short-closes ({Array.isArray(shortCloses) ? shortCloses.length : 0})</p>
              {Array.isArray(shortCloses) && shortCloses.length > 0 ? (
                <div className="overflow-x-auto"><table className="w-full text-xs">
                  <thead><tr className="text-[10px] font-bold uppercase text-muted-foreground border-b border-border">
                    <th className="text-left py-1">Job card</th><th className="text-right py-1">Gap</th><th className="text-left py-1 pl-2">Reason</th><th className="text-left py-1 pl-2">Decision</th>
                  </tr></thead>
                  <tbody>
                    {shortCloses.slice(0, 8).map((s: any) => (
                      <tr key={s.id} className="border-b border-border">
                        <td className="font-mono">{String(s.job_card_id || "").slice(0, 8)}</td>
                        <td className="text-right font-bold text-signal-rose-ink">{Math.round(Number(s.gap_qty || 0))}</td>
                        <td className={s.reason_label ? "pl-2" : "pl-2 font-mono"} title={s.reason_code}>{s.reason_label || s.reason_code}</td>
                        <td className="pl-2"><Pill tone={s.decision === "CARRY_FORWARD" ? "ok" : s.decision === "SHORT_CLOSE_SO" ? "warn" : "neutral"}>{s.decision?.replace("_", " ")}</Pill></td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              ) : (
                <span className="text-[11px] text-muted-foreground">No short-close events.</span>
              )}
            </div>

            <div>
              <p className="text-[12px] font-semibold text-muted-foreground mb-1">Downtime ({Array.isArray(downtimeRows) ? downtimeRows.length : 0})</p>
              {Array.isArray(downtimeRows) && downtimeRows.length > 0 ? (
                <div className="overflow-x-auto"><table className="w-full text-xs">
                  <thead><tr className="text-[10px] font-bold uppercase text-muted-foreground border-b border-border">
                    <th className="text-left py-1">Machine</th><th className="text-left py-1 pl-2">Reason</th><th className="text-right py-1">Minutes</th><th className="text-left py-1 pl-2">Type</th>
                  </tr></thead>
                  <tbody>
                    {downtimeRows.slice(0, 8).map((d: any) => (
                      <tr key={d.id} className="border-b border-border">
                        <td className="font-mono">{d.machine_code || String(d.machine_id || "").slice(0, 8)}</td>
                        <td className={d.reason_label ? "pl-2" : "pl-2 font-mono"} title={d.reason_code}>{d.reason_label || d.reason_code}</td>
                        <td className="text-right font-bold">{Math.round(Number(d.duration_minutes || 0))} m</td>
                        <td className="pl-2"><Pill tone={d.is_planned ? "ok" : "warn"}>{d.is_planned ? "PLANNED" : "UNPLANNED"}</Pill></td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              ) : (
                <span className="text-[11px] text-muted-foreground">No downtime logged.</span>
              )}
            </div>

            <div className="pt-2 border-t border-border">
              <DrillLink href="/operations/control">Open Operations Control →</DrillLink>
            </div>
          </div>
        </Panel>
      </div>
    </div>
  )
}
