"use client"

/**
 * Print each GRN with its reels (30 Nov 2026, plan section 4).
 *
 * Print ▾ on every GRN register row and on the GRN page:
 *   - GRN with reels (A4): the server PDF (letterhead from System › Plants), logged on the GRN's history.
 *   - GRN + reel labels: the A4 page, then every reel's label, in one PDF (a reprint still asks its reason).
 *   - Reel labels only: today's label reprint on the GRN page (asks the reprint reason).
 * Tick rows in the register and press Print selected: one PDF, one GRN per page.
 */
import Link from "next/link"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronDown, FileText, Printer, Tags } from "lucide-react"

import { Modal } from "@/components/master/master-cockpit"
import { ReasonPicker, useReasonChoice } from "@/components/reasons"
import { useAuth } from "@/context/AuthContext"
import { blobErrorText, grnPrintApi, type GrnPrintMode } from "@/lib/api-vendor-materials"
import { timeText } from "@/lib/stock-format"
import { cn } from "@/lib/utils"

/** Reel labels are printed by the label desks (the server checks the same roles). */
const LABEL_ROLES = ["Store", "PlantManager", "GRN", "Owner", "Admin"]

export function useCanPrintLabels(): boolean {
  const { user, activeRole } = useAuth()
  return [user?.role, activeRole, ...((user as any)?.roles || [])].some((role) => LABEL_ROLES.includes(String(role || "")))
}

/**
 * Open a PDF made by the server in a new tab. The tab is opened at the click (so the browser does not block it)
 * and pointed at the PDF when it is ready; on a failure it is closed and the server's words are returned.
 */
export async function openPdf(make: () => Promise<Blob>): Promise<{ ok: boolean; url: string; message: string }> {
  const tab = typeof window !== "undefined" ? window.open("", "_blank") : null
  try {
    const blob = await make()
    const url = URL.createObjectURL(new Blob([blob], { type: "application/pdf" }))
    if (tab) {
      tab.location.href = url
    } else {
      // Pop-ups blocked: save the PDF instead (a download is never blocked).
      const anchor = document.createElement("a")
      anchor.href = url
      anchor.download = "grn.pdf"
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
    }
    window.setTimeout(() => URL.revokeObjectURL(url), 5 * 60_000)
    return { ok: true, url, message: "" }
  } catch (error) {
    tab?.close()
    return { ok: false, url: "", message: await blobErrorText(error) }
  }
}

type Receipt = { id: string; grn_no?: string | null; lot_count?: number | null; lots?: Array<{ entity_type?: string }> | null; plant_id?: string | null }

function reelCount(receipt: Receipt): number {
  if (Array.isArray(receipt.lots)) return receipt.lots.filter((lot) => String(lot.entity_type || "REEL") !== "BATCH").length
  return Number(receipt.lot_count || 0)
}

export function GrnPrintMenu({ receipt, onPage = false, onNotice }: { receipt: Receipt; onPage?: boolean; onNotice?: (text: string, tone: "success" | "error") => void }) {
  const client = useQueryClient()
  const canLabels = useCanPrintLabels()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<GrnPrintMode | null>(null)
  const [asking, setAsking] = useState(false)
  const [fallback, setFallback] = useState("")
  const [dialogError, setDialogError] = useState("")
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const menu = useRef<HTMLDivElement | null>(null)
  const reprint = useReasonChoice("LABEL_REPRINT", receipt.plant_id, { required: false, enabled: asking })
  const reels = reelCount(receipt)

  useLayoutEffect(() => {
    if (!open || !trigger.current) return
    const place = () => {
      const rect = trigger.current!.getBoundingClientRect()
      const height = 132
      const up = rect.bottom + height + 8 > window.innerHeight && rect.top > height + 8
      setPosition({ top: up ? rect.top - height - 6 : rect.bottom + 6, left: Math.max(8, Math.min(window.innerWidth - 232, rect.right - 224)) })
    }
    place()
    window.addEventListener("scroll", place, true)
    window.addEventListener("resize", place)
    return () => { window.removeEventListener("scroll", place, true); window.removeEventListener("resize", place) }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node
      if (!menu.current?.contains(target) && !trigger.current?.contains(target)) setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setOpen(false); trigger.current?.focus() }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault()
        const nodes = Array.from(menu.current?.querySelectorAll<HTMLElement>("[role=menuitem]") || [])
        const index = nodes.indexOf(document.activeElement as HTMLElement)
        nodes[(index + (event.key === "ArrowDown" ? 1 : -1) + nodes.length) % nodes.length]?.focus()
      }
    }
    document.addEventListener("pointerdown", onPointer)
    document.addEventListener("keydown", onKey)
    return () => { document.removeEventListener("pointerdown", onPointer); document.removeEventListener("keydown", onKey) }
  }, [open])

  useEffect(() => {
    if (open && position) menu.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus()
  }, [open, position])

  async function print(mode: GrnPrintMode) {
    setBusy(mode); setFallback(""); setDialogError("")
    const reason = mode === "GRN_LABELS" && reprint.value.code ? { code: reprint.value.code, note: reprint.value.note } : undefined
    const result = await openPdf(() => grnPrintApi.one(receipt.id, mode, reason))
    setBusy(null)
    if (result.ok) {
      setAsking(false); reprint.reset()
      setFallback(result.url)
      client.invalidateQueries({ queryKey: ["grn-prints", receipt.id] })
      onNotice?.(`${receipt.grn_no || "GRN"} printed${mode === "GRN_LABELS" ? " with its reel labels" : ""}. The print is logged on the GRN.`, "success")
    } else if (mode === "GRN_LABELS") {
      setDialogError(result.message)
    } else {
      onNotice?.(result.message, "error")
    }
  }

  const items: Array<{ key: string; label: string; icon: typeof FileText; onSelect?: () => void; href?: string }> = [
    { key: "grn", label: "GRN with reels (A4)", icon: FileText, onSelect: () => print("GRN") },
    ...(canLabels && reels ? [{ key: "both", label: "GRN + reel labels", icon: Printer, onSelect: () => { setDialogError(""); setAsking(true) } }] : []),
    ...(canLabels && reels ? [onPage
      ? { key: "labels", label: "Reel labels only", icon: Tags, onSelect: () => document.getElementById("grn-labels")?.scrollIntoView({ behavior: "smooth", block: "start" }) }
      : { key: "labels", label: "Reel labels only", icon: Tags, href: `/purchase/receipts/${receipt.id}#grn-labels` }] : []),
  ]

  return (
    <>
      <button ref={trigger} type="button" aria-haspopup="menu" aria-expanded={open} disabled={Boolean(busy)} data-testid="grn-print-menu"
        aria-label={`Print ${receipt.grn_no || "GRN"}`} onClick={() => setOpen((value) => !value)}
        className="erp-btn-secondary max-sm:h-11">
        <Printer className="h-4 w-4" aria-hidden="true" />{busy ? "Preparing…" : "Print"}<ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {fallback && onPage ? <a className="text-[12px] font-semibold text-signal-cyan-ink underline underline-offset-2" href={fallback} target="_blank" rel="noreferrer">Open the last print</a> : null}
      {open && position && typeof document !== "undefined" ? createPortal(
        <div ref={menu} role="menu" aria-label={`Print ${receipt.grn_no || "GRN"}`} className="tube-popover fixed w-56 !min-w-0 !p-1" style={{ top: position.top, left: position.left }}>
          {items.map((item) => {
            const Icon = item.icon
            const cls = "flex min-h-11 w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[13px] outline-none transition-colors hover:bg-foreground/[.05] focus-visible:bg-foreground/[.06] sm:min-h-9"
            return item.href ? (
              <Link key={item.key} href={item.href} role="menuitem" className={cls} onClick={() => setOpen(false)}><Icon className="h-3.5 w-3.5 opacity-80" aria-hidden="true" />{item.label}</Link>
            ) : (
              <button key={item.key} type="button" role="menuitem" className={cls} data-testid={`grn-print-${item.key}`} onClick={() => { setOpen(false); item.onSelect?.() }}>
                <Icon className="h-3.5 w-3.5 opacity-80" aria-hidden="true" />{item.label}
              </button>
            )
          })}
        </div>,
        document.body,
      ) : null}
      <Modal open={asking} onClose={() => setAsking(false)} eyebrow={receipt.grn_no || "GRN"} title="Print the GRN and its reel labels" size="sm"
        footer={<>
          <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => setAsking(false)}>Cancel</button>
          <button type="button" className="erp-btn-primary max-sm:h-11" disabled={busy === "GRN_LABELS"} onClick={() => { if (reprint.validate()) print("GRN_LABELS") }} data-testid="grn-print-labels-go">
            <Printer className="h-4 w-4" aria-hidden="true" />{busy === "GRN_LABELS" ? "Preparing…" : "Print"}
          </button>
        </>}>
        <div className="space-y-3">
          <p className="text-[13px] leading-5 text-foreground">The A4 GRN, then the label of each of its {reels} {reels === 1 ? "reel" : "reels"} on A4 sheets of 8. Labels printed before need the reprint reason.</p>
          <ReasonPicker category="LABEL_REPRINT" plantId={receipt.plant_id} label="Reprint reason (if printed before)" required={false} value={reprint.value}
            onChange={reprint.setValue} showErrors={reprint.touched} compact testIdPrefix="grn-print-reprint" />
          {dialogError ? <p role="alert" className="rounded-lg border border-signal-rose-line bg-signal-rose-soft px-3 py-2 text-[12.5px] text-signal-rose-ink">{dialogError}</p> : null}
        </div>
      </Modal>
    </>
  )
}

/** The GRN's print history (who and when), from the print log. */
export function GrnPrintHistory({ receiptId }: { receiptId: string }) {
  const { activePlant } = useAuth()
  const query = useQuery({ queryKey: ["grn-prints", receiptId, activePlant], enabled: Boolean(receiptId && activePlant && activePlant !== "ALL"), queryFn: () => grnPrintApi.history(receiptId) })
  const rows = query.data?.items || []
  return (
    <details className="mt-4" data-testid="grn-print-history">
      <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold sm:min-h-0">Print history{query.data ? ` · ${rows.length}` : ""}</summary>
      {query.isLoading ? <p className="mt-2 text-xs text-muted-foreground" role="status">Loading…</p> : null}
      {query.isError ? <p className="mt-2 text-xs text-signal-rose-ink" role="alert">The print history could not be loaded.</p> : null}
      {query.isSuccess && !rows.length ? <p className="mt-2 text-xs text-muted-foreground">Not printed yet.</p> : null}
      <ol className="mt-2 space-y-1.5">
        {rows.map((row) => (
          <li key={row.id} className={cn("border-l-2 border-signal-cyan-line pl-3 text-xs leading-5")}>
            <strong>{row.mode_label}</strong> · {row.printed_by_name} · {timeText(row.printed_at)}
            {row.with_other_grns ? <span className="text-muted-foreground"> · with {row.with_other_grns} other {row.with_other_grns === 1 ? "GRN" : "GRNs"}</span> : null}
          </li>
        ))}
      </ol>
    </details>
  )
}
