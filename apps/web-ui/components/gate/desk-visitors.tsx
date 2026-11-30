"use client"

/**
 * Gate desk, visitors waiting for the host's approval (30 Nov 2026, plan §10):
 * - the approval line ("Approved by Yash · 11:04", "Waiting for Stores · 4 min", "Declined: not available today");
 * - Let in (only once approved) with the escort: Guard takes to office (default), Host collects at gate, Goes alone
 *   (regular visitors only);
 * - while waiting: Call <host> (tel: link, mobiles from System › Users) and "Approved on phone" (logged by phone);
 *   the plant head may "Let in without approval…" with a reason;
 * - declined: "Tell visitor · close".
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CalendarClock, Check, LogIn, Phone, ShieldAlert } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import { bigSecondary, Pill, smallButton } from "@/components/gate/gate-ui"
import { Chip } from "@/components/inventory/stock-ui"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { useAuth } from "@/context/AuthContext"
import { ESCORT_WORDS, gateApi, type Escort, type GateVisit, type HostContact } from "@/lib/api-gate"
import { errorText } from "@/lib/stock-format"
import { cn } from "@/lib/utils"
import { approvalLine, clock } from "@/lib/visit-words"

type Notice = (n: { tone: "ok" | "error"; text: string }) => void

export function useHostContacts(enabled = true) {
  const { activePlant } = useAuth()
  return useQuery({ queryKey: ["gate", "host-contacts", activePlant], enabled: enabled && Boolean(activePlant && activePlant !== "ALL"), staleTime: 5 * 60_000,
    queryFn: () => gateApi.hostContacts().catch(() => [] as HostContact[]) })
}

/** Whom the watchman calls: the named host, or the people of the department host (up to three). */
export function contactsFor(visit: GateVisit, contacts: HostContact[] | undefined): HostContact[] {
  if (!contacts?.length) return []
  if (visit.host_user_id) return contacts.filter((row) => row.id === visit.host_user_id)
  if (visit.host_department) return contacts.filter((row) => row.department === visit.host_department).slice(0, 3)
  return []
}

export function useIsPlantHead() {
  const { user } = useAuth()
  const roles = new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  return roles.has("PlantManager") || roles.has("Owner") || roles.has("Admin")
}

export function ApprovalBadge({ visit }: { visit: GateVisit }) {
  const line = approvalLine(visit)
  if (!line) return null
  const tone = line.tone === "emerald" ? "bg-signal-emerald-soft text-signal-emerald-ink" : line.tone === "rose" ? "bg-signal-rose-soft text-signal-rose-ink" : "bg-signal-amber-soft text-signal-amber-ink"
  return <p data-testid="gate-approval-line" className={cn("mt-1.5 inline-flex max-w-full items-center gap-1.5 rounded-full px-2.5 py-1 text-[12.5px] font-semibold", tone)}>{line.text}</p>
}

/** "With Yash since 11:05" / "On the way out" for a visitor inside. */
export function InsideBadge({ visit }: { visit: GateVisit }) {
  if (visit.meeting_over_at) return <p className="mt-1.5 inline-flex rounded-full bg-signal-cyan-soft px-2.5 py-1 text-[12.5px] font-semibold text-signal-cyan-ink">On the way out · meeting over {clock(visit.meeting_over_at)}</p>
  if (visit.with_host_at) return <p className="mt-1.5 inline-flex rounded-full bg-signal-emerald-soft px-2.5 py-1 text-[12.5px] font-semibold text-signal-emerald-ink">With {visit.host_name?.split(" ")[0] || visit.host_department || "host"} since {clock(visit.with_host_at)}</p>
  if (visit.escort_label && (visit.flow ?? 1) >= 2) return <p className="mt-1 text-[12px] text-muted-foreground">{visit.escort_label}</p>
  return null
}

export function WaitingActions({ visit, contacts, onNotice, onDeny }: { visit: GateVisit; contacts: HostContact[] | undefined; onNotice: Notice; onDeny: () => void }) {
  const client = useQueryClient()
  const head = useIsPlantHead()
  const [escort, setEscort] = useState<Escort>((visit.approval_how === "AT_GATE" ? "HOST" : "GUARD"))
  const [phoneOpen, setPhoneOpen] = useState(false)
  const [overrideOpen, setOverrideOpen] = useState(false)
  useEffect(() => { setEscort(visit.escort || (visit.approval_how === "AT_GATE" ? "HOST" : "GUARD")) }, [visit.escort, visit.approval_how])
  const refresh = () => client.invalidateQueries({ queryKey: ["gate", "desk"] })
  const letIn = useMutation({
    mutationFn: () => gateApi.letIn(visit.id, visit.version, (visit.flow ?? 1) >= 2 ? { escort } : {}),
    onSuccess: (row) => { onNotice({ tone: "ok", text: `${row.visitor_name} let in${row.escort_label ? ` · ${row.escort_label}` : ""}. ${row.host_words} has been told.` }); void refresh() },
    onError: (error) => { onNotice({ tone: "error", text: errorText(error) }); void refresh() },
  })
  const close = useMutation({
    mutationFn: () => gateApi.closeDeclined(visit.id, visit.version),
    onSuccess: (row) => { onNotice({ tone: "ok", text: `${row.visitor_name}: visit closed (${row.deny_label}).` }); void refresh() },
    onError: (error) => onNotice({ tone: "error", text: errorText(error) }),
  })
  const callable = useMemo(() => contactsFor(visit, contacts), [visit.host_user_id, visit.host_department, contacts]) // eslint-disable-line react-hooks/exhaustive-deps
  const waiting = visit.approval_status === "PENDING" || visit.approval_status === "WAITING"
  const declined = visit.approval_status === "DECLINED"

  return (
    <div className="mt-3 space-y-2">
      {visit.can_let_in ? (
        <>
          {(visit.flow ?? 1) >= 2 ? (
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Escort">
              {(["GUARD", "HOST", "ALONE"] as Escort[]).filter((key) => key !== "ALONE" || visit.regular).map((key) => (
                <Pill key={key} active={escort === key} onClick={() => setEscort(key)} testId={`gate-escort-${key}`}>{ESCORT_WORDS[key]}</Pill>
              ))}
            </div>
          ) : null}
          <div className="flex flex-wrap justify-end gap-2">
            <button className={cn(smallButton, "border border-border bg-card text-signal-rose-ink")} onClick={onDeny} data-testid="gate-deny">Deny</button>
            <button className={cn(smallButton, "bg-primary text-primary-foreground")} disabled={letIn.isPending} onClick={() => letIn.mutate()} data-testid="gate-let-in"><LogIn className="h-4 w-4" /> Let in</button>
          </div>
        </>
      ) : declined ? (
        <div className="flex flex-wrap justify-end gap-2">
          {head ? <button className={cn(smallButton, "border border-border bg-card")} onClick={() => setOverrideOpen(true)} data-testid="gate-override"><ShieldAlert className="h-4 w-4" /> Let in anyway…</button> : null}
          <button className={cn(smallButton, "bg-primary text-primary-foreground")} disabled={close.isPending} onClick={() => close.mutate()} data-testid="gate-close-declined">Tell visitor · close</button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-end gap-2">
          {callable.map((contact) => (
            <a key={contact.id} href={`tel:+91${contact.mobile}`} className={cn(smallButton, "border border-border bg-card")} data-testid="gate-call-host"><Phone className="h-4 w-4" /> Call {contact.name.split(" ")[0]}</a>
          ))}
          {waiting ? <button className={cn(smallButton, "border border-border bg-card")} onClick={() => setPhoneOpen(true)} data-testid="gate-phone-approval"><Check className="h-4 w-4" /> Approved on phone</button> : null}
          {head ? <button className={cn(smallButton, "border border-border bg-card")} onClick={() => setOverrideOpen(true)} data-testid="gate-override"><ShieldAlert className="h-4 w-4" /> Let in without approval…</button> : null}
          <button className={cn(smallButton, "border border-border bg-card text-signal-rose-ink")} onClick={onDeny} data-testid="gate-deny">Deny</button>
          <button className={cn(smallButton, "bg-primary/40 text-primary-foreground")} disabled title="Let in opens once the host approves" aria-label="Let in (waiting for the host's approval)">
            <LogIn className="h-4 w-4" /> Let in
          </button>
        </div>
      )}
      {!callable.length && waiting && !visit.can_let_in ? <p className="text-right text-[12px] text-muted-foreground">No mobile saved for {visit.host_words}. Add it in System › Users.</p> : null}
      <PhoneApprovalDialog visit={phoneOpen ? visit : null} contacts={callable} onClose={() => setPhoneOpen(false)} onNotice={onNotice} />
      <OverrideDialog visit={overrideOpen ? visit : null} escort={escort} onClose={() => setOverrideOpen(false)} onNotice={onNotice} />
    </div>
  )
}

function PhoneApprovalDialog({ visit, contacts, onClose, onNotice }: { visit: GateVisit | null; contacts: HostContact[]; onClose: () => void; onNotice: Notice }) {
  const client = useQueryClient()
  const names = useMemo(() => {
    const list = contacts.map((row) => row.name)
    if (visit?.host_name && !list.includes(visit.host_name)) list.unshift(visit.host_name)
    return list
  }, [contacts, visit?.host_name])
  const [name, setName] = useState("")
  const [how, setHow] = useState<"SEND_IN" | "AT_GATE">("SEND_IN")
  const [error, setError] = useState("")
  const namesRef = useRef(names)
  namesRef.current = names
  // Reset only when the dialog opens for a visit (the desk refreshes every 10 s; typing must not be wiped).
  const openId = visit?.id
  useEffect(() => { if (openId) { setName(namesRef.current[0] || ""); setHow("SEND_IN"); setError("") } }, [openId])
  const save = useMutation({
    mutationFn: () => gateApi.phoneApproval(visit!.id, { host_name: name.trim() || undefined, how, expected_version: visit!.version }),
    onSuccess: (row) => { onNotice({ tone: "ok", text: `Approved on phone by ${row.approved_by_name}. Let ${row.visitor_name} in.` }); void client.invalidateQueries({ queryKey: ["gate", "desk"] }); onClose() },
    onError: (err) => setError(errorText(err)),
  })
  return (
    <Dialog open={Boolean(visit)} onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="max-w-md">
        <DialogTitle>Approved on phone</DialogTitle>
        <DialogDescription>Only after you called and the host said yes. It is saved with the time and &quot;by phone&quot;.</DialogDescription>
        <div className="space-y-3">
          <label className="block text-[13px] font-semibold text-foreground/85">Who said yes
            <input list="gate-phone-hosts" className="mt-1.5 h-12 w-full rounded-xl border border-input bg-card px-3.5 text-[15px]" value={name} onChange={(event) => setName(event.target.value)} data-testid="gate-phone-host" />
            <datalist id="gate-phone-hosts">{names.map((value) => <option key={value} value={value} />)}</datalist>
          </label>
          <div className="flex flex-wrap gap-2">
            <Pill active={how === "SEND_IN"} onClick={() => setHow("SEND_IN")}>Send in</Pill>
            <Pill active={how === "AT_GATE"} onClick={() => setHow("AT_GATE")}>Host comes to the gate</Pill>
          </div>
          {error ? <p role="alert" className="text-[13px] text-signal-rose-ink">{error}</p> : null}
          <div className="flex justify-end gap-2">
            <button className={bigSecondary} onClick={onClose}>Back</button>
            <button className={cn(bigSecondary, "border-primary bg-primary text-primary-foreground hover:bg-primary/90")} disabled={save.isPending || name.trim().length < 2} onClick={() => save.mutate()} data-testid="gate-phone-confirm">Save approval</button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function OverrideDialog({ visit, escort, onClose, onNotice }: { visit: GateVisit | null; escort: Escort; onClose: () => void; onNotice: Notice }) {
  const client = useQueryClient()
  const reason = useReasonChoice("VISIT_OVERRIDE", undefined, { enabled: Boolean(visit) })
  const [error, setError] = useState("")
  const save = useMutation({
    mutationFn: () => gateApi.letIn(visit!.id, visit!.version, { escort, override_code: reason.value.code, override_note: reason.value.note || undefined }),
    onSuccess: (row) => { reason.reset(); setError(""); onNotice({ tone: "ok", text: `${row.visitor_name} let in without the host's approval (logged).` }); void client.invalidateQueries({ queryKey: ["gate", "desk"] }); onClose() },
    onError: (err) => setError(errorText(err)),
  })
  return (
    <Dialog open={Boolean(visit)} onOpenChange={(open) => { if (!open) { reason.reset(); setError(""); onClose() } }}>
      <DialogContent className="max-w-md">
        <DialogTitle>Let {visit?.visitor_name} in without approval?</DialogTitle>
        <DialogDescription>For the plant head. The reason is saved on the visit and in the gate register.</DialogDescription>
        <ReasonPicker category="VISIT_OVERRIDE" value={reason.value} onChange={reason.setValue} showErrors={reason.touched} compact testIdPrefix="gate:override" />
        {error ? <p role="alert" className="text-[13px] text-signal-rose-ink">{error}</p> : null}
        <div className="flex justify-end gap-2">
          <button className={bigSecondary} onClick={onClose}>Back</button>
          <button className={cn(bigSecondary, "border-primary bg-primary text-primary-foreground hover:bg-primary/90")} disabled={save.isPending} onClick={() => { if (reason.validate()) save.mutate() }} data-testid="gate-override-confirm">Let in</button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** Invites for today not used yet: the watchman knows who is coming. */
export function ExpectedToday({ visits }: { visits: GateVisit[] | undefined }) {
  if (!visits?.length) return null
  return (
    <section className="space-y-2" data-testid="gate-expected">
      <h2 className="flex items-center gap-2 text-[15px] font-semibold">Expected today <Chip tone="emerald">{visits.length}</Chip></h2>
      {visits.map((visit) => (
        <article key={visit.id} className="flex items-start gap-3 rounded-2xl border border-border bg-card p-3 shadow-sm">
          <CalendarClock className="mt-0.5 h-5 w-5 shrink-0 text-signal-emerald-ink" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="text-[15px] font-semibold text-foreground">{visit.visitor_name}{visit.people > 1 ? ` · ${visit.people} people` : ""}</p>
            <p className="text-[13px] text-muted-foreground">{[visit.company, visit.purpose_label].filter(Boolean).join(" · ")}</p>
            <p className="text-[13px] text-foreground/85">{visit.window_start}–{visit.window_end} · pre-approved by {visit.invited_by_name || visit.host_words}</p>
          </div>
        </article>
      ))}
      <p className="text-[12px] text-muted-foreground">Scan their pass QR when they arrive. It works only on its day and time, once.</p>
    </section>
  )
}
