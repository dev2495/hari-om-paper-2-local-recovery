"use client"

// 30 Nov 2026 Stream E: trust notes for every KPI card.
// - KpiInfo: the ⓘ button with how the number is worked out, the period, when it was calculated and a link to the rows.
// - DataLine: one muted line under the KPIs naming what is missing ("3 items have no cost · 23 orders have no rate").
// - PartError: what a card shows when its part failed ("Couldn't load · Retry" with the reason), never a false 0.
import { useEffect, useId, useRef, useState, type ReactNode } from "react"
import Link from "next/link"
import { Info, RotateCw } from "lucide-react"

import { cn } from "@/lib/utils"

export type KpiInfoSpec = {
  /** How the number is worked out, in one or two plain sentences. */
  how: string
  /** The period it covers, in words ("1 Nov 2026 – 30 Nov 2026", "Right now"). */
  period?: string
  /** ISO time the server calculated it. */
  calculatedAt?: string | null
  /** The rows behind the number. */
  rowsHref?: string
  rowsLabel?: string
}

export type DataNote = { text: string; href?: string }

/** Server meta → "30 Nov 2026, 6:42 pm". */
export function formatCalculatedAt(value?: string | null) {
  if (!value) return null
  const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`)
  if (Number.isNaN(at.getTime())) return null
  const day = at.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
  const time = at.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: "Asia/Kolkata" })
  return `${day}, ${time}`
}

/** "2026-11-01" + "2026-11-30" → "1 Nov 2026 – 30 Nov 2026". */
export function formatPeriod(start?: string | null, end?: string | null) {
  const word = (text?: string | null) => {
    if (!text) return null
    const day = new Date(`${String(text).slice(0, 10)}T00:00:00+05:30`)
    return Number.isNaN(day.getTime()) ? null : day.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
  }
  const a = word(start)
  const b = word(end)
  if (a && b) return a === b ? a : `${a} – ${b}`
  return a || b || undefined
}

/** The error text a part shows: the server's reason when it sent one. */
export function partErrorReason(error: unknown): string {
  if (!error) return ""
  if (typeof error === "string") return error
  const anyError = error as any
  const status = Number(anyError?.response?.status || 0)
  const detail = anyError?.response?.data?.detail
  if (status === 403) return typeof detail === "string" && detail ? detail : "Not available for your role."
  if (typeof detail === "string" && detail) return detail
  if (anyError?.code === "ECONNABORTED") return "The server took too long to answer."
  return anyError?.message ? String(anyError.message) : "The server did not answer."
}

export function KpiInfo({ label, spec, className }: { label: string; spec: KpiInfoSpec; className?: string }) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLSpanElement | null>(null)
  const panelId = useId()

  useEffect(() => {
    if (!open) return
    const close = (event: MouseEvent | TouchEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false)
    }
    document.addEventListener("mousedown", close)
    document.addEventListener("touchstart", close)
    document.addEventListener("keydown", escape)
    return () => {
      document.removeEventListener("mousedown", close)
      document.removeEventListener("touchstart", close)
      document.removeEventListener("keydown", escape)
    }
  }, [open])

  const calculated = formatCalculatedAt(spec.calculatedAt)
  return (
    <span ref={wrapRef} className={cn("relative inline-flex", className)}>
      <button
        type="button"
        aria-label={`How "${label}" is worked out`}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={(event) => {
          event.preventDefault()
          event.stopPropagation()
          setOpen((value) => !value)
        }}
        className="-m-2 inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        <Info className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {open ? (
        <span
          id={panelId}
          role="dialog"
          aria-label={label}
          onClick={(event) => event.stopPropagation()}
          className="absolute right-0 top-7 z-50 block w-72 max-w-[80vw] rounded-xl border border-border bg-popover p-3 text-left text-[12.5px] font-normal leading-5 text-popover-foreground shadow-lg"
        >
          <span className="block font-semibold text-foreground">{label}</span>
          <span className="mt-1 block text-muted-foreground">{spec.how}</span>
          {spec.period ? (
            <span className="mt-2 block">
              <span className="text-muted-foreground">Period: </span>
              {spec.period}
            </span>
          ) : null}
          {calculated ? (
            <span className="block">
              <span className="text-muted-foreground">Calculated: </span>
              {calculated}
            </span>
          ) : null}
          {spec.rowsHref ? (
            <Link href={spec.rowsHref} className="mt-2 inline-block font-semibold text-primary hover:underline" onClick={(event) => event.stopPropagation()}>
              {spec.rowsLabel || "See the rows"} ›
            </Link>
          ) : null}
        </span>
      ) : null}
    </span>
  )
}

/** One muted line under the KPIs naming what is missing. Renders nothing when nothing is missing. */
export function DataLine({ notes, className }: { notes: Array<DataNote | string | null | undefined | false>; className?: string }) {
  const items = notes.filter(Boolean).map((note) => (typeof note === "string" ? { text: note } : (note as DataNote)))
  if (!items.length) return null
  return (
    <p className={cn("flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[12px] text-muted-foreground", className)} aria-label="What is missing from these numbers">
      <span className="font-semibold text-signal-amber-ink">Missing data:</span>
      {items.map((note, index) => (
        <span key={`${note.text}-${index}`} className="inline-flex items-center gap-1.5">
          {index > 0 ? <span aria-hidden="true">·</span> : null}
          {note.href ? (
            <Link href={note.href} className="underline decoration-dotted underline-offset-2 hover:text-foreground">
              {note.text}
            </Link>
          ) : (
            note.text
          )}
        </span>
      ))}
    </p>
  )
}

/** What a card or panel shows when its part failed: never a 0. */
export function PartError({ reason, onRetry, compact = false }: { reason?: string; onRetry?: () => void; compact?: boolean }) {
  return (
    <span role="status" className={cn("block text-signal-rose-ink", compact ? "text-[12px]" : "text-[13px]")}>
      <span className="font-semibold">Couldn&apos;t load</span>
      {onRetry ? (
        <>
          {" · "}
          <button
            type="button"
            onClick={(event) => {
              event.preventDefault()
              event.stopPropagation()
              onRetry()
            }}
            className="inline-flex min-h-[28px] items-center gap-1 font-semibold underline underline-offset-2 hover:text-foreground"
          >
            <RotateCw className="h-3 w-3" aria-hidden="true" />
            Retry
          </button>
        </>
      ) : null}
      {reason ? <span className="mt-0.5 block text-[11.5px] font-normal text-muted-foreground">{reason}</span> : null}
    </span>
  )
}

/** The frame a panel shows while its data loads. */
export function PartLoading({ label = "Loading…", children }: { label?: string; children?: ReactNode }) {
  return (
    <span role="status" aria-live="polite" className="block text-[13px] text-muted-foreground">
      {label}
      {children}
    </span>
  )
}
