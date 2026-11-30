"use client"

// 30 Nov 2026 Reports R3 (Floor): the data hooks of Production, Plan vs actual, Employee performance and
// Tooling. Every one keeps the old figures on screen (dimmed) while a new period or plant loads
// (placeholderData: keepPreviousData), and carries the plant in its key so a plant switch refetches.
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { api, productionApi } from "@/lib/api"
import type { EmployeeRow, EmployeeRun } from "@/lib/employee-report"

const KEEP = { placeholderData: keepPreviousData } as const

export type FloorRange = { from: string; to: string; plant?: string | null }

/** Machine use by hour (the 7 × 24 grid) per machine, from the floor log. */
export function useFloorMachineHours(range: FloorRange, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "machine-hours", range],
    queryFn: async () =>
      (await api.get("/api/analytics/deep/machine-utilization", { params: { start_date: range.from, end_date: range.to, ...(range.plant ? { plant: range.plant } : {}) } })).data || { machines: [] },
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

/** How late stage output is entered (the 30 Nov fix: card numbers and stage codes come with each row). */
export function useFloorEntryDelay(range: FloorRange, thresholdHours = 6, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "entry-delay", range, thresholdHours],
    queryFn: async () =>
      (await productionApi.getDataEntryLag({ start_date: range.from, end_date: range.to, threshold_hours: thresholdHours })).data ||
      { summary: { sample_size: 0, median_minutes: 0, p90_minutes: 0, late_count: 0, threshold_minutes: thresholdHours * 60 }, laggard_rows: [] },
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

/** Machine downtime logged in the period (with its reason). */
export function useFloorDowntime(range: FloorRange, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "downtime", range],
    queryFn: async () => {
      const { data } = await productionApi.listDowntime({ start_date: range.from, end_date: range.to })
      return Array.isArray(data) ? data : []
    },
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

/** Job cards short-closed in the period (gap, reason, decision). */
export function useFloorShortCloses(range: FloorRange, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "short-closes", range],
    queryFn: async () => {
      const { data } = await productionApi.listShortCloses({ start_date: range.from, end_date: range.to })
      return Array.isArray(data) ? data : []
    },
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

/** Planning performance: planned slots against the floor log (summary, per day, per stage / shift / machine). */
export function usePlanningPerformance(range: FloorRange & { stage?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "planning", range],
    queryFn: async () => (await productionApi.getPlanningReport({ date_from: range.from, date_to: range.to, stages: range.stage || undefined })).data as any,
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

/** Plan vs actual: every floor run against the slot it was planned in. */
export function usePlanVsActualRuns(range: FloorRange & { stage?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "plan-vs-actual", range],
    queryFn: async () => (await productionApi.getPlanVsActual({ date_from: range.from, date_to: range.to, stage: range.stage || undefined })).data as any,
    enabled: options?.enabled !== false && !!range.from && !!range.to,
  })
}

export type EmployeeReport = {
  date_from: string
  date_to: string
  departments: string[]
  employees_loaded: boolean
  totals: { operators: number; runs: number; flagged_qc: number; by_unit: Record<string, { made: number; good: number; rejected: number; reject_pct: number | null }> }
  rows: EmployeeRow[]
  runs: EmployeeRun[] | null
}

export type EmployeeFilters = FloorRange & { stage?: string; shift?: string; department?: string; operator?: string | null }

/** Employee performance (per operator and stage); with `operator` it also answers that person's runs. */
export function useEmployeeReport(filters: EmployeeFilters, options?: { enabled?: boolean }) {
  const params = {
    date_from: filters.from,
    date_to: filters.to,
    stage: filters.stage || undefined,
    shift: filters.shift || undefined,
    department: filters.department || undefined,
    operator: filters.operator || undefined,
  }
  return useQuery({
    ...KEEP,
    queryKey: ["report-floor", "employees", filters],
    queryFn: async () => (await api.get<EmployeeReport>("/api/production/reports/employees", { params })).data,
    enabled: options?.enabled !== false && !!filters.from && !!filters.to,
  })
}
