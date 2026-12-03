import { useQuery } from "@tanstack/react-query"
import { api } from "./api"

export type EditWindowType = "WITHIN_7_DAYS" | "OPEN_STOCK_COUNT"

export type EntryEditEligibility = {
  entry_id: string
  stage: string
  entry_no: number
  row_version: number
  business_date: string | null
  saved_at: string | null
  eligible: boolean
  window_type: EditWindowType | null
  days_remaining: number | null
  stock_count: {
    id: string
    count_no: string
    month: string
    status: string
  } | null
  lock_reason: string | null
}

export type EntryPatchPayload = {
  entry_id: string
  expected_version: number
  produced?: number
  accepted?: number
  input_quantity?: number
  cutting_loss_pcs?: number
  carry_in_pcs?: number
  carry_out_pcs?: number
  business_date?: string
  shift_code?: string
  operator_name?: string
  remarks?: string
}

export type ImpactPreview = {
  window_type: EditWindowType
  stock_count: { id: string; count_no: string; month: string; status: string } | null
  stages_affected: string[]
  stage_totals: Record<
    string,
    {
      before_input?: number
      after_input?: number
      before_accepted: number
      after_accepted: number
      delta: number
    }
  >
  fg_boxes: {
    before_boxed_pcs: number
    after_boxed_pcs: number
    net_fg_pcs_delta: number
    before_box_count: number
    after_box_count: number
    voided_boxes: Array<{ id: string; box_code: string; seq_no: number; qty: number; is_part: boolean }>
    new_boxes: Array<{ seq_no: number; box_code: string; qty: number; is_part: boolean }>
    remaining_unboxed_pcs: number
  }
  theory_deltas: Array<{
    item_code: string
    item_name: string
    category: string
    uom: string
    before_qty: number
    after_qty: number
    delta_qty: number
  }>
  packing_stock_deltas: Array<{
    kind: string
    item_code: string
    uom: string
    reversed_from_voided_boxes: number
    consumed_by_new_boxes: number
    net_store_stock_delta: number
  }>
  wip: {
    before: { winder_to_oven_bamboos: number; oven_to_process_bamboos: number; process_unboxed_pcs: number; total_wip_pcs: number; total_wip_kg: number }
    after: { winder_to_oven_bamboos: number; oven_to_process_bamboos: number; process_unboxed_pcs: number; total_wip_pcs: number; total_wip_kg: number }
    delta_pcs: number
    delta_kg: number
  }
  tool_usage_stages: string[]
  warnings: string[]
}

export type JobCardEditRequestItem = {
  id: string
  plant_id: string
  job_card_id: string
  job_card_no: string | null
  window_type: EditWindowType
  stock_count_session_id: string | null
  stock_count_no: string | null
  stock_count_month: string | null
  status: "PENDING_OWNER" | "APPROVED" | "REJECTED" | "CANCELLED"
  entry_ids: string[]
  stages: string[]
  before_snapshot: Array<Record<string, any>>
  proposed_patches: Array<Record<string, any>>
  impact_preview: ImpactPreview
  execution_result: Record<string, any> | null
  reason_code: string | null
  reason_label: string | null
  reason_note: string
  owner_direct: boolean
  requested_by: string
  requested_by_name: string | null
  requested_by_role: string | null
  requested_at: string | null
  decided_by: string | null
  decided_by_name: string | null
  decided_at: string | null
  decision_note: string | null
}

export type CardEditEligibilityResponse = {
  job_card_id: string
  job_card_no: string | null
  edit_window_days: number
  is_owner: boolean
  open_month_end_counts: Array<{ id: string; count_no: string; month: string; status: string }>
  entries: EntryEditEligibility[]
  eligible_count: number
  requests: JobCardEditRequestItem[]
}

const plantHeaders = (plantId?: string | null) => (plantId ? { headers: { "X-Plant-ID": plantId } } : undefined)

export const jobCardEditsApi = {
  eligibility: (cardId: string, plantId?: string | null) =>
    api.get<CardEditEligibilityResponse>(`/api/production/job-cards/${cardId}/edit-eligibility`, plantHeaders(plantId)),
  preview: (cardId: string, patches: EntryPatchPayload[], plantId?: string | null) =>
    api.post<{
      job_card_id: string
      job_card_no: string | null
      can_apply_directly: boolean
      before_snapshot: Array<Record<string, any>>
      after_snapshot: Array<Record<string, any>>
      impact_preview: ImpactPreview
    }>(`/api/production/job-cards/${cardId}/edit-requests/preview`, { patches }, plantHeaders(plantId)),
  create: (
    cardId: string,
    body: {
      patches: EntryPatchPayload[]
      reason_code?: string
      reason_label?: string
      reason_note: string
      apply_immediately?: boolean
    },
    plantId?: string | null,
  ) =>
    api.post<{ request: JobCardEditRequestItem; applied: boolean; flow?: any }>(
      `/api/production/job-cards/${cardId}/edit-requests`,
      body,
      plantHeaders(plantId),
    ),
  list: (params?: { status?: string; job_card_id?: string; limit?: number }, plantId?: string | null) =>
    api.get<{
      is_owner: boolean
      summary: { PENDING_OWNER: number; APPROVED: number; REJECTED: number; CANCELLED: number }
      items: JobCardEditRequestItem[]
    }>("/api/production/job-card-edit-requests", { params, ...(plantHeaders(plantId) || {}) }),
  approve: (requestId: string, decision_note?: string, plantId?: string | null) =>
    api.post<{ request: JobCardEditRequestItem; idempotent: boolean }>(
      `/api/production/job-card-edit-requests/${requestId}/approve`,
      { decision_note: decision_note || undefined },
      plantHeaders(plantId),
    ),
  reject: (requestId: string, decision_note: string, plantId?: string | null) =>
    api.post<{ request: JobCardEditRequestItem }>(
      `/api/production/job-card-edit-requests/${requestId}/reject`,
      { decision_note },
      plantHeaders(plantId),
    ),
}

export function useJobCardEditEligibility(cardId?: string | null, plantId?: string | null, enabled = true) {
  return useQuery({
    queryKey: ["job-card-edit-eligibility", cardId, plantId],
    queryFn: async () => (await jobCardEditsApi.eligibility(String(cardId), plantId)).data,
    enabled: Boolean(cardId) && enabled,
    staleTime: 15_000,
  })
}

export function useJobCardEditQueue(status = "PENDING_OWNER", enabled = true) {
  return useQuery({
    queryKey: ["job-card-edit-queue", status],
    queryFn: async () => (await jobCardEditsApi.list({ status })).data,
    enabled,
    refetchInterval: 30_000,
  })
}
