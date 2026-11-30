/**
 * Plain words for a visit's approval state (30 Nov 2026), shared by the gate desk and My visitors:
 * "Approved by Yash · 11:04", "Waiting for Stores · 4 min", "Host says wait 10 min", "Declined: not available today".
 */
import type { ApprovalFields } from "@/lib/api-gate"
import { personLabel } from "@/lib/people"

export function toDate(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`)
  return Number.isFinite(date.getTime()) ? date : null
}

export function clock(value: string | null | undefined): string {
  const date = toDate(value)
  return date ? date.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) : ""
}

export function minutesSince(value: string | null | undefined, now = Date.now()): number {
  const date = toDate(value)
  return date ? Math.max(0, Math.floor((now - date.getTime()) / 60000)) : 0
}

export function sinceWords(value: string | null | undefined, now = Date.now()): string {
  const minutes = minutesSince(value, now)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`
}

/** "2 Dec 2026" from an ISO day. */
export function dayWords(value: string | null | undefined): string {
  if (!value) return ""
  const [y, m, d] = value.split("-").map(Number)
  const date = new Date(Date.UTC(y, (m || 1) - 1, d || 1))
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })
}

type Approvable = Partial<ApprovalFields> & { status?: string; host_words?: string; host_name?: string | null; host_department?: string | null; arrived_at?: string | null }

export type ApprovalLine = { tone: "amber" | "emerald" | "rose" | "slate"; text: string }

/** The one line under a visitor waiting at the gate. */
export function approvalLine(visit: Approvable, now = Date.now()): ApprovalLine | null {
  if (!visit.needs_approval || (visit.flow ?? 1) < 2) return null
  const host = visit.host_name || visit.host_department || visit.host_words || "the host"
  switch (visit.approval_status) {
    case "APPROVED": {
      const who = visit.approved_by_name || personLabel(visit.approved_by, host)
      if (visit.approval_channel === "INVITE") return { tone: "emerald", text: `Pre-approved by ${who}${visit.window_words ? ` · ${visit.window_words}` : ""}` }
      if (visit.approval_channel === "PHONE") return { tone: "emerald", text: `Approved on phone by ${who} · ${clock(visit.approved_at)}` }
      if (visit.approval_channel === "OVERRIDE") return { tone: "emerald", text: `Let in by plant head (${personLabel(visit.approved_by)}) · ${visit.override_reason || "override"}` }
      return { tone: "emerald", text: `Approved by ${who} · ${clock(visit.approved_at)}${visit.approval_how === "AT_GATE" ? " · coming to the gate" : ""}` }
    }
    case "WAITING": {
      const until = toDate(visit.wait_until)
      const over = until ? until.getTime() <= now : false
      return { tone: "amber", text: over ? `Wait of ${visit.wait_minutes} min is over · ask ${host} again` : `Host says wait ${visit.wait_minutes} min (till ${clock(visit.wait_until)})` }
    }
    case "DECLINED":
      return { tone: "rose", text: `Declined: ${(visit.decline_label || "no reason").toLowerCase()}${visit.decline_note ? ` · ${visit.decline_note}` : ""}` }
    case "PENDING":
      return { tone: "amber", text: `Waiting for ${host} · ${sinceWords(visit.arrived_at, now)}` }
    default:
      return null
  }
}

/** WhatsApp share link (sent from the host's own phone; no paid service). */
export function whatsappLink(text: string): string {
  return `https://wa.me/?text=${encodeURIComponent(text)}`
}

export function inviteMessage(visit: { visitor_name: string; expected_date: string | null; window_start: string | null; window_end: string | null; gate_name: string | null; host_name: string | null }, passUrl: string): string {
  const when = `${dayWords(visit.expected_date)}, ${visit.window_start || ""}–${visit.window_end || ""}`
  return `Hello ${visit.visitor_name}, your visit to Hari Om is confirmed for ${when}. Show this pass at ${visit.gate_name || "the gate"}: ${passUrl}\nIt works once, on that day and time.${visit.host_name ? ` – ${visit.host_name}` : ""}`
}
