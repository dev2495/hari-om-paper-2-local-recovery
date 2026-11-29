"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { useAuth } from "@/context/AuthContext"
import {
  openOrdersApi,
  type AmendInput,
  type DatedOrderInput,
  type OpenOrderInput,
  type OpenOrderListParams,
  type ReasonBody,
} from "@/lib/api-open-orders"

const ROOT = "open-orders"

function usePlantReady() {
  const { activePlant } = useAuth()
  return { activePlant, ready: Boolean(activePlant && activePlant !== "ALL") }
}

/** Refresh open POs, the planner, the RM calendar and every PO screen (a call-off changes them all). */
export function useRefreshOpenOrders() {
  const client = useQueryClient()
  return () => {
    client.invalidateQueries({ queryKey: [ROOT] })
    client.invalidateQueries({ queryKey: ["rm-calendar"] })
    client.invalidateQueries({ queryKey: ["purchase-v2"] })
  }
}

export function useOpenOrders(params: OpenOrderListParams, enabled = true) {
  // The register also reads "All plants" (read-only, Owner / Admin), as the other registers do.
  const { activePlant } = useAuth()
  return useQuery({
    queryKey: [ROOT, "list", activePlant, params],
    enabled: Boolean(activePlant) && enabled,
    placeholderData: keepPreviousData,
    queryFn: () => openOrdersApi.list(params),
  })
}

export function useOpenOrder(id: string | null | undefined) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: [ROOT, "detail", activePlant, id],
    enabled: ready && Boolean(id),
    queryFn: () => openOrdersApi.get(id!),
  })
}

export function useOpenOrderDocument(id: string | null | undefined, enabled = true) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: [ROOT, "print", activePlant, id],
    enabled: ready && Boolean(id) && enabled,
    queryFn: () => openOrdersApi.print(id!),
  })
}

/** The client-format document of a normal or dated PO (null when the server has not sent one). */
export function useOrderDocument(poId: string | null | undefined) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: ["purchase-v2", "document", activePlant, poId],
    enabled: ready && Boolean(poId),
    retry: false,
    queryFn: async () => (await openOrdersApi.orderDocument(poId!)).document || null,
  })
}

export function usePlanner(params: { start: string; end: string; weeks: number }) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: [ROOT, "planner", activePlant, params],
    enabled: ready && Boolean(params.start && params.end),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    queryFn: () => openOrdersApi.planner(params),
  })
}

/** Plant purchase print settings; pass plantId to read another plant's (System › Plants). */
export function usePurchaseSettings(plantId?: string) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: [ROOT, "settings", plantId || activePlant],
    enabled: Boolean(plantId) || ready,
    staleTime: 60_000,
    queryFn: () => openOrdersApi.settings(plantId),
  })
}

export function useSavePurchaseSettings(plantId?: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: Parameters<typeof openOrdersApi.saveSettings>[0]) => openOrdersApi.saveSettings(body, plantId),
    onSuccess: () => client.invalidateQueries({ queryKey: [ROOT, "settings"] }),
  })
}

export function useVendorOnTime(params: { from: string; to: string; supplier_id?: string }) {
  const { activePlant, ready } = usePlantReady()
  return useQuery({
    queryKey: [ROOT, "vendor-on-time", activePlant, params],
    enabled: ready && Boolean(params.from && params.to),
    placeholderData: keepPreviousData,
    queryFn: () => openOrdersApi.vendorOnTime(params),
  })
}

export function useCreateOpenOrder() {
  const refresh = useRefreshOpenOrders()
  return useMutation({ mutationFn: (body: OpenOrderInput & { request_id: string }) => openOrdersApi.create(body), onSuccess: refresh })
}

export function useUpdateOpenOrder() {
  const refresh = useRefreshOpenOrders()
  return useMutation({ mutationFn: ({ id, ...body }: OpenOrderInput & { id: string; expected_version: number }) => openOrdersApi.update(id, body), onSuccess: refresh })
}

export function useOpenOrderAction() {
  const refresh = useRefreshOpenOrders()
  return useMutation({
    mutationFn: (action:
      | { kind: "approve"; id: string; version: number }
      | { kind: "reject" | "short-close" | "cancel"; id: string; version: number; reason: ReasonBody }
      | { kind: "amend"; id: string; body: AmendInput }) => {
      if (action.kind === "approve") return openOrdersApi.approve(action.id, action.version)
      if (action.kind === "amend") return openOrdersApi.amend(action.id, action.body)
      const body = { expected_version: action.version, ...action.reason }
      if (action.kind === "reject") return openOrdersApi.reject(action.id, body)
      if (action.kind === "short-close") return openOrdersApi.shortClose(action.id, body)
      return openOrdersApi.cancel(action.id, body)
    },
    onSuccess: refresh,
  })
}

export function useCreateDatedOrder() {
  const refresh = useRefreshOpenOrders()
  return useMutation({ mutationFn: ({ openOrderId, ...body }: DatedOrderInput & { openOrderId: string }) => openOrdersApi.createDated(openOrderId, body), onSuccess: refresh })
}

export function useRescheduleDated() {
  const refresh = useRefreshOpenOrders()
  return useMutation({
    mutationFn: ({ poId, ...body }: ReasonBody & { poId: string; expected_version: number; delivery_date: string }) => openOrdersApi.reschedule(poId, body),
    onSuccess: refresh,
  })
}

export function usePullNextDelivery() {
  const refresh = useRefreshOpenOrders()
  return useMutation({
    mutationFn: ({ poId, ...body }: ReasonBody & { poId: string; expected_version: number; open_order_line_id?: string }) => openOrdersApi.pullNext(poId, body),
    onSuccess: refresh,
  })
}
