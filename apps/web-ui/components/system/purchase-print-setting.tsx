"use client"

import { useEffect, useState } from "react"
import { ArrowDown, ArrowUp, CheckCircle2, FileText, Plus, Trash2 } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { usePurchaseSettings, useSavePurchaseSettings } from "@/hooks/use-open-orders"
import { personLabel } from "@/lib/people"
import { errorText } from "@/lib/stock-format"

const PREFIX = /^[A-Z0-9/-]{1,20}$/
const field = "mt-1 h-11 w-full rounded-lg border border-input bg-card px-3 text-sm disabled:bg-muted sm:h-9"

/**
 * Purchase print settings of a plant (R2, 29 Nov 2026): the open PO number series (e.g. U-II → U-II/17, its
 * dated POs U-II/17/03), the terms every new open PO starts with, and the letterhead tagline, email and phone.
 * The legal name, address and GSTIN come from the plant itself. Owner and Admin edit; others read.
 */
export function PurchasePrintSetting({ plantId }: { plantId: string }) {
  const { user } = useAuth()
  const roles = new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  const canEdit = roles.has("Owner") || roles.has("Admin")
  const query = usePurchaseSettings(plantId)
  const save = useSavePurchaseSettings(plantId)
  const [prefix, setPrefix] = useState("")
  const [terms, setTerms] = useState<string[]>([])
  const [letterhead, setLetterhead] = useState({ tagline: "", email: "", phone: "" })
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (!query.data) return
    setPrefix(query.data.open_po_prefix || "")
    setTerms(query.data.terms || [])
    setLetterhead({ tagline: query.data.letterhead?.tagline || "", email: query.data.letterhead?.email || "", phone: query.data.letterhead?.phone || "" })
  }, [query.data])

  const clean = prefix.trim().toUpperCase()
  const problem = !PREFIX.test(clean) ? "The prefix is 1 to 20 letters, digits, - or /." : ["RP-PM", "OT"].includes(clean) ? "RP-PM and OT are the normal PO series; pick another prefix." : null
  const changed = Boolean(query.data) && (clean !== query.data!.open_po_prefix || JSON.stringify(terms) !== JSON.stringify(query.data!.terms)
    || letterhead.tagline !== (query.data!.letterhead?.tagline || "") || letterhead.email !== (query.data!.letterhead?.email || "") || letterhead.phone !== (query.data!.letterhead?.phone || ""))
  const edit = (next: () => void) => { next(); setSaved(false) }

  async function submit() {
    try {
      await save.mutateAsync({ expected_version: Number(query.data?.version || 0), open_po_prefix: clean, terms: terms.map((term) => term.trim()).filter(Boolean), letterhead: { tagline: letterhead.tagline.trim(), email: letterhead.email.trim(), phone: letterhead.phone.trim() } })
      setSaved(true)
    } catch { /* shown below */ }
  }

  return (
    <section className="mt-3 rounded-lg border border-border bg-[hsl(var(--surface-2))] p-3" data-testid={`plant-purchase-print-${plantId}`}>
      <p className="flex items-center gap-2 text-sm font-semibold"><FileText className="h-4 w-4 text-muted-foreground" aria-hidden="true" />Purchase order print</p>
      <p className="mt-0.5 text-xs text-muted-foreground">Open PO numbers, the terms new open POs start with, and the letterhead lines. Name, address and GSTIN come from the plant above.</p>
      {query.isLoading ? <div className="mt-2 h-16 animate-pulse rounded-md bg-muted" /> : query.isError ? (
        <p className="mt-2 text-xs font-semibold text-signal-rose-ink">{errorText(query.error, "The purchase print settings could not be loaded.")}</p>
      ) : (
        <>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            <label className="block text-xs font-medium">Open PO prefix
              <input className={`${field} font-mono uppercase`} disabled={!canEdit} value={prefix} maxLength={20} onChange={(event) => edit(() => setPrefix(event.target.value.toUpperCase()))} data-testid="purchase-print-prefix" />
              <span className="mt-1 block font-normal text-muted-foreground">Numbers run {clean || "OPO"}/1, {clean || "OPO"}/2…; dated POs add /01, /02.</span>
            </label>
            <label className="block text-xs font-medium">Letterhead tagline
              <input className={field} disabled={!canEdit} value={letterhead.tagline} onChange={(event) => edit(() => setLetterhead({ ...letterhead, tagline: event.target.value }))} placeholder="MFG. PAPER TUBES & CORES" />
            </label>
            <label className="block text-xs font-medium">Letterhead email
              <input type="email" className={field} disabled={!canEdit} value={letterhead.email} onChange={(event) => edit(() => setLetterhead({ ...letterhead, email: event.target.value }))} />
            </label>
            <label className="block text-xs font-medium">Letterhead phone
              <input type="tel" className={field} disabled={!canEdit} value={letterhead.phone} onChange={(event) => edit(() => setLetterhead({ ...letterhead, phone: event.target.value }))} />
            </label>
          </div>
          <div className="mt-3">
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold">Terms and conditions</p>
              {canEdit ? <button type="button" className="erp-btn-secondary !h-11 sm:!h-8" onClick={() => edit(() => setTerms([...terms, ""]))}><Plus className="h-3.5 w-3.5" aria-hidden="true" />Add term</button> : null}
            </div>
            <ol className="mt-1.5 space-y-1.5">
              {terms.map((term, index) => (
                <li key={index} className="flex items-start gap-1.5">
                  <span className="mt-2.5 w-5 shrink-0 text-right text-xs font-semibold tabular-nums text-muted-foreground sm:mt-2">{index + 1}.</span>
                  {canEdit ? (
                    <>
                      <textarea rows={1} className="min-h-11 w-full rounded-lg border border-input bg-card px-3 py-2 text-sm sm:min-h-9" value={term} aria-label={`Term ${index + 1}`} onChange={(event) => edit(() => setTerms(terms.map((row, at) => (at === index ? event.target.value : row))))} />
                      <button type="button" aria-label={`Move term ${index + 1} up`} disabled={index === 0} onClick={() => edit(() => { const copy = [...terms]; [copy[index - 1], copy[index]] = [copy[index], copy[index - 1]]; setTerms(copy) })} className="grid h-11 w-8 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-muted disabled:opacity-30 sm:h-9"><ArrowUp className="h-3.5 w-3.5" aria-hidden="true" /></button>
                      <button type="button" aria-label={`Move term ${index + 1} down`} disabled={index === terms.length - 1} onClick={() => edit(() => { const copy = [...terms]; [copy[index + 1], copy[index]] = [copy[index], copy[index + 1]]; setTerms(copy) })} className="grid h-11 w-8 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-muted disabled:opacity-30 sm:h-9"><ArrowDown className="h-3.5 w-3.5" aria-hidden="true" /></button>
                      <button type="button" aria-label={`Remove term ${index + 1}`} onClick={() => edit(() => setTerms(terms.filter((_, at) => at !== index)))} className="grid h-11 w-8 shrink-0 place-items-center rounded-md text-muted-foreground hover:bg-signal-rose-soft hover:text-signal-rose-ink sm:h-9"><Trash2 className="h-3.5 w-3.5" aria-hidden="true" /></button>
                    </>
                  ) : <p className="py-1.5 text-sm">{term}</p>}
                </li>
              ))}
              {!terms.length ? <li className="text-xs text-muted-foreground">No terms set.</li> : null}
            </ol>
          </div>
          <p className="mt-2 text-xs text-muted-foreground">{query.data?.is_default ? "The standard settings (no change saved yet)." : null}{query.data && !query.data.is_default && (query.data as any).updated_by ? `Last set by ${personLabel((query.data as any).updated_by)}.` : null} New open POs copy these terms; each open PO can still change its own.</p>
          {canEdit ? (
            <div className="mt-2 flex flex-wrap items-center justify-end gap-2">
              {problem && changed ? <span className="text-xs font-semibold text-signal-rose-ink">{problem}</span> : null}
              {save.isError ? <span className="text-xs font-semibold text-signal-rose-ink">{errorText(save.error, "Not saved.")}</span> : null}
              {saved && !changed ? <span className="inline-flex items-center gap-1 text-xs font-semibold text-signal-emerald-ink"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />Saved</span> : null}
              <button type="button" className="erp-btn-secondary !h-11 sm:!h-8" disabled={!changed || Boolean(problem) || save.isPending} onClick={submit} data-testid="purchase-print-save">
                {save.isPending ? "Saving…" : "Save print settings"}
              </button>
            </div>
          ) : <p className="mt-2 text-xs text-muted-foreground">Only the Owner or an Admin changes these.</p>}
        </>
      )}
    </section>
  )
}
