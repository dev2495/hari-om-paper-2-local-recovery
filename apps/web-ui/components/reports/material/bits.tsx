"use client"

// 30 Nov 2026 Reports R4: small shared pieces of the material reports (Material check, Quality, Suppliers &
// paper, Slitting): a status pill said in words (never colour alone), reasons with their fix links, and a
// collapsible group that shows its count before it is opened.
import { useId, useState, type ReactNode } from "react"
import Link from "next/link"
import { ChevronDown, ChevronRight } from "lucide-react"

import { cn } from "@/lib/utils"

export type PillTone = "good" | "warn" | "alert" | "muted" | "info"

const PILL: Record<PillTone, string> = {
  good: "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink",
  warn: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink",
  alert: "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink",
  muted: "border-border bg-muted text-muted-foreground",
  info: "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink",
}

export function Pill({ tone = "muted", children, className, title }: { tone?: PillTone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn("inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 text-[11.5px] font-semibold", PILL[tone], className)}>
      {children}
    </span>
  )
}

export type Reason = { key: string; text: string; href?: string | null; href_label?: string | null }

/** The reasons in words, each with its link when it has one. */
export function Reasons({ reasons, compact = false }: { reasons?: Reason[] | null; compact?: boolean }) {
  if (!reasons?.length) return <span className="text-muted-foreground">—</span>
  return (
    <ul className={cn("space-y-0.5", compact ? "text-[12px]" : "text-[12.5px]")}>
      {reasons.map((reason, index) => (
        <li key={`${reason.key}-${index}`} className="leading-5">
          {reason.text}
          {reason.href ? (
            <>
              {" · "}
              <Link href={reason.href} className="font-semibold text-primary hover:underline" onClick={(event) => event.stopPropagation()}>
                {reason.href_label || "Open"} ›
              </Link>
            </>
          ) : null}
        </li>
      ))}
    </ul>
  )
}

/** A group of rows that shows its title and count; open it to see the rows (keyboard and screen reader friendly). */
export function Collapsible({ title, count, meta, defaultOpen = false, tone, children }: {
  title: ReactNode
  count?: ReactNode
  meta?: ReactNode
  defaultOpen?: boolean
  tone?: PillTone
  children: ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  const id = useId()
  return (
    <div className="rounded-lg border border-border">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((value) => !value)}
        className="rf-row rf-focus flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left max-sm:min-h-11"
      >
        {open ? <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" /> : <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-semibold">{title}</span>
          {meta ? <span className="block text-[12px] text-muted-foreground">{meta}</span> : null}
        </span>
        {count !== undefined ? <Pill tone={tone || "muted"} className="tabular-nums">{count}</Pill> : null}
      </button>
      {open ? <div id={id} className="rf-swap border-t border-border px-3 py-2">{children}</div> : null}
    </div>
  )
}
