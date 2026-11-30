"use client"

// 30 Nov 2026 Reports R4: the material reports' reads (Material check, Quality, Suppliers & paper, Slitting,
// Purchase registers). Each keeps the old figures on screen while a new period or plant loads.
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { useAuth } from "@/context/AuthContext"
import { api, inventoryApi, productionApi, purchaseApi } from "@/lib/api"

const KEEP = { placeholderData: keepPreviousData } as const

type Range = { from: string; to: string }

/** Suppliers & paper: per supplier received kg, QC, weight short, on time, ₹/kg; grades; reels (server addition 5). */
export function useSuppliersReport(range: Range, options?: { enabled?: boolean }) {
  const { activePlant } = useAuth()
  return useQuery({
    ...KEEP,
    queryKey: ["report-r4", "suppliers", activePlant, range.from, range.to],
    queryFn: async () => (await api.get("/api/analytics/reports/suppliers", { params: { start_date: range.from, end_date: range.to, compare: "previous" } })).data as SuppliersReport,
    enabled: options?.enabled !== false && Boolean(range.from && range.to),
  })
}

/** Floor QC (winding, oven, process, final) for a period; `range` null skips it. */
export function useFloorQuality(range: Range | null, options?: { enabled?: boolean }) {
  const { activePlant } = useAuth()
  return useQuery({
    ...KEEP,
    queryKey: ["report-r4", "quality-floor", activePlant, range?.from, range?.to],
    queryFn: async () => (await productionApi.getProductionQualityAnalytics({ date_from: range!.from, date_to: range!.to })).data as any,
    enabled: options?.enabled !== false && Boolean(range?.from && range?.to),
  })
}

/** Incoming QC and customer complaints for a period. */
export function useIncomingQuality(range: Range | null, options?: { enabled?: boolean }) {
  const { activePlant } = useAuth()
  return useQuery({
    ...KEEP,
    queryKey: ["report-r4", "quality-incoming", activePlant, range?.from, range?.to],
    queryFn: async () => (await inventoryApi.getIncomingQualityAnalytics({ date_from: range!.from, date_to: range!.to })).data as any,
    enabled: options?.enabled !== false && Boolean(range?.from && range?.to),
  })
}

/** Reels sent to the slitter in the period with their slitting cards. */
export function useSlittingPeriod(range: Range) {
  const { activePlant } = useAuth()
  return useQuery({
    ...KEEP,
    queryKey: ["report-r4", "slitting", activePlant, range.from, range.to],
    queryFn: async () => (await inventoryApi.getSlittingReport({ date_from: range.from, date_to: range.to })).data as SlittingReport,
    enabled: Boolean(range.from && range.to),
  })
}

/** One purchase register (every row of the plant; the page filters the preview to the period). */
export function usePurchaseRegister(key: string, enabled: boolean) {
  const { activePlant } = useAuth()
  return useQuery({
    ...KEEP,
    queryKey: ["report-r4", "register", key, activePlant],
    queryFn: async () => (await purchaseApi.getRegister(key)).data as { register: string; row_count: number; columns: string[]; items: Array<Record<string, unknown>> },
    enabled,
  })
}

// ── shapes ──────────────────────────────────────────────────────────────────────────────────

export type SupplierRow = {
  supplier_key: string
  supplier_id: string | null
  /** One mill has a vendor id per plant (plant isolation); All plants adds them up by name. */
  supplier_ids: string[]
  supplier_name: string
  plants: string[]
  reels: number
  kg: number
  value_inr: number
  rated_kg: number
  lots: number
  first_pass: number
  rejected: number
  returned: number
  weighed_lots: number
  short_kg: number
  reel_short_kg: number
  bills: number
  bills_short: number
  due: number
  on_time_in_full: number
  late: number
  short: number
  not_delivered: number
  open: number
  first_pass_percent: number | null
  reject_percent: number | null
  on_time_percent: number | null
  on_time_measured: number
  rate_per_kg: number | null
  grades: Array<{ grade: string; kg: number; reels: number }>
}

export type SupplierGrade = {
  grade: string
  gsm: number | null
  bf: number | null
  suppliers: string[]
  reels: number
  kg: number
  value_inr: number
  rated_kg: number
  lots: number
  first_pass: number
  rejected: number
  short_kg: number
  first_pass_percent: number | null
  rate_per_kg: number | null
}

export type SupplierReel = {
  reel_id: string
  reel_code: string
  received_date: string | null
  grn_no: string | null
  receipt_id: string | null
  supplier_key: string
  supplier_name: string
  grade: string
  form: string | null
  billed_kg: number
  weighed_kg: number | null
  short_kg: number | null
  rate_per_kg: number | null
  stock_status: string | null
  qc: string
  plant_id: string
}

export type SuppliersReport = {
  summary: {
    suppliers: number | null
    received_kg: number | null
    received_reels: number | null
    received_value: number | null
    lots_inspected: number | null
    first_pass_lots: number | null
    first_pass_percent: number | null
    rejected_lots: number | null
    returned_lots: number | null
    weighed_lots: number | null
    weight_short_kg: number | null
    bills_checked: number | null
    bills_short: number | null
    dated_pos_due: number | null
    dated_pos_decided: number | null
    on_time_in_full: number | null
    on_time_percent: number | null
    rate_per_kg: number | null
  }
  suppliers: SupplierRow[]
  grades: SupplierGrade[]
  rate_trend: Array<Record<string, string | number>>
  rate_grades: string[]
  reels: SupplierReel[]
  reels_total: number
  grns: Array<{ receipt_id: string; grn_no: string; received_date: string | null; supplier_key: string; supplier_name: string; reels: number; kg: number; weighed: number; short_kg: number; rejected: number; plant_id: string }>
  compare?: { ok: boolean; error: string | null; summary: Record<string, number | null>; suppliers?: Record<string, { first_pass_percent: number | null; rate_per_kg: number | null; kg: number; on_time_percent: number | null }> }
  meta: { calculated_at: string; parts: Record<string, { ok: boolean; error: string | null }>; data_notes: Array<{ key: string; text: string; href?: string | null }>; rules: Record<string, string> }
}

export type SlittingCard = { coils_made: number; wastage_kg: number; wastage_pct: number | null; good_kg?: number; kg_per_coil: number | null; recorded_by?: string | null; recorded_at?: string | null; slit_date?: string | null; operator_name?: string | null }

export type SlittingRow = {
  id: string
  plant_id: string
  reel_id: string
  reel_code: string
  shift: string
  issue_date: string
  issued_weight_kg: number
  paper_code: string | null
  paper_name: string | null
  gsm: number | null
  width_mm: number | null
  issued_by: string | null
  slitting_card: SlittingCard | null
}

export type SlittingReport = {
  date_from: string
  date_to: string
  summary: { reels_issued: number; cards_written: number; cards_pending: number; issued_kg: number; carded_kg: number; coils_made: number; wastage_kg: number; wastage_pct: number | null }
  by_paper: Array<{ paper_code: string; paper_name: string | null; reels: number; issued_kg: number; coils_made: number; wastage_kg: number; wastage_pct: number | null }>
  rows: SlittingRow[]
}
