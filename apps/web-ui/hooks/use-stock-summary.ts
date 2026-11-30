"use client"

// 30 Nov Stream E: the Stock overview in one call. The server works out every figure (grades, cover, value,
// low stock, attention, racks, movements); the page only lays it out. X-Plant-ID goes with `api`.
import { useQuery } from "@tanstack/react-query"

import { api, getStoredPlant } from "@/lib/api"

export type StockTypeKey = "PAPER" | "ADHESIVE" | "PARCHMENT" | "PACKAGING" | "FINISHED_GOODS" | "OTHER"

export type StockTiles = {
  value: { total_inr: number; items_counted: number; items_in_stock: number; no_cost_count: number }
  paper_on_hand: { kg: number; reels: number; coils: number; grades: number }
  usable_now: { kg: number; reserved_kg: number; qc_pending_kg: number; hold_kg: number }
  qc_or_held: { kg: number; waiting_kg: number; held_kg: number; reels_waiting_over_2_days: number }
  coming_in_7_days: { kg: number; dated_pos: number; overdue_pos: number; overdue_kg: number }
  paper_cover: { days: number | null; use_per_day_kg: number; grades_under_10_days: number }
}

export type StockGrade = {
  grade: string
  gsm: number | null
  bf: number | null
  usable_kg: number
  reserved_kg: number
  qc_pending_kg: number
  hold_kg: number
  on_hand_kg: number
  reorder_level_kg: number | null
  reels: number
  coils: number
  use_per_day_kg: number
  cover_days: number | null
  below_reorder: boolean
  item_ids: string[]
}

export type StockAttention = { key: string; severity: "critical" | "warning" | "info"; title: string; detail: string; href: string; action?: string; count: number }

export type StockLowRow = {
  item_id: string
  item_code: string
  name: string
  type: StockTypeKey
  uom: string
  unit: string
  usable_qty: number
  reorder_level: number
  safety_stock: number
  severity: "CRITICAL" | "WARNING"
  source: "POLICY" | "ITEM"
  plant_id: string
}

export type StockOtherMaterial = {
  type: StockTypeKey
  label: string
  unit: string | null
  units: string[]
  total_qty: number | null
  totals_by_unit: Array<{ unit: string; qty: number }>
  low_count: number
  line_count: number
  notes: Array<{ label: string; value: number; unit: string }>
  lines: Array<{ item_id: string; name: string; qty: number; usable_qty: number; unit: string; cover_days: number | null; low: boolean }>
}

export type StockRack = { location_id: string; plant_id: string; code: string; name: string | null; purpose: string | null; fill_percent: number | null; share_of_fullest_percent: number; kg: number; pcs: number; reels: number; lots: number }

export type StockMovement = { at: string | null; kind: string; what: string; item: string | null; item_id: string; type: StockTypeKey; qty: number; unit: string; document: string | null; href: string }

export type StockSummary = {
  calculated_at: string
  plant_scope: string
  plant_ids: string[]
  today: string
  tiles: StockTiles
  value: {
    total_inr: number
    items_counted: number
    items_in_stock: number
    by_type: Array<{ type: StockTypeKey; label: string; value_inr: number; items: number; no_cost_items: number }>
    no_cost: { count: number; reels: number; items: Array<{ item_id: string; item_code: string; name: string; type: StockTypeKey; qty: number; uom: string; unit: string; plant_id: string }> }
  }
  low_stock: { count: number; critical: number; warning: number; no_reorder_level_count: number; rows: StockLowRow[] }
  grades: StockGrade[]
  attention: StockAttention[]
  flow_weeks: Array<{ week_start: string; label: string; received_kg: number; issued_kg: number }>
  expected: Array<{ label: string; kg: number; overdue_kg: number }>
  health: { usable_kg: number; reserved_kg: number; qc_pending_kg: number; hold_kg: number }
  age: Array<{ bucket: string; kg: number; value_inr: number }>
  other_materials: StockOtherMaterial[]
  racks: StockRack[]
  movements: StockMovement[]
  plants?: Array<{ plant_id: string; tiles: StockTiles; low_stock_count: number; no_reorder_level_count: number }>
  /** 30 Nov Reports R4: fast and slow movers (decision 5); missing until the inventory service is updated. */
  movers?: import("@/components/inventory/stock-overview/movers").StockMovers
}

export function useStockSummary() {
  const plant = typeof window !== "undefined" ? getStoredPlant() || "" : ""
  return useQuery({
    queryKey: ["stock-summary", plant],
    queryFn: async () => {
      const { data } = await api.get<StockSummary>("/api/inventory/stock/summary")
      return data
    },
    staleTime: 60_000,
    retry: 1,
  })
}
