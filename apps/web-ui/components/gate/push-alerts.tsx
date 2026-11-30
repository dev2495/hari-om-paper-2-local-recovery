"use client"

/**
 * "Allow phone alerts" (30 Nov 2026, plan §10): on My visitors and in the bell menu. Turns web push on for this
 * device, sends a test alert, or explains what to do first (iPhone: Add to Home Screen, iOS 16.4+).
 */
import { BellRing, BellOff, Loader2, Smartphone } from "lucide-react"
import { useCallback, useEffect, useState } from "react"

import { errorText } from "@/lib/stock-format"
import { pushConfig, pushState, refreshPushSubscription, sendTestPush, turnOffPush, turnOnPush, type PushState } from "@/lib/push"
import { cn } from "@/lib/utils"

const HINTS: Record<PushState, string> = {
  unsupported: "This browser cannot show phone alerts. On Android use Chrome; on iPhone use Safari and add the ERP to the Home Screen.",
  "ios-needs-install": "iPhone: tap Share, then Add to Home Screen. Open the ERP from that icon and tap Allow phone alerts there (iOS 16.4 or later).",
  "server-off": "Phone alerts are switched off on the server. Ask the Admin.",
  denied: "Alerts are blocked for this site. Open the browser's site settings, allow notifications, then come back here.",
  off: "Get a phone alert when a visitor waits for you, even when the ERP is closed.",
  on: "This device gets visitor alerts, even when the ERP is closed.",
}

export function usePushAlerts() {
  const [state, setState] = useState<PushState | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null)

  const load = useCallback(async () => {
    try {
      const config = await pushConfig().catch(() => null)
      setState(await pushState(config))
    } catch {
      setState("unsupported")
    }
  }, [])
  useEffect(() => { void load(); void refreshPushSubscription() }, [load])

  const turnOn = async () => {
    setBusy(true)
    setMessage(null)
    try {
      const next = await turnOnPush()
      setState(next)
      if (next === "on") setMessage({ tone: "ok", text: "Phone alerts are on for this device." })
      else if (next === "denied") setMessage({ tone: "error", text: HINTS.denied })
    } catch (error) {
      setMessage({ tone: "error", text: errorText(error, "Phone alerts could not be turned on. Try again.") })
    } finally {
      setBusy(false)
    }
  }
  const turnOff = async () => {
    setBusy(true)
    setMessage(null)
    try { setState(await turnOffPush()) } catch (error) { setMessage({ tone: "error", text: errorText(error) }) } finally { setBusy(false) }
  }
  const test = async () => {
    setBusy(true)
    setMessage(null)
    try {
      const result = await sendTestPush()
      setMessage({ tone: result.ok ? "ok" : "error", text: result.message })
    } catch (error) {
      setMessage({ tone: "error", text: errorText(error, "The test alert did not go through.") })
    } finally {
      setBusy(false)
    }
  }
  return { state, busy, message, turnOn, turnOff, test }
}

/** The card on My visitors. */
export function PushAlertsCard({ className }: { className?: string }) {
  const { state, busy, message, turnOn, turnOff, test } = usePushAlerts()
  if (!state) return null
  const on = state === "on"
  return (
    <section className={cn("rounded-2xl border p-4", on ? "border-signal-emerald-line bg-signal-emerald-soft/50" : "border-border bg-card", className)} data-testid="push-alerts">
      <div className="flex items-start gap-3">
        <span className={cn("grid h-10 w-10 shrink-0 place-items-center rounded-xl", on ? "bg-signal-emerald-soft text-signal-emerald-ink" : "bg-primary/10 text-primary")}>
          {state === "ios-needs-install" ? <Smartphone className="h-5 w-5" aria-hidden="true" /> : on ? <BellRing className="h-5 w-5" aria-hidden="true" /> : <BellOff className="h-5 w-5" aria-hidden="true" />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[14px] font-semibold text-foreground">{on ? "Phone alerts are on" : "Phone alerts"}</p>
          <p className="text-[12.5px] leading-5 text-muted-foreground">{HINTS[state]}</p>
          {message ? <p role={message.tone === "error" ? "alert" : "status"} className={cn("mt-1 text-[12.5px] font-semibold", message.tone === "ok" ? "text-signal-emerald-ink" : "text-signal-rose-ink")}>{message.text}</p> : null}
        </div>
      </div>
      {state === "off" || state === "on" ? (
        <div className="mt-3 flex flex-wrap justify-end gap-2">
          {on ? (
            <>
              <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" disabled={busy} onClick={() => void test()} data-testid="push-test">Send a test alert</button>
              <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" disabled={busy} onClick={() => void turnOff()}>Turn off on this device</button>
            </>
          ) : (
            <button type="button" className="erp-btn-primary !h-11 sm:!h-9" disabled={busy} onClick={() => void turnOn()} data-testid="push-allow">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <BellRing className="h-4 w-4" aria-hidden="true" />} Allow phone alerts
            </button>
          )}
        </div>
      ) : null}
    </section>
  )
}

/** One line in the bell menu. */
export function PushAlertsRow() {
  const { state, busy, message, turnOn } = usePushAlerts()
  if (!state || state === "on" || state === "unsupported" || state === "server-off") return null
  return (
    <div className="mx-3.5 mt-2 rounded-lg border border-border bg-[hsl(var(--surface-2))] px-3 py-2 text-[12px] leading-5" data-testid="push-alerts-row">
      <p className="text-muted-foreground">{message?.text || HINTS[state]}</p>
      {state === "off" ? (
        <button type="button" className="mt-1.5 inline-flex min-h-11 items-center gap-1.5 text-[12.5px] font-semibold text-primary sm:min-h-0" disabled={busy} onClick={() => void turnOn()}>
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <BellRing className="h-3.5 w-3.5" aria-hidden="true" />} Allow phone alerts
        </button>
      ) : null}
    </div>
  )
}
