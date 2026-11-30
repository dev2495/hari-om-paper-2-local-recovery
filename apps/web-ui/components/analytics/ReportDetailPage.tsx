"use client"

import { useMemo, useState } from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { Area, AreaChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Boxes,
  CheckCircle2,
  Clock3,
  Download,
  Factory,
  Gauge,
  PackageCheck,
  Printer,
  Search,
  ShieldAlert,
  Truck,
  type LucideIcon,
} from "lucide-react"

import { ChartEmptyState, ChartTooltip } from "@/components/erp/charts"
import { formatCompactCurrency, formatCompactNumber, formatPercent } from "@/components/erp/premium-dashboard"
import { MetricCard, MetricRail, Panel, type MetricTone } from "@/components/erp/shell"
import { Donut, type DonutSlice } from "@/components/erp/viz"
import { DataLine, PartError, partErrorReason } from "@/components/reports/kpi-info"
import { PageHeader } from "@/components/workspace/page-header"
import { useAuth } from "@/context/AuthContext"
import { analyticsApi } from "@/lib/api"
import { dataNotes, isNum, kpiError, kpiInfo } from "@/lib/kpi-info-texts"
import { displayPlantScope } from "@/lib/plant-scope"
import { cn } from "@/lib/utils"

type ReportType = "production" | "sales" | "inventory" | "quality" | "dispatch" | "plants" | "exceptions"

const isoDay = (offsetDays = 0) => new Date(Date.now() - offsetDays * 86_400_000).toISOString().slice(0, 10)
const ACRONYMS = new Set(["qc", "fg", "rm", "wip", "otif", "po", "so", "grn", "id", "kg"])
const formatLabel = (value: string) => {
  const words = value.replace(/_/g, " ").trim().split(/\s+/)
  return words.map((word, index) => (ACRONYMS.has(word.toLowerCase()) ? word.toUpperCase() : index === 0 ? word.charAt(0).toUpperCase() + word.slice(1).toLowerCase() : word.toLowerCase())).join(" ")
}
const formatCell = (value: unknown) => {
  if (value === null || value === undefined || value === "") return "—"
  if (typeof value === "number") return value.toLocaleString("en-IN", { maximumFractionDigits: 2 })
  if (typeof value === "boolean") return value ? "Yes" : "No"
  if (typeof value === "object") return "—"
  // Dates in Indian form: "28 Oct 2026", and "28 Oct 2026, 5:50 pm" when a time is stored.
  const text = String(value)
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    const day = new Date(`${text}T00:00:00`)
    if (!Number.isNaN(day.getTime())) return day.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })
  }
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(text)) {
    const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`)
    if (!Number.isNaN(at.getTime())) return `${at.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })}, ${at.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: "Asia/Kolkata" })}`
  }
  return text.replaceAll("_", " ")
}
const PALETTE = ["hsl(var(--chart-1))", "hsl(var(--chart-2))", "hsl(var(--chart-3))", "hsl(var(--chart-6))", "hsl(var(--chart-7))", "hsl(var(--chart-5))", "hsl(var(--chart-8))", "hsl(var(--chart-4))"]

const REPORT_META: Record<ReportType, { title: string; eyebrow: string; description: string }> = {
  production: { title: "Production performance", eyebrow: "Floor execution", description: "Stage output over time, machine use, planner adherence and the cards that are held at a gate." },
  sales: { title: "Sales and release health", eyebrow: "Commercial demand", description: "Backlog, closed orders, delayed demand, OTIF and release-to-dispatch lead time." },
  inventory: { title: "Inventory health", eyebrow: "Stock and risk", description: "Stock value in ₹ by material type, items with no cost, low stock by reorder level, paper on hold and waiting for QC." },
  quality: { title: "Quality and rejections", eyebrow: "QC intelligence", description: "Inspection pass rate, failures by stage and the holds that are stopping material." },
  dispatch: { title: "Dispatch readiness", eyebrow: "FG to gate", description: "Dispatched quantity over time, jobs ready at the gate and sealed dispatches." },
  plants: { title: "Plant comparison", eyebrow: "Owner view", description: "Job cards, inventory value, blocked stock, dispatch-ready work and delays per plant." },
  exceptions: { title: "Exceptions", eyebrow: "Action queue", description: "Everything that needs a person: delayed orders, blocked jobs, stock risk and active QC holds." },
}

/** Each report's row sets, shown as tabs over one table. */
const ROW_SETS: Record<ReportType, Array<{ key: string; label: string; pick: (data: any) => any[] }>> = {
  production: [
    { key: "blocked", label: "Held at a gate", pick: (data) => data?.blocked_rows || [] },
    { key: "machines", label: "Machine use", pick: (data) => data?.machine_utilization || [] },
    { key: "pipeline", label: "Stage pipeline", pick: (data) => data?.stage_pipeline || [] },
  ],
  sales: [{ key: "delayed", label: "Delayed orders", pick: (data) => data?.delayed_rows || [] }],
  inventory: [
    { key: "low", label: "Low stock", pick: (data) => data?.risk_items?.low_stock || [] },
    { key: "value", label: "Value by type", pick: (data) => data?.value_by_type || data?.summary?.value_by_type || [] },
    { key: "nocost", label: "No cost", pick: (data) => data?.no_cost_items || [] },
    { key: "locations", label: "Racks", pick: (data) => data?.locations || [] },
  ],
  quality: [
    { key: "holds", label: "Active holds", pick: (data) => data?.hold_rows || [] },
    { key: "fails", label: "Failures by stage", pick: (data) => data?.fail_by_stage || [] },
  ],
  dispatch: [{ key: "ready", label: "Ready at the gate", pick: (data) => data?.ready_jobs || [] }],
  plants: [{ key: "plants", label: "Plants", pick: (data) => data?.rows || [] }],
  exceptions: [
    { key: "delayed", label: "Delayed orders", pick: (data) => data?.delayed_orders || [] },
    { key: "blocked", label: "Blocked jobs", pick: (data) => data?.blocked_jobs || [] },
    { key: "unscheduled", label: "Floor entries to review", pick: (data) => data?.unscheduled_entries || [] },
    { key: "holds", label: "QC holds", pick: (data) => data?.active_holds || [] },
    { key: "low", label: "Low stock", pick: (data) => data?.low_stock || [] },
  ],
}

async function fetchReport(type: ReportType, params: any) {
  if (type === "production") return (await analyticsApi.getProductionReport(params)).data
  if (type === "sales") return (await analyticsApi.getSalesReport(params)).data
  if (type === "inventory") return (await analyticsApi.getInventoryHealthReport(params)).data
  if (type === "quality") return (await analyticsApi.getQualityReport(params)).data
  if (type === "dispatch") return (await analyticsApi.getDispatchReport(params)).data
  if (type === "plants") return (await analyticsApi.getPlantCompareReport(params)).data
  return (await analyticsApi.getExceptionReport(params)).data
}

/** The KPI tiles of each report, in order (30 Nov Stream E). Lists and flags in the summary are never tiles. */
const TILE_KEYS: Partial<Record<ReportType, string[]>> = {
  production: ["active_job_cards", "blocked_jobs", "schedule_adherence_percent", "avg_machine_utilization_percent", "packed_qty", "runs", "run_hours", "untimed_runs"],
  sales: ["backlog_orders", "closed_orders", "otif_percent", "order_to_dispatch_days", "release_to_dispatch_days", "delayed_orders", "dispatch_qty", "orders_created"],
  inventory: ["total_value", "no_cost_count", "low_stock_count", "usable_kg", "qc_hold_qty", "blocked_qty", "paper_kg", "dispatch_ready_job_count"],
  quality: ["checked", "passed", "failed", "pass_rate", "pending_or_record_only", "active_holds"],
  dispatch: ["dispatch_qty", "closed_orders", "ready_job_count", "sealed_dispatches"],
  exceptions: ["delayed_orders", "low_stock_items", "blocked_jobs", "active_qc_holds", "floor_entries_to_review"],
}
const TILE_LABELS: Record<string, string> = {
  active_job_cards: "Open job cards",
  blocked_jobs: "Blocked jobs",
  schedule_adherence_percent: "Schedule adherence",
  avg_machine_utilization_percent: "Machine use",
  packed_qty: "Packed",
  runs: "Floor runs",
  run_hours: "Run hours",
  untimed_runs: "Runs with no times",
  backlog_orders: "Backlog orders",
  closed_orders: "Closed orders",
  otif_percent: "On time, in full",
  order_to_dispatch_days: "Order → last dispatch",
  release_to_dispatch_days: "Release → last dispatch",
  delayed_orders: "Delayed orders",
  dispatch_qty: "Dispatched",
  orders_created: "Orders created",
  total_value: "Stock value",
  no_cost_count: "Items with no cost",
  low_stock_count: "Low stock",
  usable_kg: "Usable paper",
  qc_hold_qty: "Waiting for QC",
  blocked_qty: "Paper on hold",
  paper_kg: "Paper on hand",
  dispatch_ready_job_count: "Ready to dispatch",
  checked: "Inspections",
  passed: "Passed",
  failed: "Failed",
  pass_rate: "Pass rate",
  pending_or_record_only: "Pending or record only",
  active_holds: "Active QC holds",
  ready_job_count: "Ready at the gate",
  sealed_dispatches: "Challans sealed",
  low_stock_items: "Low stock",
  active_qc_holds: "Active QC holds",
  floor_entries_to_review: "Floor entries to review",
}
/** Summary keys whose failure the server reports under another part key. */
const PART_ALIAS: Record<string, string> = {
  run_hours: "avg_machine_utilization_percent",
  available_hours: "avg_machine_utilization_percent",
  runs: "series",
  untimed_runs: "series",
  planned_slots: "schedule_adherence_percent",
  passed: "checked",
  pending_or_record_only: "checked",
  measured: "checked",
  compliance_percent: "pass_rate",
}
/** A null that is not a failure: what the tile says instead. */
const EMPTY_WORDS: Record<string, string> = {
  otif_percent: "No closures",
  order_to_dispatch_days: "No closures",
  release_to_dispatch_days: "No closures",
  order_to_release_days: "No closures",
  schedule_adherence_percent: "No finished slots",
  avg_machine_utilization_percent: "No machines",
  pass_rate: "No pass or fail",
  compliance_percent: "No pass or fail",
}
const KG_KEYS = new Set(["qc_hold_qty", "blocked_qty"])
const money = (value: number) => `₹${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

function tileError(meta: any, key: string) {
  return kpiError(meta, key) || (PART_ALIAS[key] ? kpiError(meta, PART_ALIAS[key]) : null)
}

function metricFor(key: string, value: unknown): { value: string; tone: MetricTone; icon: LucideIcon; progress?: number } {
  const k = key.toLowerCase()
  if (!isNum(value)) return { value: EMPTY_WORDS[k] || "—", tone: "slate", icon: Activity }
  const n = value
  if (k.includes("percent") || k.includes("otif") || k.endsWith("_rate")) {
    const good = n >= 90
    return { value: formatPercent(n), tone: good ? "emerald" : n >= 70 ? "amber" : "rose", icon: Gauge, progress: Math.min(100, n) }
  }
  if (k === "total_value" || k.endsWith("_value") || k.endsWith("_cost")) return { value: formatCompactCurrency(n), tone: "blue", icon: Boxes }
  if (k.endsWith("_kg") || KG_KEYS.has(k)) return { value: `${formatCompactNumber(n, n % 1 ? 1 : 0)} kg`, tone: k.includes("blocked") || k.includes("hold") ? (n > 0 ? "amber" : "emerald") : "teal", icon: Boxes }
  if (k.endsWith("_hours")) return { value: `${formatCompactNumber(n, 1)} h`, tone: "violet", icon: Clock3 }
  if (k.includes("days")) return { value: `${n.toLocaleString("en-IN", { maximumFractionDigits: 1 })} d`, tone: "violet", icon: Clock3 }
  if (k.endsWith("_qty")) return { value: `${formatCompactNumber(n)} pcs`, tone: "teal", icon: Truck }
  if (k.includes("no_cost") || k.includes("untimed")) return { value: formatCompactNumber(n), tone: n > 0 ? "amber" : "emerald", icon: n > 0 ? AlertTriangle : CheckCircle2 }
  if (k.includes("blocked") || k.includes("delay") || k.includes("hold") || k.includes("failed")) return { value: formatCompactNumber(n), tone: n > 0 ? "rose" : "emerald", icon: n > 0 ? ShieldAlert : CheckCircle2 }
  if (k.includes("low_stock")) return { value: formatCompactNumber(n), tone: n > 0 ? "amber" : "emerald", icon: AlertTriangle }
  if (k.includes("dispatch") || k.includes("sealed")) return { value: formatCompactNumber(n, n % 1 ? 1 : 0), tone: "teal", icon: Truck }
  if (k.includes("ready") || k.includes("passed") || k.includes("closed")) return { value: formatCompactNumber(n), tone: "emerald", icon: PackageCheck }
  if (k.includes("job") || k.includes("card")) return { value: formatCompactNumber(n), tone: "cyan", icon: Factory }
  return { value: formatCompactNumber(n, n % 1 ? 1 : 0), tone: "slate", icon: Activity }
}

/** Series keys shown per report, with units: Winding and Oven count bamboos, the other stages pieces (never added). */
const SERIES_KEYS: Partial<Record<ReportType, Record<string, string>>> = {
  production: { slitting_qty: "Slitting (pcs)", winder_qty: "Winding (bamboos)", oven_qty: "Oven (bamboos)", process_qty: "Process (pcs)", packing_qty: "Packing (pcs)" },
  sales: { orders_created: "Orders created", orders_closed: "Orders closed", dispatch_qty: "Dispatched (pcs)" },
  quality: { checked: "Checked", passed: "Passed", failed: "Failed", pending: "Pending" },
  dispatch: { orders_closed: "Orders closed", dispatch_qty: "Dispatched (pcs)" },
}

/** Series from the report service → chart rows with only numeric keys that actually carry data. */
function toChart(type: ReportType, data: any) {
  const source: any[] = Array.isArray(data?.series) ? data.series : []
  const named = SERIES_KEYS[type]
  const rows = source.map((row) => {
    const result: Record<string, any> = { bucket: String(row.bucket || row.date || row.label || "—").slice(5) || "—" }
    for (const [key, value] of Object.entries(row)) {
      if (["bucket", "date", "label"].includes(key)) continue
      if (named && !named[key]) continue
      if (Number.isFinite(Number(value))) result[named?.[key] || formatLabel(key.replace(/_qty$/, ""))] = Number(value)
    }
    return result
  })
  const keys = Array.from(new Set(rows.flatMap((row) => Object.keys(row)))).filter((key) => key !== "bucket" && rows.some((row) => Number(row[key] || 0) !== 0))
  return { rows, keys: keys.slice(0, 5) }
}

function breakdown(type: ReportType, data: any, chart: { rows: any[]; keys: string[] }): { title: string; slices: DonutSlice[]; center: string } {
  if (type === "production") {
    const pipeline: any[] = data?.stage_pipeline || []
    return { title: "Open cards by stage", center: "Open cards", slices: pipeline.map((row, i) => ({ label: formatLabel(String(row.stage_type || "—").toLowerCase()), value: Number(row.count || 0), color: PALETTE[i % PALETTE.length], href: `/production/job-cards?stage=${row.stage_type}` })) }
  }
  if (type === "quality") {
    const fails: any[] = data?.fail_by_stage || []
    const s = data?.summary || {}
    return fails.length
      ? { title: "Failures by stage", center: "Failed", slices: fails.map((row, i) => ({ label: formatLabel(String(row.stage_type || "—").toLowerCase()), value: Number(row.count || 0), color: PALETTE[(i + 4) % PALETTE.length] })) }
      : { title: "Inspection outcome", center: "Checked", slices: [{ label: "Passed", value: Number(s.passed || 0), color: "hsl(var(--chart-7))" }, { label: "Failed", value: Number(s.failed || 0), color: "hsl(var(--chart-5))" }] }
  }
  if (type === "inventory") {
    const byType: any[] = data?.value_by_type || data?.summary?.value_by_type || []
    return { title: "Stock value by material type", center: "Value", slices: byType.map((row, i) => ({ label: String(row.label || row.type || "Other"), value: Number(row.value_inr || 0), color: PALETTE[i % PALETTE.length] })) }
  }
  if (type === "plants") {
    const rows: any[] = data?.rows || []
    return { title: "Stock value by plant", center: "Value", slices: rows.filter((row) => isNum(row.inventory_value)).map((row, i) => ({ label: String(row.plant_name || row.plant_code || "—"), value: Number(row.inventory_value), color: PALETTE[i % PALETTE.length] })) }
  }
  if (type === "dispatch") {
    const s = data?.summary || {}
    const ready = Number(s.ready_job_count || 0)
    const sealed = Number(s.sealed_dispatches || 0)
    // Sealed counts challans in the period, ready counts cards not yet fully shipped: shown side by side, never subtracted.
    return { title: "Gate this period", center: "Cards & challans", slices: [{ label: "Challans sealed", value: sealed, color: "hsl(var(--chart-7))" }, { label: "Cards ready, not shipped", value: ready, color: "hsl(var(--chart-6))" }] }
  }
  if (type === "exceptions") {
    const s = data?.summary || {}
    return {
      title: "Where the exceptions are",
      center: "Open items",
      slices: [
        { label: "Delayed orders", value: Number(s.delayed_orders || 0), color: "hsl(var(--chart-5))", href: "/sales-orders?due=overdue" },
        { label: "Blocked jobs", value: Number(s.blocked_jobs || 0), color: "hsl(var(--chart-6))", href: "/production/job-cards" },
        { label: "Floor entries to review", value: Number(s.floor_entries_to_review || 0), color: "hsl(var(--chart-4))", href: "/production/job-cards" },
        { label: "QC holds", value: Number(s.active_qc_holds || 0), color: "hsl(var(--chart-3))", href: "/quality" },
        { label: "Low stock", value: Number(s.low_stock_items || 0), color: "hsl(var(--chart-2))", href: "/inventory/stock-alerts" },
      ],
    }
  }
  const totals = chart.keys.map((key, i) => ({ label: key, value: chart.rows.reduce((sum, row) => sum + Number(row[key] || 0), 0), color: PALETTE[i % PALETTE.length] }))
  return { title: "Period mix", center: "Total", slices: totals }
}

function rowHref(row: any) {
  if (row?.job_card_id) return `/production/job-cards/${row.job_card_id}`
  if (row?.order_id) return `/sales-orders/${row.order_id}`
  if (row?.sales_order_id) return `/sales-orders/${row.sales_order_id}`
  return null
}

function downloadCsv(filename: string, columns: string[], rows: any[]) {
  const escape = (value: unknown) => {
    const text = value === null || value === undefined ? "" : typeof value === "object" ? "" : String(value)
    return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
  }
  const csv = [columns.map(formatLabel).join(","), ...rows.map((row) => columns.map((column) => escape(row[column])).join(","))].join("\n")
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }))
  const link = document.createElement("a")
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

const RANGES = [
  { label: "7d", days: 6 },
  { label: "30d", days: 29 },
  { label: "90d", days: 89 },
]

/** Which part a report's mix chart depends on (its failure is shown on the chart). */
const MIX_PART: Partial<Record<ReportType, string>> = { production: "active_job_cards", inventory: "total_value", plants: "inventory_value", quality: "failed", dispatch: "ready_job_count", exceptions: "delayed_orders" }
/** Plant comparison: one row per plant, every figure in its own column. */
const PLANT_COLUMNS = ["plant_name", "job_cards", "blocked_jobs", "inventory_value", "no_cost_count", "low_stock", "blocked_qty", "qc_pending_kg", "ready_job_count", "delayed_orders", "otif_percent", "dispatch_qty"]
const COLUMN_LABELS: Record<string, string> = {
  plant_id: "Plant",
  plant_name: "Plant",
  inventory_value: "Stock value",
  no_cost_count: "No cost",
  blocked_qty: "On hold",
  qc_pending_kg: "Waiting for QC",
  ready_job_count: "Ready to dispatch",
  otif_percent: "OTIF",
  utilization_percent: "Machine use",
  value_inr: "Value",
  usable_qty: "Usable",
}
const columnLabel = (column: string) => COLUMN_LABELS[column] || formatLabel(column)

function cellText(column: string, value: unknown, plantNames: Map<string, string>, failedWord: string) {
  if (column === "plant_id" || column === "plant") return plantNames.get(String(value)) || displayPlantScope(value as string, "—")
  if (value === null || value === undefined) return failedWord
  if (typeof value === "number") {
    if (column.includes("value") || column.endsWith("_cost")) return money(value)
    if (column.endsWith("_percent")) return `${value.toLocaleString("en-IN", { maximumFractionDigits: 1 })}%`
    if (column.endsWith("_kg") || column === "blocked_qty") return `${value.toLocaleString("en-IN", { maximumFractionDigits: 2 })} kg`
    if (column.endsWith("_hours")) return `${value.toLocaleString("en-IN", { maximumFractionDigits: 1 })} h`
  }
  return formatCell(value)
}

export function ReportDetailPage({ type }: { type: ReportType }) {
  const { activePlant } = useAuth()
  const [startDate, setStartDate] = useState(isoDay(29))
  const [endDate, setEndDate] = useState(isoDay())
  const [tab, setTab] = useState(ROW_SETS[type][0].key)
  const [search, setSearch] = useState("")
  const meta = REPORT_META[type]
  const activePlantLabel = displayPlantScope(activePlant, "No plant selected")
  const query = useQuery({
    queryKey: ["report-detail", type, activePlant, startDate, endDate],
    queryFn: () => fetchReport(type, { start_date: startDate, end_date: endDate, granularity: "day", plant: activePlant }),
  })
  const data: any = useMemo(() => query.data || {}, [query.data])
  const reportMeta = data.meta
  const loading = query.isLoading
  // The whole request failed: every part says so (with the reason and Retry), never a 0.
  const wholeError = query.isError ? partErrorReason(query.error) : null
  const retry = () => void query.refetch()
  const chart = useMemo(() => toChart(type, data), [type, data])
  const mix = useMemo(() => breakdown(type, data, chart), [type, data, chart])
  const summary: Record<string, unknown> = data.summary || {}
  const tileKeys = TILE_KEYS[type] || Object.entries(summary).filter(([, value]) => typeof value !== "boolean" && (value === null || typeof value !== "object")).map(([key]) => key).slice(0, 8)
  const plantNames = useMemo(() => new Map<string, string>((Array.isArray(reportMeta?.plants) ? reportMeta.plants : []).map((row: any) => [String(row.plant_id), String(row.plant_name || row.plant_id)])), [reportMeta])
  const multiPlant = plantNames.size > 1
  const activeSet = ROW_SETS[type].find((set) => set.key === tab) || ROW_SETS[type][0]
  const allRows: any[] = activeSet.pick(data)
  const columns = useMemo(() => {
    if (type === "plants") return PLANT_COLUMNS
    const keys = new Set<string>()
    for (const row of allRows.slice(0, 20)) {
      Object.entries(row || {}).forEach(([key, value]) => {
        if (key.endsWith("_id") || key === "id" || (value !== null && typeof value === "object")) return
        keys.add(key)
      })
    }
    const picked = Array.from(keys).slice(0, 8)
    // With more than one plant in scope, every list says which plant each row belongs to.
    return multiPlant && allRows.some((row) => row?.plant_id) ? ["plant_id", ...picked] : picked
  }, [allRows, multiPlant, type])
  const needle = search.trim().toLowerCase()
  const rows = needle ? allRows.filter((row) => columns.some((column) => String(cellText(column, row?.[column], plantNames, "")).toLowerCase().includes(needle))) : allRows
  const hasTrend = Boolean(SERIES_KEYS[type]) || Array.isArray(data?.series)
  const trendError = wholeError || kpiError(reportMeta, "series")
  const mixError = wholeError || (MIX_PART[type] ? kpiError(reportMeta, MIX_PART[type] as string) : null)
  const activeRange = RANGES.find((range) => startDate === isoDay(range.days) && endDate === isoDay())?.label
  const panelLoading = <p className="flex h-full min-h-[160px] items-center justify-center text-[13px] text-muted-foreground" role="status">Loading…</p>

  return (
    <div className="space-y-5" data-testid={`report-detail-${type}`}>
      <PageHeader
        badge={meta.eyebrow}
        title={meta.title}
        description={meta.description}
        actions={
          <>
            <div className="tube-segment print:hidden" role="group" aria-label="Report period">
              {RANGES.map((range) => (
                <button key={range.label} type="button" aria-pressed={activeRange === range.label} onClick={() => { setStartDate(isoDay(range.days)); setEndDate(isoDay()) }}>{range.label}</button>
              ))}
            </div>
            <label className="flex h-9 items-center gap-1.5 rounded-lg border border-input bg-card px-2.5 text-[12.5px] text-muted-foreground">
              From
              <input type="date" aria-label="From date" value={startDate} max={endDate} onChange={(event) => setStartDate(event.target.value)} className="bg-transparent text-[13px] text-foreground outline-none" />
            </label>
            <label className="flex h-9 items-center gap-1.5 rounded-lg border border-input bg-card px-2.5 text-[12.5px] text-muted-foreground">
              To
              <input type="date" aria-label="To date" value={endDate} min={startDate} onChange={(event) => setEndDate(event.target.value)} className="bg-transparent text-[13px] text-foreground outline-none" />
            </label>
            <button type="button" className="erp-btn-secondary !h-9 print:hidden" onClick={() => window.print()}><Printer className="h-4 w-4" />Print</button>
          </>
        }
      />
      <p className="-mt-2 text-[12.5px] text-muted-foreground">Scope: <span className="font-semibold text-foreground">{activePlantLabel}</span> · {formatCell(startDate)} → {formatCell(endDate)}</p>

      {tileKeys.length ? (
        <MetricRail className={cn(tileKeys.length > 4 && "2xl:grid-cols-4")}>
          {tileKeys.map((key) => {
            const metric = metricFor(key, summary[key])
            return (
              <MetricCard
                key={key}
                label={TILE_LABELS[key] || formatLabel(key.replace(/_percent$/, " %"))}
                value={metric.value}
                tone={metric.tone}
                icon={metric.icon}
                progress={metric.progress}
                info={kpiInfo(key, reportMeta)}
                error={wholeError || tileError(reportMeta, key)}
                loading={loading}
                onRetry={retry}
              />
            )
          })}
        </MetricRail>
      ) : null}
      <DataLine notes={dataNotes(reportMeta)} className="-mt-2" />

      <section className={cn("grid gap-4", hasTrend && "xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]")}>
        {hasTrend ? <Panel title="Trend" subtitle={chart.keys.length ? `Daily ${chart.keys.join(", ").toLowerCase()} for the window.` : "Daily movement for the window."}>
          <div className="h-[300px]">
            {loading ? panelLoading : trendError ? (
              <div className="flex h-full items-center justify-center px-4"><PartError reason={trendError} onRetry={retry} /></div>
            ) : chart.rows.length && chart.keys.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chart.rows} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                  <defs>
                    {chart.keys.map((key, index) => (
                      <linearGradient key={key} id={`rd-${type}-${index}`} x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor={PALETTE[index % PALETTE.length]} stopOpacity={0.28} />
                        <stop offset="100%" stopColor={PALETTE[index % PALETTE.length]} stopOpacity={0} />
                      </linearGradient>
                    ))}
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="bucket" tickLine={false} axisLine={false} minTickGap={18} />
                  <YAxis tickLine={false} axisLine={false} width={48} tickFormatter={(value) => formatCompactNumber(Number(value))} />
                  <Tooltip content={<ChartTooltip />} />
                  <Legend iconType="circle" iconSize={8} />
                  {chart.keys.map((key, index) => (
                    <Area key={key} type="monotone" dataKey={key} stroke={PALETTE[index % PALETTE.length]} strokeWidth={2} fill={`url(#rd-${type}-${index})`} animationDuration={900} />
                  ))}
                </AreaChart>
              </ResponsiveContainer>
            ) : (
              <ChartEmptyState label="No movement recorded in this window." />
            )}
          </div>
        </Panel> : null}
        <Panel title={mix.title} subtitle="Hover a slice to focus it; linked slices open the source list.">
          {loading ? panelLoading : mixError ? (
            <div className="flex min-h-[160px] items-center justify-center px-4"><PartError reason={mixError} onRetry={retry} /></div>
          ) : (
            <Donut
              slices={mix.slices}
              centerLabel={mix.center}
              format={mix.center === "Value" ? (value) => formatCompactCurrency(value) : undefined}
            />
          )}
        </Panel>
      </section>

      <Panel
        title="Detail rows"
        subtitle={loading || wholeError ? "The rows behind the numbers." : `${rows.length.toLocaleString("en-IN")} of ${allRows.length.toLocaleString("en-IN")} rows · use the arrow to open the source record.`}
        actions={
          <div className="flex flex-wrap items-center gap-2 print:hidden">
            <div className="flex h-9 items-center gap-2 rounded-lg border border-input bg-card px-2.5 focus-within:ring-2 focus-within:ring-ring/30">
              <Search className="h-4 w-4 text-muted-foreground" />
              <input aria-label="Search rows" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Filter rows…" className="w-36 bg-transparent text-[13px] outline-none placeholder:text-muted-foreground sm:w-48" />
            </div>
            <button type="button" className="erp-btn-secondary !h-9" disabled={!rows.length} onClick={() => downloadCsv(`${type}-${activeSet.key}-${endDate}.csv`, columns, rows)}><Download className="h-4 w-4" />CSV</button>
          </div>
        }
      >
        {ROW_SETS[type].length > 1 ? (
          <div className="tube-segment mb-3 print:hidden" role="tablist" aria-label="Row set">
            {ROW_SETS[type].map((set) => (
              <button key={set.key} type="button" role="tab" aria-selected={tab === set.key} onClick={() => { setTab(set.key); setSearch("") }}>
                {set.label} {loading || wholeError ? null : <span className="ml-1 tabular-nums text-muted-foreground">{set.pick(data).length}</span>}
              </button>
            ))}
          </div>
        ) : null}
        {loading ? panelLoading : wholeError ? (
          <div className="rounded-lg border border-dashed border-signal-rose-line px-4 py-8"><PartError reason={wholeError} onRetry={retry} /></div>
        ) : rows.length ? (
          <div className="tube-print-expand max-h-[520px] overflow-auto rounded-lg border border-border">
            <table className="tube-grid">
              <thead>
                <tr>
                  {columns.map((column) => {
                    const numeric = rows.some((row) => typeof row?.[column] === "number")
                    return <th key={column} className={numeric ? "num" : undefined}>{columnLabel(column)}</th>
                  })}
                  <th aria-label="Open" className="w-8 print:hidden" />
                </tr>
              </thead>
              <tbody>
                {rows.map((row, index) => {
                  const href = rowHref(row)
                  return (
                    <tr key={index}>
                      {columns.map((column) => (
                        <td key={column} className={typeof row?.[column] === "number" ? "num" : undefined}>
                          {type === "plants" && (row?.[column] === null || row?.[column] === undefined) ? <span className="text-signal-rose-ink">Couldn&apos;t load</span> : cellText(column, row?.[column], plantNames, "—")}
                        </td>
                      ))}
                      <td className="print:hidden">{href ? <Link href={href} aria-label="Open source record" className="inline-flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"><ArrowUpRight className="h-3.5 w-3.5" /></Link> : null}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="rounded-lg border border-dashed border-border py-10 text-center text-[13px] text-muted-foreground">{needle ? "No rows match that filter." : "Nothing in this list for the selected window."}</p>
        )}
      </Panel>
    </div>
  )
}
