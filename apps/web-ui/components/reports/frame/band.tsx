"use client"

// 30 Nov 2026 Reports R0: the headline band ("today in one line" + 3–4 key chips) and the missing-data line.
import type { CSSProperties, ReactNode } from "react"
import Link from "next/link"

import { DataLine, type DataNote } from "@/components/reports/kpi-info"
import { cn } from "@/lib/utils"

import { unitWord } from "./format"
import { Skeleton } from "./motion"
import { PartError, type PartState } from "./states"

export type HeadlineChip = {
  label: string
  /** The figure, already in words ("11,400", "₹1.21"). */
  value: ReactNode
  unit?: string
  detail?: ReactNode
  tone?: "alert" | "warn" | "good" | null
  href?: string
}

/** "1 card", not "1 cards": the chip's value is words, so read it back as a number. */
function chipUnit(chip: HeadlineChip): string {
  const text = typeof chip.value === "number" || typeof chip.value === "string" ? String(chip.value).replace(/,/g, "") : ""
  return unitWord(chip.unit || "", text !== "" && Number.isFinite(Number(text)) ? Number(text) : null)
}

/**
 * The first thing on a report: a title cell ("Today, 30 Nov"), one sentence that says how things stand, and
 * 3–4 chips with the key figures. Each chip can open its rows.
 */
export function HeadlineBand({ title, sentence, chips, state, className }: {
  title: ReactNode
  /** "Packed 95% of today's plan; 3 challans out; 1 card stopped at Process." */
  sentence?: ReactNode
  chips: HeadlineChip[]
  state?: PartState
  className?: string
}) {
  return (
    <section aria-label={typeof title === "string" ? title : "Headline"} className={cn("rf-band flex min-w-0 flex-wrap overflow-hidden rounded-xl border border-border bg-card", className)}>
      <div className="flex min-w-[220px] flex-[1_1_260px] flex-col justify-center gap-0.5 border-border bg-accent/70 px-4 py-2.5 max-sm:border-b sm:border-r">
        <p className="text-[13.5px] font-bold text-accent-foreground">{title}</p>
        {state?.loading ? <Skeleton className="h-3.5 w-56 rounded" /> : sentence ? <p className="rf-swap text-[12.5px] leading-5 text-foreground/80">{sentence}</p> : null}
      </div>
      {state?.error ? (
        <div className="flex flex-[3_1_400px] items-center px-4 py-2.5"><PartError compact reason={state.error} onRetry={state.retry} /></div>
      ) : (
        chips.map((chip, index) => {
          const body = (
            <>
              <span className="block text-[11px] font-bold uppercase tracking-[.04em] text-muted-foreground">{chip.label}</span>
              {state?.loading ? (
                <Skeleton className="mt-1 h-5 w-20 rounded" />
              ) : (
                <span style={{ "--rf-delay": `${index * 60}ms` } as CSSProperties} className={cn("rf-swap block whitespace-nowrap text-[16px] font-extrabold tabular-nums", chip.tone === "alert" && "text-signal-rose-ink", chip.tone === "warn" && "text-signal-amber-ink", chip.tone === "good" && "text-signal-emerald-ink")}>
                  {chip.value}
                  {chip.unit ? <small className="ml-1 text-[12px] font-semibold text-muted-foreground">{chipUnit(chip)}</small> : null}
                </span>
              )}
              {chip.detail && !state?.loading ? <span className="block text-[12px] leading-5 text-muted-foreground">{chip.detail}</span> : null}
            </>
          )
          // five chips fit beside the title on a laptop at 150 px; six or more get narrower cells so none wraps alone
          const cell = cn("min-w-0 py-2.5", chips.length > 5 ? "flex-[1_1_112px] px-3" : "flex-[1_1_150px] px-4", index < chips.length - 1 && "border-r border-border", "max-sm:basis-1/2 max-sm:border-b max-sm:[&:nth-last-child(-n+2)]:border-b-0")
          return chip.href && !state?.loading ? (
            <Link key={chip.label} href={chip.href} className={cn(cell, "rf-row rf-focus")}>{body}</Link>
          ) : (
            <div key={chip.label} className={cell}>{body}</div>
          )
        })
      )}
    </section>
  )
}

/** A server data note (meta.data_notes) or a plain one. */
export type MissingNote = DataNote | { key?: string; text: string; href?: string | null } | string | null | undefined | false

/**
 * One amber line under the KPIs naming what is missing and where to fix it ("Missing data: 1 open order has no
 * rate · 91 floor runs have no times"). Renders nothing when nothing is missing. Repeated notes (same key or
 * text) show once.
 */
export function MissingData({ notes, className }: { notes: MissingNote[]; className?: string }) {
  const seen = new Set<string>()
  const clean: DataNote[] = []
  for (const note of notes) {
    if (!note) continue
    const item = typeof note === "string" ? { text: note } : { text: note.text, href: note.href || undefined }
    const key = (typeof note === "object" && "key" in note && note.key) || item.text
    if (!item.text || seen.has(String(key))) continue
    seen.add(String(key))
    clean.push(item)
  }
  if (!clean.length) return null
  return <DataLine notes={clean} className={cn("text-[12.5px] [&_a]:text-signal-amber-ink [&>span:not(:first-child)]:text-signal-amber-ink", className)} />
}
