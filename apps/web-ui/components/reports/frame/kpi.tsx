"use client"

// 30 Nov 2026 Reports R0: the KPI tile and row of every report (from Stock overview's tiles and the owner
// sample). A tile: label, Now / period tag, ⓘ, the value with its unit counting up from the value before,
// one line of detail, a compare line ("▲ 12% vs Oct"), a thin bar or sparkline, and a tap that opens the
// rows behind it. Its three honest states: loading (frame + shimmer, never 0), "Couldn't load · Retry" with
// the reason, and "Not measured" / "Count needed" with the reason and a fix link.
import type { ReactNode } from "react"
import Link from "next/link"

import { KpiInfo, PartError, type KpiInfoSpec } from "@/components/reports/kpi-info"
import { cn } from "@/lib/utils"

import { compareWords, inrShort, inrWords, num, pct, unitWord, type CompareKind } from "./format"
import { Skeleton, Stagger, useCountUp } from "./motion"
import { ScopeTag, type Scope } from "./scope-tag"
import { NotMeasured, type NotMeasuredSpec, type PartState } from "./states"

/** How the value is written. "inr": ₹ in lakh / crore; "percent": 86%; "number": en-IN with `unit` after it. */
export type KpiFormat = "inr" | "percent" | "number"

export type KpiCompare = {
  /** The same figure for the period before (null / undefined: no compare line). */
  previous: number | null | undefined
  /** "Oct", "yesterday", "1–15 Oct" (useReportPeriod().compareLabel). */
  label: string
  /** "relative" (default: ▲ 12%) or "points" (percent figures: ▲ 4 points). Percent tiles default to points. */
  kind?: CompareKind
  /** Which way is good: "up" (default) green when up; "down" for late, rejects, lead time; "none" stays grey. */
  good?: "up" | "down" | "none"
}

export type KpiTileProps = {
  label: string
  /** "period" (with periodTag, e.g. "Nov") or "now". Leave out for figures that are neither. */
  scope?: Scope
  periodTag?: string
  /** The number. null / undefined with no state and no notMeasured renders "—". */
  value: number | null | undefined
  format?: KpiFormat
  /** Unit after the number ("pcs", "kg", "orders", "days"). ₹ and % tiles set their own. */
  unit?: string
  /** Most decimals shown (number format: 0, percent: 1). */
  digits?: number
  /** One line under the value. */
  detail?: ReactNode
  compare?: KpiCompare
  /** Free text in the compare line's place when there is no previous value ("₹16.8 lakh waits for approval"). */
  note?: ReactNode
  noteTone?: "muted" | "warn" | "alert"
  /** A thin bar or a sparkline (charts: <MiniBar>, <Sparkline>). */
  visual?: ReactNode
  /** The ⓘ text (how it is worked out, period, calculated at, rows link). */
  info?: KpiInfoSpec
  /** A tap opens the rows behind it: a link… */
  href?: string
  /** …or something on this page (a drawer). */
  onOpen?: () => void
  /** loading / error / retry of the part this tile reads. */
  state?: PartState
  /** The figure was not measured: grey words with the reason, never 0. */
  notMeasured?: NotMeasuredSpec | null
  /** Amber edge (needs a look) or rose value (bad). Status is also in the words. */
  tone?: "warn" | "alert" | null
  className?: string
  testId?: string
}

function formatValue(value: number, format: KpiFormat, digits: number | undefined, scaleFrom: number): { main: string; unit: string } {
  if (format === "inr") {
    const target = inrShort(scaleFrom)
    if (target.unit === "crore") return { main: `₹${num(value / 1_00_00_000, digits ?? 2)}`, unit: "crore" }
    if (target.unit === "lakh") return { main: `₹${num(value / 1_00_000, digits ?? (Math.abs(scaleFrom) >= 10_00_000 ? 1 : 2))}`, unit: "lakh" }
    return { main: `₹${num(value)}`, unit: "" }
  }
  if (format === "percent") return { main: num(value, digits ?? (Math.abs(scaleFrom) >= 100 ? 0 : 1)), unit: "%" }
  return { main: num(value, digits ?? 0), unit: "" }
}

/** The compare line on its own ("▲ 12% vs Oct"), coloured by which way is good, said in words. */
export function CompareLine({ current, compare, format = "number", unit, className }: { current: number | null | undefined; compare: KpiCompare; format?: KpiFormat; unit?: string; className?: string }) {
  const kind = compare.kind || (format === "percent" ? "points" : "relative")
  const words = compareWords(current, compare.previous, compare.label, kind, (value) =>
    format === "inr" ? inrWords(value) : format === "percent" ? pct(value) : `${num(value)}${unit ? ` ${unit}` : ""}`,
  )
  if (!words) return null
  const good = compare.good || "up"
  const tone =
    words.direction === "flat" || good === "none"
      ? "text-muted-foreground"
      : (words.direction === "up") === (good === "up")
        ? "text-signal-emerald-ink"
        : "text-signal-rose-ink"
  return (
    <p className={cn("text-[11.5px] font-bold", tone, className)} title={`${compare.label}: ${words.previousText}`}>
      {words.text}
      <span className="font-semibold opacity-80"> ({words.previousText})</span>
    </p>
  )
}

export function KpiTile({
  label,
  scope,
  periodTag,
  value,
  format = "number",
  unit,
  digits,
  detail,
  compare,
  note,
  noteTone = "muted",
  visual,
  info,
  href,
  onOpen,
  state,
  notMeasured,
  tone,
  className,
  testId,
}: KpiTileProps) {
  const loading = Boolean(state?.loading)
  const failed = !loading && Boolean(state?.error)
  const measured = !loading && !failed && !notMeasured && value !== null && value !== undefined && Number.isFinite(Number(value))
  const shown = useCountUp(measured ? Number(value) : null)
  const clickable = !loading && !failed && (href || onOpen)
  const parts = shown !== null && measured ? formatValue(shown, format, digits, Number(value)) : null
  const shownUnit = parts?.unit || (format === "number" && unit ? unitWord(unit, Number(value)) : "") // "1 card", not "1 cards"

  return (
    <div
      data-testid={testId}
      className={cn(
        "rf-kpi relative flex min-w-0 flex-col rounded-xl border bg-card px-3.5 pb-3 pt-2.5",
        clickable && "rf-lift cursor-pointer",
        tone === "warn" ? "border-signal-amber-line bg-[linear-gradient(180deg,hsl(var(--signal-amber-soft)/.55),hsl(var(--card))_60%)]" : "border-border",
        className,
      )}
    >
      {clickable && href ? <Link href={href} className="rf-focus absolute inset-0 z-0 rounded-xl" aria-label={`Open the rows behind ${label}`} /> : null}
      {clickable && !href && onOpen ? <button type="button" onClick={onOpen} className="rf-focus absolute inset-0 z-0 rounded-xl" aria-label={`Open the rows behind ${label}`} /> : null}
      <div className="pointer-events-none relative z-[1] flex items-center gap-1.5">
        {scope ? <ScopeTag scope={scope} label={periodTag} /> : null}
        <p className="min-w-0 text-[11.5px] font-semibold leading-tight text-muted-foreground max-sm:line-clamp-2 sm:truncate" title={label}>{label}</p>
        {info ? <KpiInfo label={label} spec={info} className="pointer-events-auto relative z-10 ml-auto" /> : null}
      </div>
      <div className="rf-kpi-body pointer-events-none relative z-[1] mt-1 min-h-[52px]">
        {loading ? (
          <div role="status" aria-label={`${label}: loading`}>
            <Skeleton className="mt-1 h-6 w-28 rounded-md" />
            <Skeleton className="mt-2 h-3 w-36 rounded" />
          </div>
        ) : failed ? (
          <div className="pointer-events-auto relative z-10 mt-0.5"><PartError compact reason={state?.error || undefined} onRetry={state?.retry} /></div>
        ) : notMeasured ? (
          <div className="pointer-events-auto relative z-10"><NotMeasured compact {...notMeasured} /></div>
        ) : (
          <div className="rf-swap">
            <p className={cn("rf-kpi-value whitespace-nowrap text-[21px] font-bold leading-7 tracking-tight tabular-nums", tone === "alert" && "text-signal-rose-ink")}>
              {parts ? parts.main : "—"}
              {parts && shownUnit ? <small className="ml-1 text-[12.5px] font-semibold text-muted-foreground">{shownUnit}</small> : null}
            </p>
            {detail ? <div className="rf-kpi-detail text-[12px] leading-5 text-muted-foreground [&_b]:font-semibold [&_b]:text-foreground">{detail}</div> : null}
            {compare && measured ? <CompareLine current={Number(value)} compare={compare} format={format} unit={unit} /> : null}
            {note ? (
              <p className={cn("text-[11.5px] font-semibold", noteTone === "warn" ? "text-signal-amber-ink" : noteTone === "alert" ? "text-signal-rose-ink" : "text-muted-foreground")}>{note}</p>
            ) : null}
          </div>
        )}
      </div>
      {visual && measured ? <div className="rf-kpi-visual pointer-events-none relative z-[1] mt-auto pt-1.5">{visual}</div> : null}
    </div>
  )
}

/** 4 to 6 tiles, the most important first: 2 across on a phone, 3 on a laptop, all on a wide screen. */
export function KpiRow({ children, cols = 6, dense, className }: { children: ReactNode; cols?: 3 | 4 | 5 | 6; /** Compact tiles below `sm` (smaller padding and value, short sparkline). */ dense?: boolean; className?: string }) {
  // With the sidebar open a 1366 px screen has ~1150 px for the page: 3 across there, all across from 1536 px.
  const wide = { 3: "md:grid-cols-3", 4: "lg:grid-cols-4", 5: "md:grid-cols-3 2xl:grid-cols-5", 6: "md:grid-cols-3 2xl:grid-cols-6" }[cols]
  return <Stagger className={cn("rf-kpi-row grid grid-cols-2 gap-2.5", dense && "rf-kpi-row-dense", wide, className)}>{children}</Stagger>
}
