"use client"

// 30 Nov: small pieces of the Stock balances page (theme tokens only; dark mode is generated from them).
import type { ReactNode } from "react"

import { STOCK_COLORS, num } from "@/components/inventory/stock-overview/format"
import type { RegisterRow } from "@/hooks/use-stock-register"
import type { StockTypeKey } from "@/hooks/use-stock-summary"
import { cn } from "@/lib/utils"

/** A quantity in its own unit: pcs whole, kg / L with up to 1 decimal. */
export function q(value: unknown, unit: string) {
  return num(value, unit === "pcs" ? 0 : 1)
}

export function QtyCell({ value, unit, strong, muted, zeroDash = true }: { value: number; unit: string; strong?: boolean; muted?: boolean; zeroDash?: boolean }) {
  if (zeroDash && Math.abs(value) < 0.0005) return <span className="text-muted-foreground/70">—</span>
  return (
    <span className={cn("tabular-nums", strong && "font-semibold text-foreground", muted && "text-muted-foreground")}>
      {q(value, unit)}
      <small className="ml-0.5 text-[11px] font-medium text-muted-foreground">{unit}</small>
    </span>
  )
}

export const SPLIT_PARTS = [
  { key: "usable", label: "Usable", color: STOCK_COLORS.usable },
  { key: "reserved", label: "Reserved", color: STOCK_COLORS.reserved },
  { key: "qc_pending", label: "QC pending", color: STOCK_COLORS.qc },
  { key: "hold", label: "On hold", color: STOCK_COLORS.hold },
] as const

type SplitLike = Pick<RegisterRow, "usable" | "reserved" | "qc_pending" | "hold"> & { reorder_level?: number | null; unit: string }

export function splitWords(row: SplitLike) {
  const parts = SPLIT_PARTS.map((part) => `${part.label} ${q(row[part.key], row.unit)} ${row.unit}`).join(", ")
  return `${parts}. Reorder level ${row.reorder_level ? `${q(row.reorder_level, row.unit)} ${row.unit}` : "not set"}.`
}

/** Usable / reserved / QC / hold as one bar, with the reorder level as a line. Each row on its own scale. */
export function SplitBar({ row, height = "h-3", className }: { row: SplitLike; height?: string; className?: string }) {
  const total = row.usable + row.reserved + row.qc_pending + row.hold
  const scale = Math.max(total, row.reorder_level || 0)
  const words = splitWords(row)
  const width = (value: number) => `${scale > 0 ? Math.max(0, (value / scale) * 100) : 0}%`
  return (
    <div className={cn("relative flex w-full rounded-[4px] bg-muted", height, className)} role="img" aria-label={words} title={words}>
      {SPLIT_PARTS.map((part, index) => (
        <span
          key={part.key}
          className={cn("block h-full", index === 0 && "rounded-l-[4px]")}
          style={{ width: width(row[part.key]), background: part.color }}
        />
      ))}
      {row.reorder_level ? (
        <span aria-hidden="true" className="absolute -bottom-[3px] -top-[3px] w-0.5 rounded-full bg-foreground" style={{ left: `min(calc(100% - 2px), ${width(row.reorder_level)})` }} />
      ) : null}
    </div>
  )
}

export function SplitLegend({ className }: { className?: string }) {
  return (
    <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-muted-foreground", className)}>
      {SPLIT_PARTS.map((part) => (
        <span key={part.key} className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: part.color }} />
          {part.label}
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5">
        <span aria-hidden="true" className="inline-block h-3 w-0.5 rounded-full bg-foreground" />
        Reorder level
      </span>
    </div>
  )
}

const TYPE_TONE: Record<StockTypeKey, string> = {
  PAPER: "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink",
  PARCHMENT: "border-signal-violet-line bg-signal-violet-soft text-signal-violet-ink",
  ADHESIVE: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink",
  PACKAGING: "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink",
  FINISHED_GOODS: "border-signal-blue-line bg-signal-blue-soft text-signal-blue-ink",
  OTHER: "border-border bg-muted text-muted-foreground",
}

export function TypeBadge({ type, label }: { type: StockTypeKey; label: string }) {
  return <span className={cn("inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-semibold", TYPE_TONE[type] || TYPE_TONE.OTHER)}>{label}</span>
}

export function LowBadge({ low }: { low: RegisterRow["low"] }) {
  if (!low) return null
  return low === "CRITICAL" ? (
    <span className="inline-flex whitespace-nowrap rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11px] font-semibold text-signal-rose-ink">Below safety stock</span>
  ) : (
    <span className="inline-flex whitespace-nowrap rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[11px] font-semibold text-signal-amber-ink">Below reorder</span>
  )
}

export function CoverWords({ days }: { days: number | null }) {
  if (days === null || days === undefined) return <span className="whitespace-nowrap text-[12px] text-muted-foreground">No use</span>
  const rounded = Math.round(days)
  const tone = days < 10 ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" : days < 15 ? "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink" : "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
  const word = days < 10 ? " · low" : days < 15 ? " · watch" : ""
  return <span className={cn("inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[11.5px] font-semibold tabular-nums", tone)}>{rounded > 999 ? "999+" : num(rounded)} d{word}</span>
}

export function StatusPill({ status, word }: { status: string; word: string }) {
  const tone =
    status === "UNRESTRICTED"
      ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
      : status === "QC_HOLD"
        ? "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink"
        : "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink"
  return <span className={cn("inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-semibold", tone)}>{word}</span>
}

export function Segmented<T extends string>({ label, value, options, onChange, className }: {
  label: string
  value: T
  options: ReadonlyArray<{ key: T; label: ReactNode; count?: number }>
  onChange: (key: T) => void
  className?: string
}) {
  return (
    <div role="group" aria-label={label} className={cn("inline-flex max-w-full overflow-x-auto rounded-lg border border-border bg-card", className)}>
      {options.map((option) => (
        <button
          key={option.key}
          type="button"
          aria-pressed={value === option.key}
          onClick={() => onChange(option.key)}
          className={cn(
            "inline-flex min-h-9 items-center gap-1.5 whitespace-nowrap border-r border-border px-3 text-[12.5px] font-semibold last:border-r-0 max-sm:min-h-11",
            value === option.key ? "bg-foreground text-background" : "text-foreground hover:bg-muted",
          )}
        >
          {option.label}
          {typeof option.count === "number" ? (
            <span className={cn("rounded-full px-1.5 text-[10.5px] font-bold tabular-nums", value === option.key ? "bg-background/20" : "bg-muted text-muted-foreground")}>{num(option.count)}</span>
          ) : null}
        </button>
      ))}
    </div>
  )
}

export function Toggle({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (next: boolean) => void; hint?: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      title={hint}
      className={cn(
        "inline-flex min-h-9 items-center gap-2 whitespace-nowrap rounded-lg border px-2.5 text-[12.5px] font-semibold transition-colors max-sm:min-h-11",
        checked ? "border-primary/50 bg-primary/10 text-foreground" : "border-border bg-card text-muted-foreground hover:text-foreground",
      )}
    >
      <span aria-hidden="true" className={cn("relative inline-block h-4 w-7 rounded-full transition-colors", checked ? "bg-primary" : "bg-muted-foreground/30")}>
        <span className={cn("absolute top-0.5 h-3 w-3 rounded-full bg-background shadow transition-all", checked ? "left-[14px]" : "left-0.5")} />
      </span>
      {label}
    </button>
  )
}
