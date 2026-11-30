/**
 * Gate module API (6 Nov 2026): /api/gate/* (signed in) and /api/public/visit/* (the visitor's phone, no login).
 * Not re-exported from lib/api.ts (keeps the shared file small); import from here.
 */
import { api, downloadUrl } from "@/lib/api"
import type { VaultDocument } from "@/lib/api-documents"

export type GateDirection = "IN" | "OUT" | "BOTH"
export type Gate = {
  id: string; plant_id: string; code: string; name: string; direction: GateDirection; active: boolean; version: number
  token_rotated_at: string | null; token_rotated_by: string | null; created_at: string | null
  qr_token?: string; public_path?: string
}
export type GateSettings = {
  plant_id: string; gate_close_time: string; visitor_retention_days: number; version: number
  /** Host approval (30 Nov 2026): remind + department after, plant head after (minutes). */
  remind_minutes?: number; escalate_minutes?: number
  /** null = default (every purpose needs approval except Delivery); else purpose codes that need no approval. */
  approval_off_purposes?: string[] | null
  safety_rules_en?: string; safety_rules_hi?: string
  defaults: { gate_close_time: string; visitor_retention_days: number; remind_minutes?: number; escalate_minutes?: number; safety_rules_en?: string; safety_rules_hi?: string }
}

export type EntryStatus = "AT_GATE" | "WITH_STORES" | "WITH_ACCOUNTS" | "LINKED" | "FILED" | "OUT" | "VOID"
export type GateEntry = {
  id: string; entry_no: string; plant_id: string; kind: "BILL_IN" | "GOODS_OUT"; direction: "IN" | "OUT"
  gate_id: string | null; gate_name: string | null; category_code: string | null; category_label: string | null
  route: "STORES" | "ACCOUNTS" | "DISPATCH"; status: EntryStatus; status_label: string
  vehicle_no: string | null; party_id: string | null; party_text: string | null; note: string | null
  receipt_id: string | null; grn_no: string | null; dispatch_ref: string | null
  /** Goods out: the challans Store linked the photos to (the first one picked leads), each with its Tally bill no. */
  dispatch_refs?: string[]; links?: GoneOutLinkRow[]
  bill_no: string | null; bill_date: string | null; bill_amount: number | null; cost_head_code: string | null; cost_head_label: string | null
  filed_by: string | null; filed_at: string | null; linked_by: string | null; linked_at: string | null
  created_by: string; created_at: string | null; version: number; documents: VaultDocument[]; document_count: number
  history: Array<{ at: string; by: string; action: string; [key: string]: any }>; waiting_hours: number | null
  /** Goods out: which of the two photos (Tally bill, challan) are not in the vault yet. The truck is never held for it. */
  photos_missing?: string[]
  /** Every saved photo of the entry, also those this login may not open. */
  photo_count?: number
}

export type GoneOutLinkRow = { dispatch_ref: string; tally_bill_no: string | null; tally_bill_date: string | null; linked_by: string | null; linked_at: string | null; out_at: string | null }
/** A challan with no gate-out photo linked yet (Store's link screen). */
export type ChallanToLink = {
  dispatch_ref: string; items: Array<{ item_code: string; item_name: string; uom: string; qty: number }>; qty_total: number
  posted_at: string | null; posted_day: string | null; same_day: boolean; tally_bill_no: string | null; tally_bill_date: string | null; version: number | null
}

export type VisitStatus = "EXPECTED" | "ARRIVED" | "IN" | "OUT" | "DENIED" | "NO_SHOW" | "CANCELLED"
export type HostReply = "SEND_IN" | "WAIT" | "NOT_AVAILABLE"
export type ApprovalStatus = "PENDING" | "WAITING" | "APPROVED" | "DECLINED"
export type Escort = "GUARD" | "HOST" | "ALONE"
export const ESCORT_WORDS: Record<Escort, string> = { GUARD: "Guard takes to office", HOST: "Host collects at gate", ALONE: "Goes alone" }

/** Host approval fields on every visit row (30 Nov 2026). flow 1 = a visit from before the change (no approval). */
export type ApprovalFields = {
  flow: number; needs_approval: boolean; approval_status: ApprovalStatus | null; approval_label: string | null
  approval_how: "SEND_IN" | "AT_GATE" | null; approval_channel: "APP" | "PHONE" | "OVERRIDE" | "INVITE" | null
  approved_by: string | null; approved_by_name: string | null; approved_at: string | null; override_reason: string | null
  wait_minutes: number | null; wait_until: string | null
  decline_code: string | null; decline_label: string | null; decline_note: string | null; declined_by: string | null; declined_by_name: string | null; declined_at: string | null
  escort: Escort | null; escort_label: string | null; with_host_at: string | null; with_host_by: string | null; meeting_over_at: string | null; meeting_over_by: string | null
  safety_ack_at: string | null; expected_date: string | null; window_start: string | null; window_end: string | null; window_words: string | null
  invited_by: string | null; invited_by_name: string | null; can_let_in: boolean; waiting_minutes: number | null; escalated: boolean
}
export type GateVisit = {
  id: string; visit_no: string; status: VisitStatus; status_label: string; gate_id: string; gate_name: string | null
  visitor_name: string; company: string | null; purpose_code: string; purpose_label: string; purpose_note: string | null
  host_user_id: string | null; host_name: string | null; host_department: string | null; host_words: string
  people: number; vehicle_no: string | null; source: "SELF" | "DESK"
  arrived_at: string | null; in_at: string | null; in_by: string | null; out_at: string | null; out_by: string | null
  denied_by: string | null; deny_code: string | null; deny_label: string | null; deny_note: string | null
  host_reply: HostReply | null; host_reply_label: string | null; host_reply_by: string | null; host_reply_at: string | null
  version: number; created_by: string; visits_count: number | null; overstay: boolean; has_photo: boolean
  mobile: string | null; photo_url: string | null
  /** 3 or more earlier visits: "Goes alone" may be picked. */
  regular?: boolean
  events?: Array<{ at: string; by: string; action: string; [key: string]: any }>
} & Partial<ApprovalFields>

/** What a host sees on My visitors: never the visitor's mobile or photo. */
export type HostVisit = {
  id: string; visit_no: string; status: VisitStatus; status_label: string; gate_name: string | null; visitor_name: string; company: string | null
  purpose_label: string; purpose_note: string | null; people: number; host_words: string; host_name: string | null; host_department: string | null
  source: "SELF" | "DESK" | "INVITE"; arrived_at: string | null; in_at: string | null; out_at: string | null; version: number
  can_answer: boolean; can_mark_with_me: boolean; can_mark_meeting_over: boolean; can_cancel: boolean; invited_by_me: boolean; pass_path?: string
} & ApprovalFields

export type MyVisitors = {
  waiting: HostVisit[]; expected: HostVisit[]; upcoming: HostVisit[]; inside: HostVisit[]; earlier: HostVisit[]
  counts: { waiting: number; needs_answer: number; expected: number; inside: number }
  gates: Array<{ id: string; name: string }>; settings: { remind_minutes: number; escalate_minutes: number }; server_time: string
}

export type InviteForm = {
  request_id: string; name: string; mobile: string; company?: string; expected_date: string; window_start: string; window_end: string
  purpose_code: string; purpose_note?: string; people: number; vehicle_no?: string; gate_id?: string
}

export type HostContact = { id: string; name: string; department: string | null; department_key: string | null; mobile: string }
export type HostAnswer = { ok: boolean; message: string; visit: HostVisit }

export type LeavingRow = {
  dispatch_ref: string; items: Array<{ item_code: string; item_name: string; uom: string; qty: number }>; qty_total: number
  posted_at: string | null; posted_day: string | null; carried_over: boolean; job_card_ids: string[]
  tally_bill_no: string | null; tally_bill_date: string | null; vehicle_no: string | null; out: boolean; out_at: string | null; gate_entry_id: string | null
}

export type GateDesk = {
  gate: Gate; settings: GateSettings
  counts: { waiting: number; inside: number; people_inside: number; overstay: number; bills_today: number; vehicles_today: number; leaving: number; out_today: number; to_link?: number; awaiting_approval?: number; expected?: number }
  waiting: GateVisit[]; inside: GateVisit[]; vehicles: GateEntry[]
  /** Invites for today not used yet (30 Nov 2026). */
  expected?: GateVisit[]
  today: { entries: GateEntry[]; visits: GateVisit[] }
  /** Goods out today still waiting for a photo upload (Tally bill / challan). */
  photos_pending?: Array<{ entry_id: string; entry_no: string; dispatch_ref: string | null; missing: string[] }>
  server_time: string
}

export type Host = { id: string; name: string; department: string | null; department_key: string | null }
export type HostList = { items: Host[]; departments: Array<{ key: string; label: string }> }
export type DispatchGateStatus = {
  tally_bill_no: string | null; tally_bill_date: string | null; out: boolean; out_at: string | null; vehicle_no: string | null; version: number
  gate_entry_id: string | null; photos_missing?: string[]
  /** A goods-out gate photo is linked to this challan (by Store); out_at is when the watchman took it. */
  linked?: boolean; linked_by?: string | null; linked_at?: string | null; gate_entry_no?: string | null; gate_entry_version?: number | null
}

export type HistoryRow = {
  type: "VISITOR" | "BILL_IN" | "GOODS_OUT"; type_label: string; id: string; no: string; at: string | null; gate: string | null
  status: string; status_label: string; name: string | null; company: string | null; mobile: string | null; vehicle_no: string | null
  detail: string | null; host: string | null; people: number | null; in_at: string | null; out_at: string | null; reference: string; by: string | null; amount?: number | null; photos_missing?: string[]
}
export type HistoryFilters = { date_from?: string; date_to?: string; gate_id?: string; type?: string; status?: string; q?: string; limit?: number; offset?: number }

export type VisitForm = {
  request_id: string; mobile: string; name: string; company?: string; purpose_code: string; purpose_note?: string
  people: number; vehicle_no?: string; host_user_id?: string | null; host_department_key?: string | null
  /** "I will follow the plant's safety rules" (30 Nov 2026). */
  safety_ack?: boolean
}

const clean = (params: Record<string, any>) => Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== ""))

export const gateApi = {
  gates: (includeInactive = false) => api.get<{ items: Gate[] }>("/api/gate/gates", { params: { include_inactive: includeInactive } }).then((r) => r.data.items),
  createGate: (body: { code: string; name: string; direction: GateDirection }) => api.post<Gate>("/api/gate/gates", body).then((r) => r.data),
  updateGate: (id: string, body: { expected_version: number; name?: string; direction?: GateDirection; active?: boolean }) => api.patch<Gate>(`/api/gate/gates/${id}`, body).then((r) => r.data),
  rotateToken: (id: string, expected_version: number) => api.post<Gate>(`/api/gate/gates/${id}/rotate-token`, { expected_version }).then((r) => r.data),
  settings: () => api.get<GateSettings>("/api/gate/settings").then((r) => r.data),
  saveSettings: (body: { gate_close_time: string; visitor_retention_days: number; expected_version: number }) => api.put<GateSettings>("/api/gate/settings", body).then((r) => r.data),

  desk: (gateId: string) => api.get<GateDesk>("/api/gate/desk", { params: { gate_id: gateId } }).then((r) => r.data),
  leavingToday: () => api.get<{ items: LeavingRow[] }>("/api/gate/leaving-today").then((r) => r.data.items),
  vendors: (q?: string) => api.get<{ items: Array<{ id: string; name: string }> }>("/api/gate/vendors", { params: clean({ q }) }).then((r) => r.data.items),
  hosts: (q?: string) => api.get<HostList>("/api/gate/hosts", { params: clean({ q }) }).then((r) => r.data),

  billIn: (body: { request_id: string; gate_id: string; category_code: string; vendor_id?: string; vendor_name?: string; vehicle_no?: string; note?: string }) =>
    api.post<{ created: boolean; entry: GateEntry; document_kind?: string }>("/api/gate/entries", body).then((r) => r.data),
  entry: (id: string) => api.get<GateEntry>(`/api/gate/entries/${id}`).then((r) => r.data),
  recategorise: (id: string, body: { category_code: string; category_note?: string; expected_version: number }) => api.post<GateEntry>(`/api/gate/entries/${id}/category`, body).then((r) => r.data),
  atTheGate: () => api.get<{ items: GateEntry[] }>("/api/gate/at-the-gate").then((r) => r.data.items),
  linkReceipt: (id: string, body: { receipt_id: string; expected_version?: number }) => api.post<GateEntry>(`/api/gate/entries/${id}/link-receipt`, body).then((r) => r.data),
  receiptEntries: (receiptIds: string[]) => api.get<{ items: Record<string, Array<{ id: string; entry_no: string; linked_at: string | null }>> }>("/api/gate/receipt-entries", { params: { receipt_ids: receiptIds.join(",") } }).then((r) => r.data.items),
  bills: (tab: "TO_FILE" | "FILED" | "ALL", q?: string) => api.get<{ items: GateEntry[]; counts: { TO_FILE: number; FILED: number } }>("/api/gate/bills", { params: clean({ tab, q }) }).then((r) => r.data),
  fileBill: (id: string, body: { expected_version: number; party_name: string; bill_no: string; bill_date: string; amount: string; cost_head_code: string; cost_head_note?: string }) =>
    api.post<GateEntry>(`/api/gate/entries/${id}/file`, body).then((r) => r.data),

  walkIn: (body: VisitForm & { gate_id: string; let_in?: boolean }) => api.post<{ created: boolean; visit: GateVisit; pass_code: string; waiting_for_host?: boolean }>("/api/gate/visits", body).then((r) => r.data),
  letIn: (id: string, expected_version?: number, extra: { escort?: Escort; override_code?: string; override_note?: string } = {}) =>
    api.post<GateVisit>(`/api/gate/visits/${id}/in`, { expected_version, ...extra }).then((r) => r.data),
  /** In or out (30 Nov 2026): an invite in its window → at the gate; inside → out; a used pass is refused. */
  scan: (code: string) => api.post<{ action: "ARRIVED" | "WAITING" | "OUT"; visit: GateVisit; message: string }>("/api/gate/visits/scan", { code }).then((r) => r.data),
  phoneApproval: (id: string, body: { host_name?: string; how?: "SEND_IN" | "AT_GATE"; expected_version?: number }) => api.post<GateVisit>(`/api/gate/visits/${id}/phone-approval`, body).then((r) => r.data),
  closeDeclined: (id: string, expected_version?: number) => api.post<GateVisit>(`/api/gate/visits/${id}/close-declined`, { expected_version }).then((r) => r.data),
  hostContacts: () => api.get<{ items: HostContact[] }>("/api/gate/host-contacts").then((r) => r.data.items),
  saveVisitorRules: (body: { remind_minutes: number; escalate_minutes: number; approval_off_purposes: string[] | null; safety_rules_en?: string; safety_rules_hi?: string; expected_version: number }, plantId?: string) =>
    api.put<GateSettings>("/api/gate/settings/visitors", body, plantId ? { headers: { "X-Plant-ID": plantId } } : undefined).then((r) => r.data),

  // Host side (30 Nov 2026): My visitors, the answers, invites.
  myVisitors: () => api.get<MyVisitors>("/api/gate/my-visitors").then((r) => r.data),
  approve: (id: string, how: "SEND_IN" | "AT_GATE" = "SEND_IN") => api.post<HostAnswer>(`/api/gate/visits/${id}/approve`, { how }).then((r) => r.data),
  askToWait: (id: string, minutes: 10 | 20 | 30) => api.post<HostAnswer>(`/api/gate/visits/${id}/wait`, { minutes }).then((r) => r.data),
  decline: (id: string, body: { reason_code: string; reason_note?: string }) => api.post<HostAnswer>(`/api/gate/visits/${id}/decline`, body).then((r) => r.data),
  withHost: (id: string) => api.post<HostAnswer>(`/api/gate/visits/${id}/with-host`, {}).then((r) => r.data),
  meetingOver: (id: string) => api.post<HostAnswer>(`/api/gate/visits/${id}/meeting-over`, {}).then((r) => r.data),
  invite: (body: InviteForm) => api.post<{ created: boolean; visit: HostVisit; pass_path: string; message: string }>("/api/gate/invites", body).then((r) => r.data),
  cancelInvite: (id: string) => api.post<HostAnswer>(`/api/gate/invites/${id}/cancel`, {}).then((r) => r.data),
  deny: (id: string, body: { reason_code: string; reason_note?: string; expected_version?: number }) => api.post<GateVisit>(`/api/gate/visits/${id}/deny`, body).then((r) => r.data),
  out: (id: string) => api.post<GateVisit>(`/api/gate/visits/${id}/out`, {}).then((r) => r.data),
  scanOut: (code: string) => api.post<{ action: "OUT" | "WAITING"; visit: GateVisit }>("/api/gate/visits/scan-out", { code }).then((r) => r.data),
  setVisitPhoto: (id: string, documentId: string) => api.post<GateVisit>(`/api/gate/visits/${id}/photo`, { document_id: documentId }).then((r) => r.data),

  /** Watchman: photos (sent next through the vault outbox) and the vehicle no. only. Store links it later. */
  goodsOut: (body: { request_id: string; gate_id: string; vehicle_no: string }) =>
    api.post<{ created: boolean; entry: GateEntry; document_kinds: string[] }>("/api/gate/goods-out", body).then((r) => r.data),
  goneOut: () => api.get<{ items: GateEntry[] }>("/api/gate/gone-out").then((r) => r.data.items),
  challansToLink: (params: { entry_id?: string; q?: string }) => api.get<{ items: ChallanToLink[]; day: string }>("/api/gate/gone-out/challans", { params: clean(params) }).then((r) => r.data),
  linkGoneOut: (id: string, body: { expected_version?: number; links: Array<{ dispatch_ref: string; tally_bill_no: string; tally_bill_date?: string }> }) =>
    api.post<GateEntry>(`/api/gate/gone-out/${id}/link`, body).then((r) => r.data),
  unlinkGoneOut: (id: string, body: { expected_version: number; reason_code: string; reason_note?: string; dispatch_ref?: string }) =>
    api.post<GateEntry>(`/api/gate/gone-out/${id}/unlink`, body).then((r) => r.data),
  dispatchStatus: (refs: string[]) => api.get<{ items: Record<string, DispatchGateStatus> }>("/api/gate/dispatch-status", { params: { refs: refs.join(",") } }).then((r) => r.data.items),
  setTally: (body: { dispatch_ref: string; tally_bill_no: string; tally_bill_date?: string; expected_version?: number }) => api.put<DispatchGateStatus>("/api/gate/dispatch/tally", body).then((r) => r.data),

  history: (filters: HistoryFilters) => api.get<{ items: HistoryRow[]; total: number; counts: Record<string, number>; date_from: string; date_to: string; truncated: boolean }>("/api/gate/history", { params: clean(filters as any) }).then((r) => r.data),
  historyCsvUrl: (filters: HistoryFilters) => downloadUrl(`/api/gate/history/export.csv?${new URLSearchParams(clean({ ...filters, limit: undefined, offset: undefined }) as any).toString()}`),
}

/** The visitor's phone: plain fetch, no session, no plant header. */
async function publicCall<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/public/visit/${path}`, { cache: "no-store", credentials: "omit", ...init })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = data && typeof data.detail === "string" ? data.detail : response.status === 429 ? "Too many tries. Wait a minute and try again." : "Something went wrong. Try again, or speak to the watchman at the gate."
    const error = new Error(detail) as Error & { status?: number }
    error.status = response.status
    throw error
  }
  return data as T
}

export type PassStage = "EXPECTED" | "AT_GATE" | "WAITING_APPROVAL" | "ASKED_TO_WAIT" | "APPROVED" | "DECLINED" | "INSIDE" | "WITH_HOST" | "MEETING_OVER"
  | "OUT" | "DENIED" | "NO_SHOW" | "CANCELLED"
export type PublicPass = {
  visit_no: string; status: VisitStatus; status_label: string; visitor_name: string; company: string | null; purpose_label: string
  host_words: string; people: number; gate_name: string | null; arrived_at: string | null; in_at: string | null; out_at: string | null
  host_reply: HostReply | null; host_reply_label: string | null; deny_label: string | null; has_photo: boolean; photo_allowed: boolean
  /** Null once the pass is dead (out, denied, expired, cancelled): the QR is not shown any more. */
  pass_code: string | null
  // 30 Nov 2026 (older servers leave these out)
  stage?: PassStage; flow?: number; approval_status?: ApprovalStatus | null; approved_at?: string | null; approved_by_host?: boolean
  approval_how?: "SEND_IN" | "AT_GATE" | null; wait_minutes?: number | null; wait_until?: string | null; decline_label?: string | null
  escort?: Escort | null; with_host_at?: string | null; meeting_over_at?: string | null; invite?: boolean; window_words?: string | null
  expected_date?: string | null; window_start?: string | null; window_end?: string | null; server_time?: string
}

export const publicVisitApi = {
  form: (token: string) => publicCall<{ gate_name: string; purposes: Array<{ code: string; label: string }>; safety_rules_en?: string | null; safety_rules_hi?: string | null }>(encodeURIComponent(token)),
  hosts: (token: string, q: string) => publicCall<HostList>(`${encodeURIComponent(token)}/hosts?q=${encodeURIComponent(q)}`),
  lookup: (token: string, mobile: string) => publicCall<{ known: boolean; name?: string | null; company?: string | null }>(`${encodeURIComponent(token)}/lookup`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mobile }),
  }),
  checkIn: (token: string, body: VisitForm) => publicCall<{ created: boolean; pass_token: string; pass: PublicPass }>(encodeURIComponent(token), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }),
  pass: (passToken: string) => publicCall<PublicPass>(`pass/${encodeURIComponent(passToken)}`),
  photo: (passToken: string, blob: Blob) => {
    const form = new FormData()
    form.append("file", blob, "visitor.jpg")
    return publicCall<PublicPass>(`pass/${encodeURIComponent(passToken)}/photo`, { method: "POST", body: form })
  },
}

export { dispatchRefFromScan, isMobile, mobileDigits, passTokenFromScan } from "@/lib/gate-scan"

export const MATERIAL_CATEGORY = "GB-MATERIAL"
export const GATE_STORAGE_KEY = "hariom_gate_id_v1"
