import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { api } from "@/lib/api"
import { readLastFigures, saveLastFigures } from "@/lib/last-figures"

function withDefinedParams(params?: Record<string, any>) {
  if (!params) return undefined
  const normalized = Object.fromEntries(
    Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== ""),
  )
  return Object.keys(normalized).length ? normalized : undefined
}

/** Loss reports: {rows, notes}. Shifts with no reconciliation are skipped and named in notes. */
export type LossReport = { rows: any[]; notes: string[]; skipped_shifts: any[] }
function normalizeLoss(raw: any): LossReport {
  if (Array.isArray(raw)) return { rows: raw, notes: [], skipped_shifts: [] }
  return { rows: Array.isArray(raw?.rows) ? raw.rows : [], notes: Array.isArray(raw?.notes) ? raw.notes : [], skipped_shifts: Array.isArray(raw?.skipped_shifts) ? raw.skipped_shifts : [] }
}

export const analyticsApi = {
  getDashboardOverview: (params?: any) =>
    api.get("/api/analytics/dashboard/overview", { params: withDefinedParams(params) }),
  getOwnerPack: (params?: any) =>
    api.get("/api/analytics/reports/owner-pack", { params: withDefinedParams(params) }),
  getProductionTrends: (params?: any) =>
    api.get("/api/analytics/production/trends", { params: withDefinedParams(params) }),
  getShrinkAnalysis: (params?: any) =>
    api.get("/api/analytics/production/shrink", { params: withDefinedParams(params) }),
  getScrapAnalysis: (params?: any) =>
    api.get("/api/analytics/production/scrap", { params: withDefinedParams(params) }),
  getInventoryValuation: (params?: any) =>
    api.get("/api/analytics/inventory/valuation", { params: withDefinedParams(params) }),
  getSalesTrends: (params?: any) =>
    api.get("/api/analytics/dispatch/sales-trends", { params: withDefinedParams(params) }),
  getSupplierLoss: (params?: any) =>
    api.get("/api/analytics/loss/supplier-loss", { params: withDefinedParams(params) }),
  getGsmBfLoss: (params?: any) =>
    api.get("/api/analytics/loss/gsm-bf-loss", { params: withDefinedParams(params) }),
  // Deep-cut reports introduced by the reports-suite redesign
  getMachineUtilization: (params?: any) =>
    api.get("/api/analytics/deep/machine-utilization", { params: withDefinedParams(params) }),
  getCustomer360: (params?: any) =>
    api.get("/api/analytics/deep/customer-360", { params: withDefinedParams(params) }),
  getOperatorProductivity: (params?: any) =>
    api.get("/api/analytics/deep/operator-productivity", { params: withDefinedParams(params) }),
  getLeadtimeAnatomy: (params?: any) =>
    api.get("/api/analytics/deep/leadtime-anatomy", { params: withDefinedParams(params) }),
  getScrapCostLadder: (params?: any) =>
    api.get("/api/analytics/deep/scrap-cost-ladder", { params: withDefinedParams(params) }),
  getItemVelocity: (params?: any) =>
    api.get("/api/analytics/deep/item-velocity", { params: withDefinedParams(params) }),
  getSchedulerStatus: () =>
    api.get("/api/analytics/scheduler/status"),
  getMrpCoverage: (params?: any) =>
    api.get("/api/analytics/mrp/coverage", { params: withDefinedParams(params) }),
  // 30 Nov Stream E: the real reports (summaries from the owning services, with meta.parts and meta.data_notes).
  getSalesReport: (params?: any) => api.get("/api/analytics/reports/sales", { params: withDefinedParams(params) }),
  getProductionReport: (params?: any) => api.get("/api/analytics/reports/production", { params: withDefinedParams(params) }),
  getPlantCompareReport: (params?: any) => api.get("/api/analytics/reports/plant-compare", { params: withDefinedParams(params) }),
  getExceptionReport: (params?: any) => api.get("/api/analytics/reports/exceptions", { params: withDefinedParams(params) }),
  getInventoryHealthReport: (params?: any) => api.get("/api/analytics/reports/inventory-health", { params: withDefinedParams(params) }),
  getVarianceReport: (params?: any) => api.get("/api/analytics/reports/variance", { params: withDefinedParams(params) }),
}

export function useDashboardOverview(plant?: string) {
  return useQuery({
    queryKey: ["analytics", "dashboard", plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getDashboardOverview(plant ? { plant } : undefined)
      return data
    },
  })
}

export function useProductionTrends(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "production", "trends", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getProductionTrends({ start_date: startDate, end_date: endDate, plant })
      return data
    },
    enabled: !!startDate && !!endDate,
  })
}

export function useShrinkAnalysis(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "production", "shrink", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getShrinkAnalysis({ start_date: startDate, end_date: endDate, plant })
      return data
    },
    enabled: !!startDate && !!endDate,
  })
}

export function useScrapAnalysis(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "production", "scrap", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getScrapAnalysis({ start_date: startDate, end_date: endDate, plant })
      return data
    },
    enabled: !!startDate && !!endDate,
  })
}

export function useInventoryValuation(plant?: string) {
  return useQuery({
    queryKey: ["analytics", "inventory", "valuation", plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getInventoryValuation(plant ? { plant } : undefined)
      return data
    },
  })
}

export function useSalesTrends(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "sales", "trends", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getSalesTrends({ start_date: startDate, end_date: endDate, plant })
      return data
    },
    enabled: !!startDate && !!endDate,
  })
}

export function useSupplierLoss(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "loss", "supplier", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getSupplierLoss({ start_date: startDate, end_date: endDate, plant })
      return normalizeLoss(data)
    },
    enabled: !!startDate && !!endDate,
  })
}

export function useGsmBfLoss(startDate: string, endDate: string, plant?: string) {
  return useQuery({
    queryKey: ["analytics", "loss", "gsm-bf", startDate, endDate, plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getGsmBfLoss({ start_date: startDate, end_date: endDate, plant })
      return normalizeLoss(data)
    },
    enabled: !!startDate && !!endDate,
  })
}

export type ReportParams = {
  startDate: string
  endDate: string
  plant?: string
  granularity?: "day" | "week" | "month"
  /** 30 Nov 2026 Reports R0: "previous" (the server's default) adds `compare` (the period before, same length); "none" skips it. */
  compare?: "previous" | "none"
}

const reportQuery = (params: ReportParams) => ({
  start_date: params.startDate,
  end_date: params.endDate,
  plant: params.plant,
  granularity: params.granularity,
  compare: params.compare,
})

/** 30 Nov 2026 Reports R0: a period or plant switch keeps the old figures on screen (dimmed) until the new ones land. */
const KEEP = { placeholderData: keepPreviousData } as const

/** Sales analytics: the real sales report (OTIF, closed, delayed and dispatch follow the period). */
export function useSalesReport(params: ReportParams) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "sales-report", params],
    queryFn: async () => (await analyticsApi.getSalesReport(reportQuery(params))).data,
    enabled: !!params?.startDate && !!params?.endDate,
  })
}

/** Plants: the plant-compare report (one row per plant), not the dashboard summary. */
export function usePlantCompareReport(params: ReportParams) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "plant-compare-report", params],
    queryFn: async () => (await analyticsApi.getPlantCompareReport(reportQuery(params))).data,
    enabled: !!params?.startDate && !!params?.endDate,
  })
}

/** Exceptions: the exceptions report (delayed orders, blocked cards, QC holds, low stock, floor entries). */
export function useExceptionReport(params: ReportParams) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "exception-report", params],
    queryFn: async () => (await analyticsApi.getExceptionReport(reportQuery(params))).data,
    enabled: !!params?.startDate && !!params?.endDate,
  })
}

export function useProductionReport(params: ReportParams, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "production-report", params],
    queryFn: async () => (await analyticsApi.getProductionReport(reportQuery(params))).data,
    enabled: options?.enabled !== false && !!params?.startDate && !!params?.endDate,
  })
}

export function useInventoryHealthReport(params?: { plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "inventory-health-report", params || {}],
    queryFn: async () => (await analyticsApi.getInventoryHealthReport(params?.plant ? { plant: params.plant } : undefined)).data,
    enabled: options?.enabled !== false,
  })
}

/** Material variance from the month-end close of the period's last month. */
export function useVarianceReport(params: ReportParams, options?: { enabled?: boolean }) {
  return useQuery({
    ...KEEP,
    queryKey: ["analytics", "variance-report", params],
    queryFn: async () => (await analyticsApi.getVarianceReport(reportQuery(params))).data,
    enabled: options?.enabled !== false && !!params?.startDate && !!params?.endDate,
  })
}

export function useMachineUtilization(params?: { startDate?: string; endDate?: string; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "machine-utilization", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getMachineUtilization({
        start_date: params?.startDate,
        end_date: params?.endDate,
        plant: params?.plant,
      })
      return data || { day_labels: [], hour_labels: [], machines: [] }
    },
    enabled: options?.enabled !== false,
  })
}

export function useCustomer360(params?: { startDate?: string; endDate?: string; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "customer-360", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getCustomer360({
        start_date: params?.startDate,
        end_date: params?.endDate,
        plant: params?.plant,
      })
      return data || { summary: {}, rows: [] }
    },
    enabled: options?.enabled !== false,
  })
}

export function useOperatorProductivity(params?: { startDate?: string; endDate?: string; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "operator-productivity", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getOperatorProductivity({
        start_date: params?.startDate,
        end_date: params?.endDate,
        plant: params?.plant,
      })
      return data || { summary: {}, rows: [] }
    },
    enabled: options?.enabled !== false,
  })
}

export function useLeadtimeAnatomy(params?: { startDate?: string; endDate?: string; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "leadtime-anatomy", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getLeadtimeAnatomy({
        start_date: params?.startDate,
        end_date: params?.endDate,
        plant: params?.plant,
      })
      return data || { stages: [], total_average_days: 0, samples: 0 }
    },
    enabled: options?.enabled !== false,
  })
}

export function useScrapCostLadder(params?: { startDate?: string; endDate?: string; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "scrap-cost-ladder", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getScrapCostLadder({
        start_date: params?.startDate,
        end_date: params?.endDate,
        plant: params?.plant,
      })
      return data || { summary: {}, rows: [] }
    },
    enabled: options?.enabled !== false,
  })
}

export function useItemVelocity(params?: { horizonDays?: number; plant?: string }, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["analytics", "deep", "item-velocity", params || {}],
    queryFn: async () => {
      const { data } = await analyticsApi.getItemVelocity({
        horizon_days: params?.horizonDays || 30,
        plant: params?.plant,
      })
      return data || { summary: {}, rows: [] }
    },
    enabled: options?.enabled !== false,
  })
}

export function useSchedulerStatus(options?: { enabled?: boolean; refetchInterval?: number }) {
  return useQuery({
    queryKey: ["scheduler-status"],
    queryFn: async () => {
      const { data } = await analyticsApi.getSchedulerStatus()
      return data || { enabled: false, jobs: {}, next_runs: {} }
    },
    enabled: options?.enabled !== false,
    refetchInterval: options?.refetchInterval ?? 60_000,
  })
}

export function useOwnerPack(params?: any, options?: { enabled?: boolean }) {
  const queryKey = ["analytics", "owner-pack", params || {}] as const
  return useQuery({
    queryKey,
    queryFn: async () => {
      const { data } = await analyticsApi.getOwnerPack(params)
      saveLastFigures(queryKey, data)
      return data
    },
    // 5 Dec 2026: a period or plant switch keeps the old figures (dimmed); a fresh visit opens with the figures
    // this browser last showed for the same period and plant, then counts to the new ones (lib/last-figures).
    placeholderData: (previous: any) => previous ?? readLastFigures(queryKey),
    staleTime: 60_000,
    enabled: options?.enabled !== false,
  })
}

export function useMrpCoverage(plant?: string) {
  return useQuery({
    queryKey: ["analytics", "mrp-coverage", plant],
    queryFn: async () => {
      const { data } = await analyticsApi.getMrpCoverage(plant ? { plant } : undefined)
      return data
    },
  })
}
