"use client"

// 30 Nov 2026 Reports R2: the hooks of the Sales, Customer 360 and Dispatch reports. Every one keeps the old
// figures on screen while a new period or plant loads (placeholderData: keepPreviousData) and carries the plant
// in its key. The analytics answers carry meta {calculated_at, period, parts, data_notes} and `compare`.
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { useAuth } from "@/context/AuthContext"
import { api } from "@/lib/api"

type Period = { from: string; to: string; granularity?: "day" | "week" | "month"; compare?: "previous" | "none" }

const clean = (params: Record<string, unknown>) => Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== ""))

function usePlantKey() {
  const { activePlant } = useAuth()
  return activePlant || "none"
}

const periodParams = (period: Period) => clean({ start_date: period.from, end_date: period.to, granularity: period.granularity, compare: period.compare })

/** Sales report (booked, dispatched, on time, late, lead time; compare with the period before). */
export function useSalesReportR2(period: Period) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["analytics", "r2", "sales", plant, period],
    queryFn: async () => (await api.get("/api/analytics/reports/sales", { params: periodParams(period) })).data,
    placeholderData: keepPreviousData,
    enabled: Boolean(period.from && period.to),
  })
}

/** Dispatch report (dispatched pcs and ₹, challans, on time, what waits at the gate). */
export function useDispatchReportR2(period: Period) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["analytics", "r2", "dispatch", plant, period],
    queryFn: async () => (await api.get("/api/analytics/reports/dispatch", { params: periodParams(period) })).data,
    placeholderData: keepPreviousData,
    enabled: Boolean(period.from && period.to),
  })
}

/** Days a card spends at each floor stage, for orders closed in the period (production's floor log). */
export function useLeadtimeR2(period: Period) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["analytics", "r2", "leadtime", plant, period.from, period.to],
    queryFn: async () => (await api.get("/api/analytics/deep/leadtime-anatomy", { params: clean({ start_date: period.from, end_date: period.to }) })).data,
    placeholderData: keepPreviousData,
    enabled: Boolean(period.from && period.to),
  })
}

/** Customer 360 list: every customer, no cap (server addition 2). */
export function useCustomer360Report(period: Period, options?: { enabled?: boolean }) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["analytics", "r2", "customer-360", plant, period.from, period.to, period.compare || "previous"],
    queryFn: async () => (await api.get("/api/analytics/deep/customer-360", { params: clean({ start_date: period.from, end_date: period.to, compare: period.compare }) })).data,
    placeholderData: keepPreviousData,
    enabled: options?.enabled !== false && Boolean(period.from && period.to),
  })
}

/** One customer's page (server addition 3). */
export function useCustomerView(customerId: string | null | undefined, period: Period) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["analytics", "r2", "customer-360", "one", plant, customerId, period.from, period.to],
    queryFn: async () =>
      (await api.get("/api/analytics/deep/customer-360", { params: clean({ customer_id: customerId, start_date: period.from, end_date: period.to }) })).data,
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey?.[5] === customerId ? previous : undefined),
    enabled: Boolean(customerId && period.from && period.to),
  })
}

/** Cancelled and short-closed orders of the period by reason (sales service). */
export function useClosuresR2(period: Period) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["sales-orders", "closures-by-reason", "r2", plant, period.from, period.to],
    queryFn: async () => (await api.get("/api/sales/orders/reports/closures-by-reason", { params: { date_from: period.from, date_to: period.to } })).data,
    placeholderData: keepPreviousData,
    enabled: Boolean(period.from && period.to),
  })
}

/** Trips of the period (transport), for dispatch by vehicle. Up to 1,000; `total` says how many there are. */
export function useTripsR2(period: Period, enabled = true) {
  const plant = usePlantKey()
  return useQuery({
    queryKey: ["transport", "trips", plant, "r2-dispatch", period.from, period.to],
    queryFn: async () => (await api.get("/api/transport/trips", { params: { from: period.from, to: period.to, status: "ALL", limit: 1000 } })).data,
    placeholderData: keepPreviousData,
    enabled: enabled && Boolean(period.from && period.to),
    retry: false,
  })
}
