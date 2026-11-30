"use client"

// 30 Nov: Stores › Stock balances in one call (GET /api/inventory/stock/balances-register). The server works
// out every row (split, value, cover, reels / lots, racks, last movement); the page filters and lays it out.
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { api, getStoredPlant } from "@/lib/api"
import type { StockTypeKey } from "@/hooks/use-stock-summary"

export type RegisterRow = {
  item_id: string
  plant_id: string
  item_code: string
  name: string
  type: StockTypeKey
  type_label: string
  item_type: string
  tracking: string
  unit: string
  uom: string
  grade: string | null
  gsm: number | null
  bf: number | null
  on_hand: number
  usable: number
  reserved: number
  qc_pending: number
  hold: number
  value_inr: number
  no_cost_qty: number
  unit_rate: number | null
  reels: number
  coils: number
  lots: number
  reorder_level: number | null
  safety_stock: number | null
  reorder_source: "POLICY" | "ITEM" | null
  low: "CRITICAL" | "WARNING" | null
  use_per_day: number
  cover_days: number | null
  last_movement_at: string | null
  location_ids: string[]
  codes: string[]
  active: boolean
}

export type RegisterTypeTotal = {
  type: StockTypeKey
  label: string
  items: number
  items_in_stock: number
  value_inr: number
  no_cost_items: number
  low_count: number
  reels: number
  coils: number
  lots: number
  units: Array<{ unit: string; on_hand: number; usable: number; reserved: number; qc_pending: number; hold: number }>
}

export type RegisterRack = {
  location_id: string
  plant_id: string
  code: string
  name: string | null
  purpose: string | null
  fill_percent: number | null
  share_of_fullest_percent: number
  kg: number
  pcs: number
  reels: number
  lots: number
  item_count: number
  items: Array<{ item_id: string; name: string; item_code: string | null; type: StockTypeKey; unit: string; qty: number; reels: number; lots: number }>
}

export type RegisterMove = {
  at: string | null
  kind: string
  group: "receipt" | "issue" | "return" | "transfer" | "adjust" | "dispatch"
  direction: "in" | "out" | "none"
  what: string
  item_id: string
  item: string | null
  item_code: string | null
  type: StockTypeKey
  qty: number
  unit: string
  document: string | null
  href: string | null
  plant_id: string
  status: string | null
}

export type RegisterReel = {
  reel_id: string
  code: string
  mill_no: string | null
  form: string
  weight_kg: number
  inward_kg: number
  gsm: number | null
  bf: number | null
  width_mm: number | null
  stock_status: string
  status_word: string
  rack: string | null
  rack_name: string | null
  inward_date: string | null
  age_days: number | null
  unit_cost: number | null
  supplier: string | null
  grn_no: string | null
  receipt_id: string | null
}

export type RegisterLot = {
  batch_id: string
  code: string
  qty: number
  stock_status: string
  status_word: string
  rack: string | null
  rack_name: string | null
  received_date: string | null
  age_days: number | null
  unit_cost: number | null
  supplier: string | null
}

export type BalancesRegister = {
  calculated_at: string
  plant_scope: string
  plant_ids: string[]
  today: string
  rows: RegisterRow[]
  types: RegisterTypeTotal[]
  racks: RegisterRack[]
  movements: RegisterMove[]
  movements_window: { from: string; to: string; count: number; capped: boolean; cap: number }
}

export type RegisterDetail = {
  calculated_at: string
  today: string
  detail: null | { item_id: string; reels: RegisterReel[]; lots: RegisterLot[]; movements: RegisterMove[]; movements_capped: boolean; movement_days: number }
}

export function useBalancesRegister(range: { from?: string; to?: string }) {
  const plant = typeof window !== "undefined" ? getStoredPlant() || "" : ""
  return useQuery({
    queryKey: ["stock-balances-register", plant, range.from || "", range.to || ""],
    queryFn: async () => {
      const { data } = await api.get<BalancesRegister>("/api/inventory/stock/balances-register", {
        params: { moves_from: range.from || undefined, moves_to: range.to || undefined },
      })
      return data
    },
    staleTime: 60_000,
    retry: 1,
    placeholderData: keepPreviousData,
  })
}

export function useBalancesRegisterItem(itemId: string | null) {
  const plant = typeof window !== "undefined" ? getStoredPlant() || "" : ""
  return useQuery({
    queryKey: ["stock-balances-register-item", plant, itemId || ""],
    enabled: Boolean(itemId),
    queryFn: async () => {
      const { data } = await api.get<RegisterDetail>("/api/inventory/stock/balances-register", { params: { item_id: itemId } })
      return data
    },
    staleTime: 30_000,
    retry: 1,
  })
}
