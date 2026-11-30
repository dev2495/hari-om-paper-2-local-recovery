"use client"

/**
 * Visitor alerts while the ERP is open (30 Nov 2026, plan §10): visitor notifications are checked every
 * 7 seconds (the rest of the inbox stays at 45–60 s). A new one plays a short chime and pops up with its
 * buttons (Approve / Wait / Decline…), so a host at a desk answers without opening the inbox.
 * Mounted by the bell (NotificationCenter); a Watchman-only login gets none (the gate desk is its screen).
 */
import { useEffect, useRef, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { UserRound, X } from "lucide-react"

import { NotificationActions } from "@/components/workspace/notification-actions"
import { useAuth } from "@/context/AuthContext"
import { api } from "@/lib/api"
import { notificationPriority, type InboxNotification } from "@/lib/notifications"
import { peopleInText } from "@/lib/people"

const POLL_MS = 7_000
const EVENT_PREFIX = "GATE_VISIT"

let audio: AudioContext | null = null

function audioContext(): AudioContext | null {
  if (typeof window === "undefined") return null
  const Ctor = (window as any).AudioContext || (window as any).webkitAudioContext
  if (!Ctor) return null
  if (!audio) audio = new Ctor()
  return audio
}

/** A short two-note chime made in the browser (no sound file). Browsers allow it after the first tap on the page. */
export function playChime() {
  const ctx = audioContext()
  if (!ctx) return
  if (ctx.state === "suspended") void ctx.resume().catch(() => undefined)
  const start = ctx.currentTime + 0.02
  ;[880, 1320].forEach((frequency, index) => {
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.type = "sine"
    osc.frequency.value = frequency
    const at = start + index * 0.18
    gain.gain.setValueAtTime(0.0001, at)
    gain.gain.exponentialRampToValueAtTime(0.25, at + 0.02)
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.35)
    osc.connect(gain).connect(ctx.destination)
    osc.start(at)
    osc.stop(at + 0.4)
  })
}

function created(item: InboxNotification): number {
  const value = String(item.created_at || "")
  return Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`)
}

function isGateOnly(roles: string[]) {
  return roles.includes("Watchman") && !roles.some((role) => ["Owner", "Admin", "PlantManager"].includes(role))
}

export function VisitorAlerts() {
  const { user } = useAuth()
  const roles = [user?.role, ...(user?.roles || [])].filter(Boolean) as string[]
  const enabled = Boolean(user) && !isGateOnly(roles)
  const queryClient = useQueryClient()
  const seen = useRef(new Set<string>())
  const mountedAt = useRef(Date.now() - 60_000)
  const [popup, setPopup] = useState<InboxNotification | null>(null)

  // Unlock the chime on the first tap anywhere (browsers block sound until the person interacts).
  useEffect(() => {
    if (!enabled) return
    const unlock = () => { const ctx = audioContext(); if (ctx?.state === "suspended") void ctx.resume().catch(() => undefined) }
    window.addEventListener("pointerdown", unlock, { once: true })
    return () => window.removeEventListener("pointerdown", unlock)
  }, [enabled])

  const query = useQuery({
    queryKey: ["visitor-alerts"],
    enabled,
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
    queryFn: async (): Promise<InboxNotification[]> => {
      try {
        const { data } = await api.get("/api/auth/notifications", { params: { unread_only: true, limit: 5, event_prefix: EVENT_PREFIX } })
        return Array.isArray(data?.items) ? data.items : []
      } catch {
        return []
      }
    },
  })

  useEffect(() => {
    const items = query.data || []
    const fresh = items.filter((item) => {
      if (seen.current.has(item.id)) return false
      seen.current.add(item.id)
      return created(item) > mountedAt.current && notificationPriority(item) !== "info"
    })
    if (!fresh.length) return
    void Promise.all([
      queryClient.invalidateQueries({ queryKey: ["workspace-notifications"] }),
      queryClient.invalidateQueries({ queryKey: ["workspace-notifications-unread"] }),
      queryClient.invalidateQueries({ queryKey: ["workspace-notifications-summary"] }),
      queryClient.invalidateQueries({ queryKey: ["gate", "my-visitors"] }),
    ])
    playChime()
    setPopup(fresh[0])
  }, [query.data, queryClient])

  if (!popup) return null
  return (
    <div role="alertdialog" aria-label="Visitor alert" data-testid="visitor-alert-popup" data-notification-dialog
      className="fixed inset-x-2.5 top-[64px] z-[70] rounded-2xl border border-signal-amber-line bg-popover p-3.5 shadow-xl sm:inset-x-auto sm:right-4 sm:top-auto sm:bottom-4 sm:w-[400px]">
      <div className="flex items-start gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-signal-amber-soft text-signal-amber-ink"><UserRound className="h-4 w-4" aria-hidden="true" /></span>
        <div className="min-w-0 flex-1">
          <p className="text-[13.5px] font-semibold leading-5 text-foreground">{popup.title}</p>
          {popup.message ? <p className="mt-0.5 text-[12.5px] leading-5 text-muted-foreground">{peopleInText(popup.message)}</p> : null}
        </div>
        <button type="button" aria-label="Close" onClick={() => setPopup(null)} className="-m-1.5 grid h-11 w-11 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-muted sm:h-8 sm:w-8"><X className="h-4 w-4" /></button>
      </div>
      {/* The buttons carry their own "My visitors" link. */}
      <NotificationActions item={popup} onNavigate={() => setPopup(null)} />
    </div>
  )
}
