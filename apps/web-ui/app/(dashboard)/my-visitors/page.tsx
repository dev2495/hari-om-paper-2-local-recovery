"use client"

/**
 * My visitors (30 Nov 2026, plan §10): every signed-in user except a Watchman-only login. Phone first.
 * Waiting for me (Approve, send in / I'll come to the gate / Wait 10·20·30 / Decline…), Expected today (my
 * invites, Share on WhatsApp), Inside (Visitor with me, Meeting over), Coming up and Earlier today, and
 * + Invite a visitor. A host sees the visitor's name, company, purpose and people, never the mobile or photo.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CalendarClock, Check, Clock3, Copy, DoorOpen, Loader2, MessageCircle, Plus, RefreshCw, UserRound, Users, X } from "lucide-react"
import { useSearchParams } from "next/navigation"
import { Suspense, useEffect, useMemo, useRef, useState } from "react"

import { bigPrimary, input, Label, orderCodes, Pill } from "@/components/gate/gate-ui"
import { PushAlertsCard } from "@/components/gate/push-alerts"
import { Chip } from "@/components/inventory/stock-ui"
import { ReasonPicker, useReasonChoice, useReasonList } from "@/components/reasons"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { PageHeader } from "@/components/workspace/page-header"
import { useAuth } from "@/context/AuthContext"
import { gateApi, isMobile, mobileDigits, type HostVisit, type MyVisitors } from "@/lib/api-gate"
import { personLabel } from "@/lib/people"
import { errorText } from "@/lib/stock-format"
import { cn } from "@/lib/utils"
import { approvalLine, clock, dayWords, inviteMessage, sinceWords, whatsappLink } from "@/lib/visit-words"

const REFRESH_MS = 10_000
const newKey = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`)
const smallBtn = "inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3.5 text-[13px] font-semibold transition active:scale-[.98] disabled:opacity-50 sm:min-h-9"

export default function MyVisitorsPage() {
  return <Suspense fallback={null}><MyVisitorsScreen /></Suspense>
}

function MyVisitorsScreen() {
  const { activePlant } = useAuth()
  const params = useSearchParams()
  const focus = params.get("visit")
  const concrete = Boolean(activePlant && activePlant !== "ALL")
  const query = useQuery({ queryKey: ["gate", "my-visitors", activePlant], enabled: concrete, refetchInterval: REFRESH_MS, refetchIntervalInBackground: false, queryFn: () => gateApi.myVisitors() })
  const [inviting, setInviting] = useState(false)
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null)
  const [, setTick] = useState(0)
  useEffect(() => { const timer = window.setInterval(() => setTick((n) => n + 1), 30_000); return () => window.clearInterval(timer) }, [])

  const data = query.data
  const empty = data && !data.waiting.length && !data.expected.length && !data.inside.length && !data.upcoming.length && !data.earlier.length
  return (
    <div className="mx-auto w-full max-w-3xl space-y-5 pb-24" data-testid="my-visitors">
      <PageHeader title="My visitors" description="People coming to meet you. Approve them before the watchman lets them in, or invite someone with a pass."
        actions={<>
          <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" onClick={() => query.refetch()} aria-label="Refresh"><RefreshCw className={cn("h-4 w-4", query.isFetching && "animate-spin")} /></button>
          <button type="button" className="erp-btn-primary !h-11 sm:!h-9" disabled={!concrete} onClick={() => setInviting(true)} data-testid="invite-open"><Plus className="h-4 w-4" /> Invite a visitor</button>
        </>} />
      {!concrete ? <Banner tone="info">Pick your plant at the top first.</Banner> : null}
      {notice ? <Banner tone={notice.tone === "ok" ? "ok" : "error"} onClose={() => setNotice(null)}>{notice.text}</Banner> : null}
      {query.isError ? <Banner tone="error">My visitors could not load: {errorText(query.error)}. It tries again in a few seconds.</Banner> : null}
      {concrete && query.isLoading ? <div className="space-y-2" aria-hidden="true">{[0, 1, 2].map((n) => <div key={n} className="skeleton h-20 rounded-2xl" />)}</div> : null}
      {data ? (
        <>
          <Section title="Waiting for me" count={data.waiting.length} tone={data.counts.needs_answer ? "amber" : "slate"} testId="mv-waiting"
            empty="No one is waiting for you at the gate.">
            {data.waiting.map((visit) => <WaitingCard key={visit.id} visit={visit} focus={focus === visit.id} onNotice={setNotice} />)}
          </Section>
          <Section title="Expected today" count={data.expected.length} testId="mv-expected" empty="No invites for today. Tap + Invite a visitor to send a pass.">
            {data.expected.map((visit) => <ExpectedCard key={visit.id} visit={visit} focus={focus === visit.id} onNotice={setNotice} />)}
          </Section>
          <Section title="Inside" count={data.inside.length} tone={data.inside.length ? "blue" : "slate"} testId="mv-inside" empty="None of your visitors is inside.">
            {data.inside.map((visit) => <InsideCard key={visit.id} visit={visit} focus={focus === visit.id} onNotice={setNotice} />)}
          </Section>
          {data.upcoming.length ? (
            <Section title="Coming up" count={data.upcoming.length} testId="mv-upcoming">
              {data.upcoming.map((visit) => <ExpectedCard key={visit.id} visit={visit} focus={focus === visit.id} onNotice={setNotice} later />)}
            </Section>
          ) : null}
          {data.earlier.length ? (
            <Section title="Earlier today" count={data.earlier.length} testId="mv-earlier">
              {data.earlier.map((visit) => <EarlierRow key={visit.id} visit={visit} />)}
            </Section>
          ) : null}
          {empty ? <p className="text-center text-[12.5px] text-muted-foreground">Visitors who check in at the gate for you, or for your department, show up here.</p> : null}
          <PushAlertsCard />
          <p className="text-[12px] leading-5 text-muted-foreground">
            No answer in {data.settings.remind_minutes} min: you are reminded and your department is told. After {data.settings.escalate_minutes} min the plant head is told and the gate may call you.
          </p>
        </>
      ) : null}
      <InviteDialog open={inviting} gates={data?.gates || []} onClose={() => setInviting(false)} onDone={(text) => setNotice({ tone: "ok", text })} />
    </div>
  )
}

function Banner({ tone, children, onClose }: { tone: "ok" | "error" | "info"; children: React.ReactNode; onClose?: () => void }) {
  const cls = tone === "ok" ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" : tone === "error" ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" : "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink"
  return (
    <div role={tone === "error" ? "alert" : "status"} className={cn("flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-[13.5px] leading-6", cls)}>
      <div className="min-w-0">{children}</div>
      {onClose ? <button type="button" aria-label="Close" onClick={onClose} className="-m-2 grid h-10 w-10 shrink-0 place-items-center"><X className="h-4 w-4" /></button> : null}
    </div>
  )
}

function Section({ title, count, tone = "slate", empty, testId, children }: { title: string; count: number; tone?: "slate" | "amber" | "blue"; empty?: string; testId: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2" data-testid={testId}>
      <h2 className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wider text-muted-foreground">{title} <Chip tone={count ? tone : "slate"}>{count}</Chip></h2>
      {!count && empty ? <p className="rounded-xl border border-dashed border-border px-4 py-3 text-[13px] text-muted-foreground">{empty}</p> : children}
    </section>
  )
}

function Card({ focus, children, tone, testId }: { focus?: boolean; children: React.ReactNode; tone?: "amber" | "rose" | "emerald"; testId?: string }) {
  const ref = useRef<HTMLElement>(null)
  useEffect(() => { if (focus) ref.current?.scrollIntoView({ block: "center", behavior: "smooth" }) }, [focus])
  const toneClass = tone === "amber" ? "border-signal-amber-line" : tone === "rose" ? "border-signal-rose-line" : tone === "emerald" ? "border-signal-emerald-line" : "border-border"
  return <article ref={ref} data-testid={testId} className={cn("rounded-2xl border bg-card p-3.5 shadow-sm", toneClass, focus && "ring-2 ring-primary/40")}>{children}</article>
}

function Who({ visit, right }: { visit: HostVisit; right?: React.ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-muted text-muted-foreground"><UserRound className="h-5 w-5" aria-hidden="true" /></span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px] font-semibold text-foreground">{visit.visitor_name}{visit.people > 1 ? <span className="text-[13px] font-medium text-muted-foreground">· {visit.people} people</span> : null}</p>
        <p className="text-[13px] text-muted-foreground">{[visit.company, visit.purpose_label + (visit.purpose_note ? ` · ${visit.purpose_note}` : "")].filter(Boolean).join(" · ")}</p>
        {visit.host_department && !visit.host_name ? <p className="text-[12px] text-muted-foreground">For {visit.host_department}</p> : visit.host_name && !visit.invited_by_me ? <p className="text-[12px] text-muted-foreground">For {visit.host_name}</p> : null}
      </div>
      {right}
    </div>
  )
}

function useHostAction(onNotice: (n: { tone: "ok" | "error"; text: string }) => void) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (run: () => Promise<{ message: string }>) => run(),
    onSuccess: (result) => { onNotice({ tone: "ok", text: result.message }); void client.invalidateQueries({ queryKey: ["gate", "my-visitors"] }) },
    onError: (error) => { onNotice({ tone: "error", text: errorText(error) }); void client.invalidateQueries({ queryKey: ["gate", "my-visitors"] }) },
  })
}

function WaitingCard({ visit, focus, onNotice }: { visit: HostVisit; focus: boolean; onNotice: (n: { tone: "ok" | "error"; text: string }) => void }) {
  const act = useHostAction(onNotice)
  const [declining, setDeclining] = useState(false)
  const line = approvalLine(visit)
  const pending = visit.approval_status === "PENDING" || visit.approval_status === "WAITING"
  return (
    <Card focus={focus} tone={pending ? "amber" : visit.approval_status === "DECLINED" ? "rose" : visit.approval_status === "APPROVED" ? "emerald" : undefined} testId="mv-waiting-card">
      <Who visit={visit} right={<span className="shrink-0 text-[12px] font-semibold tabular-nums text-muted-foreground" title="Waiting at the gate">{sinceWords(visit.arrived_at)}</span>} />
      <p className="mt-2 text-[12.5px] text-muted-foreground">At {visit.gate_name || "the gate"} since {clock(visit.arrived_at)}{visit.escalated ? " · the plant head has been told" : ""}</p>
      {line ? <p className={cn("mt-1.5 inline-flex rounded-full px-2.5 py-1 text-[12.5px] font-semibold", line.tone === "emerald" ? "bg-signal-emerald-soft text-signal-emerald-ink" : line.tone === "rose" ? "bg-signal-rose-soft text-signal-rose-ink" : "bg-signal-amber-soft text-signal-amber-ink")} data-testid="mv-approval-line">{line.text}</p>
        : !visit.needs_approval ? <p className="mt-1.5 text-[12.5px] text-muted-foreground">No approval needed for {visit.purpose_label.toLowerCase()}; the watchman lets them in.</p> : null}
      {visit.can_answer ? (
        <div className="mt-3 space-y-2">
          <div className="grid gap-2 sm:grid-cols-2">
            <button type="button" className={cn(smallBtn, "bg-primary text-primary-foreground")} disabled={act.isPending} onClick={() => act.mutate(() => gateApi.approve(visit.id, "SEND_IN"))} data-testid="mv-approve"><Check className="h-4 w-4" /> Approve, send in</button>
            <button type="button" className={cn(smallBtn, "border border-border bg-card")} disabled={act.isPending} onClick={() => act.mutate(() => gateApi.approve(visit.id, "AT_GATE"))} data-testid="mv-approve-gate"><DoorOpen className="h-4 w-4" /> Approve, I&apos;ll come to the gate</button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12.5px] font-semibold text-muted-foreground">Ask to wait</span>
            {([10, 20, 30] as const).map((minutes) => (
              <button key={minutes} type="button" className={cn(smallBtn, "border border-border bg-card px-3", visit.wait_minutes === minutes && visit.approval_status === "WAITING" && "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink")}
                disabled={act.isPending} onClick={() => act.mutate(() => gateApi.askToWait(visit.id, minutes))} data-testid={`mv-wait-${minutes}`}>{minutes} min</button>
            ))}
            <button type="button" className={cn(smallBtn, "ml-auto border border-signal-rose-line bg-card text-signal-rose-ink")} disabled={act.isPending} onClick={() => setDeclining(true)} data-testid="mv-decline">Decline…</button>
          </div>
        </div>
      ) : null}
      <DeclineDialog visit={declining ? visit : null} onClose={() => setDeclining(false)} onDone={(text) => { setDeclining(false); onNotice({ tone: "ok", text }) }} />
    </Card>
  )
}

function DeclineDialog({ visit, onClose, onDone }: { visit: HostVisit | null; onClose: () => void; onDone: (text: string) => void }) {
  const reason = useReasonChoice("VISIT_DECLINE", undefined, { enabled: Boolean(visit) })
  const client = useQueryClient()
  const [error, setError] = useState("")
  const save = useMutation({
    mutationFn: () => gateApi.decline(visit!.id, { reason_code: reason.value.code, reason_note: reason.value.note || undefined }),
    onSuccess: (result) => { reason.reset(); setError(""); void client.invalidateQueries({ queryKey: ["gate", "my-visitors"] }); onDone(result.message) },
    onError: (err) => setError(errorText(err)),
  })
  return (
    <Dialog open={Boolean(visit)} onOpenChange={(open) => { if (!open) { reason.reset(); setError(""); onClose() } }}>
      <DialogContent className="max-w-md">
        <DialogTitle>Decline {visit?.visitor_name}?</DialogTitle>
        <DialogDescription>Pick why. The watchman tells the visitor and closes the visit.</DialogDescription>
        <ReasonPicker category="VISIT_DECLINE" value={reason.value} onChange={reason.setValue} showErrors={reason.touched} compact testIdPrefix="mv:decline" />
        {error ? <p role="alert" className="text-[13px] text-signal-rose-ink">{error}</p> : null}
        <div className="flex justify-end gap-2">
          <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" onClick={onClose}>Back</button>
          <button type="button" className="erp-btn-secondary !h-11 !border-signal-rose-line !text-signal-rose-ink sm:!h-9" disabled={save.isPending} onClick={() => { if (reason.validate()) save.mutate() }} data-testid="mv-decline-confirm">Decline visit</button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function passUrl(visit: HostVisit): string | null {
  if (!visit.pass_path || typeof window === "undefined") return null
  return `${window.location.origin}${visit.pass_path}`
}

function ExpectedCard({ visit, focus, onNotice, later }: { visit: HostVisit; focus: boolean; onNotice: (n: { tone: "ok" | "error"; text: string }) => void; later?: boolean }) {
  const act = useHostAction(onNotice)
  const [confirming, setConfirming] = useState(false)
  const url = passUrl(visit)
  const message = url ? inviteMessage(visit, url) : null
  return (
    <Card focus={focus} testId="mv-expected-card">
      <Who visit={visit} right={<Chip tone="emerald">Pre-approved</Chip>} />
      <p className="mt-2 flex items-center gap-1.5 text-[13px] text-foreground/85"><CalendarClock className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
        {later ? `${dayWords(visit.expected_date)}, ` : ""}{visit.window_start}–{visit.window_end} · {visit.invited_by_me ? "invited by you" : `invited by ${visit.invited_by_name || personLabel(visit.invited_by)}`}</p>
      {message || visit.can_cancel ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {message ? <a href={whatsappLink(message)} target="_blank" rel="noopener noreferrer" className={cn(smallBtn, "bg-primary text-primary-foreground")} data-testid="mv-share-whatsapp"><MessageCircle className="h-4 w-4" /> Share on WhatsApp</a> : null}
          {url ? <CopyButton text={url} /> : null}
          {visit.can_cancel ? <button type="button" className={cn(smallBtn, "ml-auto border border-border bg-card text-signal-rose-ink")} disabled={act.isPending} onClick={() => setConfirming(true)}>Cancel invite</button> : null}
        </div>
      ) : null}
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent className="max-w-sm">
          <DialogTitle>Cancel the invite for {visit.visitor_name}?</DialogTitle>
          <DialogDescription>The pass stops working at once. If they still come, the watchman checks them in and you are asked.</DialogDescription>
          <div className="flex justify-end gap-2">
            <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" onClick={() => setConfirming(false)}>Keep it</button>
            <button type="button" className="erp-btn-secondary !h-11 !border-signal-rose-line !text-signal-rose-ink sm:!h-9" disabled={act.isPending} onClick={() => { setConfirming(false); act.mutate(() => gateApi.cancelInvite(visit.id)) }}>Cancel invite</button>
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button type="button" className={cn(smallBtn, "border border-border bg-card")} onClick={async () => {
      try { await navigator.clipboard.writeText(text); setCopied(true); window.setTimeout(() => setCopied(false), 2000) } catch { window.prompt("Copy the pass link", text) }
    }}>{copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} {copied ? "Copied" : "Copy pass link"}</button>
  )
}

function InsideCard({ visit, focus, onNotice }: { visit: HostVisit; focus: boolean; onNotice: (n: { tone: "ok" | "error"; text: string }) => void }) {
  const act = useHostAction(onNotice)
  const status = visit.meeting_over_at ? `Meeting over at ${clock(visit.meeting_over_at)} · on the way out`
    : visit.with_host_at ? `With you since ${clock(visit.with_host_at)}`
      : `Let in at ${clock(visit.in_at)}${visit.escort_label ? ` · ${visit.escort_label}` : ""}`
  return (
    <Card focus={focus} testId="mv-inside-card">
      <Who visit={visit} right={<span className="shrink-0 text-[12px] font-semibold tabular-nums text-muted-foreground">{sinceWords(visit.in_at)}</span>} />
      <p className="mt-2 flex items-center gap-1.5 text-[13px] text-foreground/85"><Clock3 className="h-4 w-4 text-muted-foreground" aria-hidden="true" /> {status}</p>
      {visit.can_mark_with_me || visit.can_mark_meeting_over ? (
        <div className="mt-3 flex flex-wrap justify-end gap-2">
          {visit.can_mark_with_me ? <button type="button" className={cn(smallBtn, "border border-border bg-card")} disabled={act.isPending} onClick={() => act.mutate(() => gateApi.withHost(visit.id))} data-testid="mv-with-me"><Users className="h-4 w-4" /> Visitor with me</button> : null}
          {visit.can_mark_meeting_over ? <button type="button" className={cn(smallBtn, "bg-primary text-primary-foreground")} disabled={act.isPending} onClick={() => act.mutate(() => gateApi.meetingOver(visit.id))} data-testid="mv-meeting-over">Meeting over</button> : null}
        </div>
      ) : null}
    </Card>
  )
}

function EarlierRow({ visit }: { visit: HostVisit }) {
  const words = visit.status === "OUT" ? `Left ${clock(visit.out_at)}` : visit.status === "DENIED" ? "Not let in" : visit.status === "CANCELLED" ? "Invite cancelled" : visit.status_label
  return (
    <div className="flex items-center justify-between gap-3 rounded-xl border border-border bg-card px-3.5 py-2.5 text-[13px]">
      <span className="min-w-0 truncate"><span className="font-semibold text-foreground">{visit.visitor_name}</span>{visit.company ? <span className="text-muted-foreground"> · {visit.company}</span> : null}</span>
      <span className="shrink-0 text-muted-foreground">{words}</span>
    </div>
  )
}

// ── + Invite a visitor ─────────────────────────────────────────────────────────────────────────
function todayIso(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })
}

function nextSlot(): { start: string; end: string } {
  const now = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }))
  const minutes = now.getHours() * 60 + now.getMinutes()
  const start = Math.min(23 * 60, Math.ceil((minutes + 1) / 30) * 30)
  const end = Math.min(23 * 60 + 59, start + 120)
  const hm = (value: number) => `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`
  return { start: hm(start), end: hm(end) }
}

function InviteDialog({ open, gates, onClose, onDone }: { open: boolean; gates: MyVisitors["gates"]; onClose: () => void; onDone: (text: string) => void }) {
  const client = useQueryClient()
  const purposes = useReasonList("VISIT_PURPOSE", undefined, open)
  const requestId = useRef(newKey())
  const [form, setForm] = useState(() => ({ name: "", mobile: "", company: "", date: todayIso(), ...nextSlot(), purpose: "", note: "", people: 1, vehicle: "", gate: "" }))
  const [touched, setTouched] = useState(false)
  const [error, setError] = useState("")
  const [made, setMade] = useState<HostVisit | null>(null)
  useEffect(() => {
    if (open) {
      requestId.current = newKey()
      setForm({ name: "", mobile: "", company: "", date: todayIso(), ...nextSlot(), purpose: "", note: "", people: 1, vehicle: "", gate: "" })
      setTouched(false); setError(""); setMade(null)
    }
  }, [open])
  const needsNote = /(^|[^A-Z0-9])OTHERS?($|[^A-Z0-9])/.test(form.purpose.toUpperCase())
  const problems = useMemo(() => {
    const list: string[] = []
    if (form.name.trim().length < 2) list.push("Write the visitor's name.")
    if (!isMobile(mobileDigits(form.mobile))) list.push("Enter the visitor's 10-digit mobile.")
    if (!form.date || form.date < todayIso()) list.push("Pick today or a later day.")
    if (!form.start || !form.end || form.end <= form.start) list.push("The time window must end after it starts.")
    if (!form.purpose) list.push("Pick the purpose.")
    if (needsNote && form.note.trim().length < 5) list.push("Write a few words about the purpose.")
    return list
  }, [form, needsNote])
  const save = useMutation({
    mutationFn: () => gateApi.invite({
      request_id: requestId.current, name: form.name.trim(), mobile: mobileDigits(form.mobile), company: form.company.trim() || undefined,
      expected_date: form.date, window_start: form.start, window_end: form.end, purpose_code: form.purpose, purpose_note: form.note.trim() || undefined,
      people: form.people, vehicle_no: form.vehicle.trim() || undefined, gate_id: form.gate || undefined,
    }),
    onSuccess: (result) => { setMade({ ...result.visit, pass_path: result.pass_path }); void client.invalidateQueries({ queryKey: ["gate", "my-visitors"] }); onDone(result.message) },
    onError: (err) => setError(errorText(err)),
  })
  const url = made ? passUrl(made) : null
  return (
    <Dialog open={open} onOpenChange={(value) => { if (!value) onClose() }}>
      <DialogContent className="max-h-[92dvh] max-w-lg overflow-y-auto">
        <DialogTitle>{made ? "Pass ready" : "Invite a visitor"}</DialogTitle>
        <DialogDescription>{made ? `${made.visitor_name} is pre-approved for ${dayWords(made.expected_date)}, ${made.window_start}–${made.window_end}. Send the pass from your phone.` : "They get a pass with a QR. At the gate the watchman scans it: no waiting for your approval."}</DialogDescription>
        {made ? (
          <div className="space-y-3 pt-1" data-testid="invite-done">
            {url ? <a href={whatsappLink(inviteMessage(made, url))} target="_blank" rel="noopener noreferrer" className={bigPrimary} data-testid="invite-whatsapp"><MessageCircle className="h-4 w-4" /> Share on WhatsApp</a> : null}
            {url ? <div className="flex flex-wrap items-center gap-2"><CopyButton text={url} /><span className="min-w-0 truncate text-[12px] text-muted-foreground">{url}</span></div> : null}
            <p className="text-[12.5px] leading-5 text-muted-foreground">The pass works once, on that day inside the time window. You get &quot;Your visitor has arrived&quot; when the watchman lets them in.</p>
            <div className="flex justify-end"><button type="button" className="erp-btn-secondary !h-11 sm:!h-9" onClick={onClose}>Done</button></div>
          </div>
        ) : (
          <form className="space-y-4 pt-1" data-testid="invite-form" onSubmit={(event) => { event.preventDefault(); setTouched(true); if (!problems.length) { setError(""); save.mutate() } }}>
            <div className="grid gap-4 sm:grid-cols-2">
              <div><Label htmlFor="inv-name">Name</Label><input id="inv-name" className={input} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="invite-name" /></div>
              <div><Label htmlFor="inv-mobile" hint="for the pass">Mobile</Label><input id="inv-mobile" className={input} inputMode="numeric" value={form.mobile} onChange={(e) => setForm({ ...form, mobile: e.target.value })} placeholder="98xxxxxxxx" data-testid="invite-mobile" /></div>
            </div>
            <div><Label htmlFor="inv-company" hint="optional">Company</Label><input id="inv-company" className={input} value={form.company} onChange={(e) => setForm({ ...form, company: e.target.value })} data-testid="invite-company" /></div>
            <div className="grid grid-cols-[1.3fr_1fr_1fr] gap-3">
              <div><Label htmlFor="inv-date">Date</Label><input id="inv-date" type="date" className={input} min={todayIso()} value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} data-testid="invite-date" /></div>
              <div><Label htmlFor="inv-from">From</Label><input id="inv-from" type="time" className={input} value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} data-testid="invite-from" /></div>
              <div><Label htmlFor="inv-to">To</Label><input id="inv-to" type="time" className={input} value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} data-testid="invite-to" /></div>
            </div>
            <div>
              <Label>Purpose</Label>
              <div className="flex flex-wrap gap-2">
                {orderCodes(purposes.data).map((row) => <Pill key={row.code} active={form.purpose === row.code} onClick={() => setForm({ ...form, purpose: row.code })} testId={`invite-purpose-${row.code}`}>{String(row.label || row.code).replace(/\s*\(write a note\)/i, "")}</Pill>)}
                {purposes.isLoading ? <p className="text-[13px] text-muted-foreground">Loading…</p> : null}
              </div>
              {form.purpose ? <input className={cn(input, "mt-2")} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} placeholder={needsNote ? "What is the visit about? (required)" : "Note (optional)"} aria-label="Purpose note" /> : null}
            </div>
            <div className="grid grid-cols-[auto_1fr] gap-4">
              <div>
                <Label>People</Label>
                <div className="flex h-12 items-center rounded-xl border border-input bg-card">
                  <button type="button" aria-label="One less" className="h-12 w-12 text-xl font-semibold" onClick={() => setForm({ ...form, people: Math.max(1, form.people - 1) })}>−</button>
                  <span className="w-8 text-center text-[16px] font-semibold tabular-nums">{form.people}</span>
                  <button type="button" aria-label="One more" className="h-12 w-12 text-xl font-semibold" onClick={() => setForm({ ...form, people: Math.min(50, form.people + 1) })}>+</button>
                </div>
              </div>
              <div><Label htmlFor="inv-vehicle" hint="optional">Vehicle no.</Label><input id="inv-vehicle" className={cn(input, "uppercase")} value={form.vehicle} onChange={(e) => setForm({ ...form, vehicle: e.target.value.toUpperCase() })} placeholder="GJ 01 AB 1234" /></div>
            </div>
            {gates.length > 1 ? (
              <div><Label htmlFor="inv-gate">Gate</Label>
                <select id="inv-gate" className={input} value={form.gate} onChange={(e) => setForm({ ...form, gate: e.target.value })}>
                  <option value="">{gates[0].name} (main)</option>
                  {gates.slice(1).map((gate) => <option key={gate.id} value={gate.id}>{gate.name}</option>)}
                </select>
              </div>
            ) : null}
            {touched && problems.length ? <div role="alert" className="rounded-xl border border-signal-rose-line bg-signal-rose-soft px-3.5 py-2.5 text-[13px] text-signal-rose-ink">{problems.join(" ")}</div> : null}
            {error ? <div role="alert" className="rounded-xl border border-signal-rose-line bg-signal-rose-soft px-3.5 py-2.5 text-[13px] text-signal-rose-ink">{error}</div> : null}
            <button type="submit" className={bigPrimary} disabled={save.isPending} data-testid="invite-submit">{save.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : null} Make the pass</button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
