/**
 * Open POs (R2, plan 29 Nov 2026): the agreement with a vendor (rates, total kg, what is called off and
 * received) and the dated POs called off from it, the purchase planner read model, the purchase print
 * settings per plant, the client-format print document and the vendor on-time report.
 *
 * Everything goes through the BFF under /api/purchase. Numbers are kg and ₹ as numbers; dates are
 * business dates ("YYYY-MM-DD"); times are naive UTC (shown in IST).
 */
import { api, downloadUrl } from "@/lib/api"
import type { CalendarData } from "@/lib/api-rm-calendar"
import type { PurchaseOrder } from "@/lib/procurement-types"

export type OpenOrderStatus = "DRAFT" | "ACTIVE" | "CLOSED" | "CANCELLED"
export type ApprovalState = "PENDING" | "APPROVED" | "REJECTED" | null

export type OpenOrderSpec = { gsm?: number | null; bf?: number | null; plybond?: number | null; bulk?: number | null; cobb?: string | number | null }

export type OpenOrderLine = {
  id: string
  line_no: number
  item_id: string
  item_code: string
  item_name: string
  item_label: string
  uom: "KG" | string
  /** ₹/kg; null = not agreed yet. */
  rate: number | null
  /** null = no qty per material (prints "–"). */
  qty_kg: number | null
  width_mm: number | null
  diameter_in: number | null
  cobb: string | null
  spec: OpenOrderSpec
  notes: string | null
  called_off_kg: number
  received_kg: number
  pending_kg: number
  /** Short-closed on dated POs (the commercial close; it goes back to the balance). */
  short_closed_kg?: number
  /** Kg moved into an earlier dated PO (one truck): not a short close. */
  moved_kg?: number
  balance_kg: number | null
  over_kg: number
  description_rows: [string, string]
}

export type OpenOrderSummary = {
  id: string
  open_po_no: string
  status: OpenOrderStatus
  status_label: string
  approval_state: ApprovalState
  supplier_id: string
  supplier_name: string
  po_date: string
  valid_till: string | null
  expired: boolean
  contact_person: string | null
  total_qty_kg: number
  called_off_kg: number
  received_kg: number
  pending_kg: number
  balance_kg: number
  line_count: number
  grades: string[]
  dated_po_count: number
  next_delivery_date: string | null
  revision_no: number
  version: number
  created_by: string
  created_at: string
  can_call_off: boolean
  plant_id?: string
  /** Included by the planner payload. */
  lines?: OpenOrderLine[]
}

export type DatedPoRow = {
  id: string
  po_no: string
  status: string
  status_word: string
  delivery_date: string | null
  qty_kg: number
  received_kg: number
  short_closed_kg: number
  /** "moved" when its kg went into an earlier dated PO (one truck). */
  status_key?: string
  moved_kg?: number
  moved_into?: string[]
  after_valid_till?: boolean
  amount: number
  unscheduled: boolean
}

export type OpenOrderEvent = {
  id: string
  event_type: string
  label: string
  actor: string
  actor_name?: string
  at: string
  reason_code: string | null
  reason_label: string | null
  reason_note: string | null
  before: any
  after: any
  /** Readable "before → after" sentences with names (server-made). */
  changes?: string[]
  revision_no: number
}

export type OpenOrderDetail = OpenOrderSummary & {
  vendor_snapshot: Record<string, any>
  terms: string[]
  special_instruction: string | null
  notes: string | null
  lines: OpenOrderLine[]
  dated_pos: DatedPoRow[]
  events: OpenOrderEvent[]
  submitted_by: string | null
  approved_by: string | null
  /** Names beside the logins (server, 29 Nov 2026); the screen falls back to the people directory. */
  created_by_name?: string | null
  submitted_by_name?: string | null
  approved_by_name?: string | null
  closed_by_name?: string | null
  approved_at: string | null
  rejection_reason: string | null
  close_reason: string | null
  closed_by: string | null
  closed_at: string | null
  permissions_hint: { owner_may_decide: boolean }
}

export type OpenOrderCounts = { DRAFT: number; PENDING: number; ACTIVE: number; CLOSED: number; CANCELLED: number; ALL: number }

export type OpenOrderLineInput = {
  item_id: string
  rate?: number | null
  qty_kg?: number | null
  width_mm?: number | null
  diameter_in?: number | null
  cobb?: string | null
  notes?: string | null
}

export type OpenOrderInput = {
  supplier_id: string
  supplier_name: string
  po_date?: string
  contact_person?: string | null
  total_qty_kg: number
  valid_till?: string | null
  terms?: string[]
  special_instruction?: string | null
  notes?: string | null
  lines: OpenOrderLineInput[]
}

export type ReasonBody = { reason_code: string; reason_note?: string }

export type AmendInput = ReasonBody & {
  expected_version: number
  lines?: Array<{ line_id: string; rate?: number | null; qty_kg?: number | null; width_mm?: number | null; diameter_in?: number | null; cobb?: string | null }>
  add_lines?: OpenOrderLineInput[]
  total_qty_kg?: number
  valid_till?: string | null
  contact_person?: string | null
  terms?: string[]
  special_instruction?: string | null
}

export type ReleaseCheck = {
  ok: boolean
  needs_owner_reason: boolean
  blocked: boolean
  warnings: string[]
  lines: Array<{ open_order_line_id: string; item_code: string; requested_kg: number; line_qty_kg: number | null; called_off_kg: number; over_kg: number; allowed_extra_kg: number | null }>
  header: { total_qty_kg: number; called_off_kg: number; requested_kg: number; over_kg: number; allowed_extra_kg: number }
}

export type DatedLineInput = {
  open_order_line_id: string
  qty_kg: number
  width_mm?: number | null
  diameter_in?: number | null
  slitted_width_mm?: number | null
  gsm?: number | null
  bf?: number | null
  plybond?: number | null
  bulk?: number | null
  cobb?: string | null
  /** Owner only; others leave it out. */
  rate?: number | null
  notes?: string | null
}

export type DatedOrderInput = {
  request_id: string
  delivery_date: string
  unscheduled?: boolean
  notes?: string | null
  over_release_reason_code?: string
  over_release_reason_note?: string
  /** OPEN_PO_AMEND reason when the Owner books a rate other than the open PO's. */
  rate_reason_code?: string
  rate_reason_note?: string
  lines: DatedLineInput[]
}

export type DatedPurchaseOrder = PurchaseOrder & { open_order_id?: string | null; open_order_no?: string | null; delivery_date?: string | null; unscheduled?: boolean; moved_into?: string[] }

export type DatedOrderResult = { purchase_order: DatedPurchaseOrder; release: ReleaseCheck; approved: boolean; message: string; warnings?: string[] }

export type PlannerDelivery = {
  key: string
  po_id: string
  po_no: string
  open_order_id: string | null
  open_order_no: string | null
  date: string
  supplier_id: string
  supplier_name: string
  qty_kg: number
  open_kg: number
  received_kg: number
  status: "draft" | "waiting" | "approved" | "sent" | "confirmed" | "partly_received" | "received" | "overdue"
  status_label: string
  movable: boolean
  po_version: number
  lines: Array<{ item_id: string; item_code: string; item_name: string; qty_kg: number; open_kg: number; schedule_id: string }>
  unscheduled: boolean
}

export type PlannerShortage = { item_id: string; item_code: string; item_name: string; date: string; qty_kg: number; kind: "BELOW_ZERO" | "BELOW_MIN"; carried_by: number }

export type GradeCarrier = {
  open_order_id: string
  open_order_no: string
  open_order_line_id: string
  supplier_id: string
  supplier_name: string
  rate: number | null
  line_balance_kg: number | null
  balance_kg: number
  /** Kg still available for this grade: the line balance (when the grade has a qty) within the open PO balance. */
  available_kg?: number
}

export type PlannerGrade = {
  item_id: string
  item_code: string
  item_name: string
  material_class: string
  uom: string
  need_30: number
  stock_now: number
  qc_pending: number
  coming_30: number
  short_from: string | null
  short_qty: number | null
  carriers: GradeCarrier[]
  cheapest: GradeCarrier | null
  width_note: string
}

export type OpenOrderExcelRow = {
  open_po_no: string
  supplier_name: string
  item_code: string
  item_name: string
  rate: number | null
  qty_kg: number | null
  called_off_kg: number
  received_kg: number
  balance_kg: number | null
}

export type PlannerData = {
  today: string
  calendar: CalendarData
  open_orders: OpenOrderSummary[]
  deliveries: PlannerDelivery[]
  shortages: PlannerShortage[]
  grades: PlannerGrade[]
  spec_note: { count: number; text: string } | null
  excel: { open_orders: OpenOrderExcelRow[] }
}

export type PurchaseSettings = {
  plant_id: string
  open_po_prefix: string
  terms: string[]
  letterhead: { tagline: string; email: string; phone: string }
  version: number
  is_default: boolean
}

export type PoDocument = {
  kind: "OPEN" | "DATED" | "NORMAL"
  title: string
  letterhead: { name: string; tagline: string; address: string; gstin: string; email: string; phone: string }
  po_no: string
  po_date: string
  date_text: string
  against_open_po: string | null
  delivery_date: string | null
  delivery_text: string | null
  /** A normal PO's "Expected" line: the date, or "As agreed". */
  expected_text?: string | null
  vendor: { name: string; address: string; gstin: string; contact: string }
  contact_person: string | null
  lines: Array<{ sr: number; item: string; rows: [string, string]; rate_text: string; qty_text: string; amount_text: string; rate_needed: boolean }>
  total_qty_text: string
  total_amount_text: string
  terms: string[]
  special_instruction: string | null
  footer: string
  computer_generated: string
  deliveries: Array<{ date_text: string; item: string; qty_text: string; received_text: string; open_text: string; confirmation: string }>
  revision_no: number | null
  approval_text: string | null
  automatic_revision?: boolean
}

export type VendorOnTimeRow = {
  supplier_id: string
  supplier_name: string
  month: string
  month_label: string
  due: number
  on_time_in_full: number
  late: number
  short: number
  /** Nothing accepted by the grace day. */
  not_delivered?: number
  open: number
  unscheduled: number
  closed_early?: number
  moved?: number
  /** Past due but still a draft / waiting for the Owner: not counted. */
  not_approved?: number
  otif_pct: number | null
}

export type VendorOnTimeReport = { rows: VendorOnTimeRow[]; totals: Omit<VendorOnTimeRow, "supplier_id" | "supplier_name" | "month" | "month_label"> & Partial<Pick<VendorOnTimeRow, "month_label">>; rule: string; notes?: string[] }

export type OpenOrderListParams = { status?: string; q?: string; supplier_id?: string; item_id?: string; limit?: number; offset?: number }

const BASE = "/api/purchase/open-orders"
const plantHeader = (plantId?: string) => (plantId ? { headers: { "X-Plant-ID": plantId } } : undefined)

export const openOrdersApi = {
  list: async (params: OpenOrderListParams) => (await api.get<{ items: OpenOrderSummary[]; total: number; counts: OpenOrderCounts }>(BASE, { params })).data,
  get: async (id: string) => (await api.get<OpenOrderDetail>(`${BASE}/${id}`)).data,
  create: async (body: OpenOrderInput & { request_id: string }) => (await api.post<OpenOrderDetail>(BASE, body)).data,
  update: async (id: string, body: OpenOrderInput & { expected_version: number }) => (await api.put<OpenOrderDetail>(`${BASE}/${id}`, body)).data,
  approve: async (id: string, expected_version: number) => (await api.post<OpenOrderDetail>(`${BASE}/${id}/approve`, { expected_version })).data,
  reject: async (id: string, body: ReasonBody & { expected_version: number }) => (await api.post<OpenOrderDetail>(`${BASE}/${id}/reject`, body)).data,
  amend: async (id: string, body: AmendInput) => (await api.post<OpenOrderDetail>(`${BASE}/${id}/amend`, body)).data,
  shortClose: async (id: string, body: ReasonBody & { expected_version: number }) => (await api.post<OpenOrderDetail>(`${BASE}/${id}/short-close`, body)).data,
  cancel: async (id: string, body: ReasonBody & { expected_version: number }) => (await api.post<OpenOrderDetail>(`${BASE}/${id}/cancel`, body)).data,
  pdfUrl: (id: string) => downloadUrl(`${BASE}/${id}/pdf`),
  print: async (id: string) => (await api.get<PoDocument>(`${BASE}/${id}/print`)).data,
  releaseCheck: async (id: string, body: { lines: Array<{ open_order_line_id: string; qty_kg: number }>; exclude_po_id?: string }) =>
    (await api.post<ReleaseCheck>(`${BASE}/${id}/release-check`, body)).data,
  createDated: async (id: string, body: DatedOrderInput) => (await api.post<DatedOrderResult>(`${BASE}/${id}/dated-orders`, body)).data,
  reschedule: async (poId: string, body: ReasonBody & { expected_version: number; delivery_date: string }) =>
    (await api.post<DatedPurchaseOrder>(`${BASE}/dated/${poId}/reschedule`, body)).data,
  pullNext: async (poId: string, body: ReasonBody & { expected_version: number; open_order_line_id?: string }) =>
    (await api.post<{ purchase_order: DatedPurchaseOrder; moved: Array<{ from_po_id: string; from_po_no: string; item_code: string; qty_kg: number }>; message: string }>(`${BASE}/dated/${poId}/pull-next`, body)).data,
  vendorOnTime: async (params: { from: string; to: string; supplier_id?: string }) => (await api.get<VendorOnTimeReport>(`${BASE}/reports/vendor-on-time`, { params })).data,
  planner: async (params: { start: string; end: string; weeks: number }) => (await api.get<PlannerData>("/api/purchase/planner", { params })).data,
  settings: async (plantId?: string) => (await api.get<PurchaseSettings>("/api/purchase/settings", plantHeader(plantId))).data,
  saveSettings: async (body: { expected_version: number; open_po_prefix: string; terms: string[]; letterhead: PurchaseSettings["letterhead"] }, plantId?: string) =>
    (await api.put<PurchaseSettings>("/api/purchase/settings", body, plantHeader(plantId))).data,
  /** The client-format document of a normal or dated PO (GET /orders/{id}/print now carries `document`). */
  orderDocument: async (poId: string) => (await api.get<{ document?: PoDocument } & Record<string, any>>(`/api/purchase/orders/${poId}/print`)).data,
}

/** Words for an open PO's state: the server's label, with the approval state when it waits or was returned. */
export function openOrderStatusWord(row: Pick<OpenOrderSummary, "status" | "status_label" | "approval_state" | "expired">): string {
  if (row.status_label) return row.status_label
  if (row.status === "DRAFT" && row.approval_state === "PENDING") return "Waiting for the Owner"
  if (row.status === "DRAFT" && row.approval_state === "REJECTED") return "Returned"
  if (row.status === "ACTIVE" && row.expired) return "Expired"
  return { DRAFT: "Draft", ACTIVE: "Active", CLOSED: "Closed", CANCELLED: "Cancelled" }[row.status] || row.status
}

/** Tone for an open PO's status pill (the word is always written; colour only helps the eye). */
export function openOrderTone(row: Pick<OpenOrderSummary, "status" | "approval_state" | "expired">): "emerald" | "amber" | "rose" | "slate" | "cyan" {
  if (row.status === "ACTIVE") return row.expired ? "amber" : "emerald"
  if (row.status === "DRAFT") return row.approval_state === "PENDING" ? "amber" : row.approval_state === "REJECTED" ? "rose" : "cyan"
  return "slate"
}
