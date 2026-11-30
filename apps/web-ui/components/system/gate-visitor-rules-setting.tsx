"use client"

/**
 * Visitors: host approval rules of a plant (30 Nov 2026, plan §10, decisions 6 and 7), Owner only, under the gate
 * settings in System › Plants: remind the host and tell the department after N minutes, tell the plant head after
 * M minutes, which visit purposes need the host's approval (all but Delivery by default), and the safety rules
 * (English and Hindi) the visitor ticks at check-in.
 */
import { useEffect, useMemo, useState } from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, UserCheck } from "lucide-react"

import { useReasonList } from "@/components/reasons"
import { useAuth } from "@/context/AuthContext"
import { gateApi, type GateSettings } from "@/lib/api-gate"
import { errorText } from "@/lib/stock-format"

const field = "mt-1 h-11 w-full rounded-lg border border-input bg-card px-3 text-sm tabular-nums disabled:bg-muted sm:h-9"
const area = "mt-1 min-h-[72px] w-full rounded-lg border border-input bg-card px-3 py-2 text-sm leading-5 disabled:bg-muted"

/** Purposes needing no approval when the plant never saved a list: any code with DELIVERY in it. */
const defaultOff = (code: string) => code.toUpperCase().includes("DELIVERY")

export function GateVisitorRulesSetting({ plantId, settings }: { plantId: string; settings: (GateSettings & { updated_by?: string }) | undefined }) {
  const { user } = useAuth()
  const roles = new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  const canEdit = roles.has("Owner")
  const client = useQueryClient()
  const purposes = useReasonList("VISIT_PURPOSE", plantId)
  const [remind, setRemind] = useState("3")
  const [escalate, setEscalate] = useState("6")
  const [off, setOff] = useState<string[] | null>(null)
  const [en, setEn] = useState("")
  const [hi, setHi] = useState("")
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (!settings) return
    setRemind(String(settings.remind_minutes ?? 3))
    setEscalate(String(settings.escalate_minutes ?? 6))
    setOff(settings.approval_off_purposes ?? null)
    setEn(settings.safety_rules_en || "")
    setHi(settings.safety_rules_hi || "")
  }, [settings])
  const rows = useMemo(() => (purposes.data || []).filter((row: any) => row.code), [purposes.data])
  const isOff = (code: string) => (off === null ? defaultOff(code) : off.includes(code))
  const toggle = (code: string) => {
    const current = off === null ? rows.map((row: any) => row.code).filter(defaultOff) : off
    setOff(current.includes(code) ? current.filter((value) => value !== code) : [...current, code])
    setSaved(false)
  }
  const save = useMutation({
    mutationFn: () => gateApi.saveVisitorRules({ remind_minutes: Number(remind), escalate_minutes: Number(escalate), approval_off_purposes: off,
      safety_rules_en: en, safety_rules_hi: hi, expected_version: Number(settings?.version || 0) }, plantId),
    onSuccess: () => { setSaved(true); void client.invalidateQueries({ queryKey: ["gate-settings", plantId] }) },
  })
  const r = Number(remind)
  const e = Number(escalate)
  const problem = !Number.isInteger(r) || r < 1 || r > 120 ? "Remind after 1 to 120 minutes." : !Number.isInteger(e) || e <= r || e > 240 ? "Tell the plant head later than the reminder (up to 240 min)." : null
  if (!settings) return null
  return (
    <div className="mt-3 border-t border-border pt-3" data-testid={`plant-visitor-rules-${plantId}`}>
      <p className="flex items-center gap-2 text-sm font-semibold"><UserCheck className="h-4 w-4 text-muted-foreground" aria-hidden="true" />Visitors: the host approves first</p>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <label className="block text-xs font-medium">Remind the host and tell the department after (min)
          <input type="number" min={1} max={120} inputMode="numeric" disabled={!canEdit} value={remind} onChange={(event) => { setRemind(event.target.value); setSaved(false) }} className={field} data-testid="visitor-remind-minutes" />
        </label>
        <label className="block text-xs font-medium">Tell the plant head after (min)
          <input type="number" min={2} max={240} inputMode="numeric" disabled={!canEdit} value={escalate} onChange={(event) => { setEscalate(event.target.value); setSaved(false) }} className={field} data-testid="visitor-escalate-minutes" />
        </label>
      </div>
      <p className="mt-3 text-xs font-medium">Needs the host&apos;s approval</p>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
        {rows.map((row: any) => (
          <label key={row.code} className="flex min-h-11 items-center gap-2 text-sm sm:min-h-8">
            <input type="checkbox" className="h-4 w-4" disabled={!canEdit} checked={!isOff(row.code)} onChange={() => toggle(row.code)} data-testid={`visitor-approval-${row.code}`} />
            {String(row.label || row.code).replace(/\s*\(write a note\)/i, "")}
          </label>
        ))}
        {purposes.isLoading ? <span className="text-xs text-muted-foreground">Loading purposes…</span> : null}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">Unticked purposes (Delivery by default) do not wait: Stores is told and the watchman lets them in.</p>
      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        <label className="block text-xs font-medium">Safety rules (English)
          <textarea disabled={!canEdit} value={en} maxLength={1500} onChange={(event) => { setEn(event.target.value); setSaved(false) }} className={area} data-testid="visitor-safety-en" />
        </label>
        <label className="block text-xs font-medium">Safety rules (Hindi)
          <textarea lang="hi" disabled={!canEdit} value={hi} maxLength={1500} onChange={(event) => { setHi(event.target.value); setSaved(false) }} className={area} data-testid="visitor-safety-hi" />
        </label>
      </div>
      <p className="mt-1 text-xs text-muted-foreground">Shown on the visitor&apos;s check-in form above the tick &quot;I will follow the plant&apos;s safety rules&quot;. Leave blank for the standard text.</p>
      {canEdit ? (
        <div className="mt-2 flex flex-wrap items-center justify-end gap-2">
          {problem ? <span className="text-xs font-semibold text-signal-rose-ink">{problem}</span> : null}
          {save.isError ? <span className="text-xs font-semibold text-signal-rose-ink">{errorText(save.error, "Not saved.")}</span> : null}
          {saved ? <span className="inline-flex items-center gap-1 text-xs font-semibold text-signal-emerald-ink"><CheckCircle2 className="h-3.5 w-3.5" />Saved</span> : null}
          <button type="button" className="erp-btn-secondary !h-11 sm:!h-8" disabled={Boolean(problem) || save.isPending} onClick={() => save.mutate()} data-testid="visitor-rules-save">
            {save.isPending ? "Saving…" : "Save visitor rules"}
          </button>
        </div>
      ) : <p className="mt-2 text-xs text-muted-foreground">Only the Owner changes these.</p>}
    </div>
  )
}
