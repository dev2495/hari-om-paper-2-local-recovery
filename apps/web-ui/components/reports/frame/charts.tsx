"use client"

// 30 Nov 2026 Reports R0: chart helpers on recharts with the house palette and rules.
// - One unit per chart: a chart takes ONE `unit` and formats every axis tick and tooltip with it. Bamboos,
//   pcs, kg and ₹ never share an axis; put stages side by side as small charts instead.
// - en-IN axis numbers, ₹ ticks in lakh / crore ("₹38 L", "₹1.2 Cr"), date ticks like "3 Nov".
// - Bars draw in (recharts' own animation, off when motion is reduced).
// - Sparkline / MiniBar / Donut refuse data that cannot make a picture (fewer than 2 points, 1 slice) and
//   render a plain stat or nothing instead. For 2–5 parts of a whole prefer <StackedBar> to a ring.
import { useId, type ReactNode } from "react"
import { Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

import { Donut as RingChart, type DonutSlice } from "@/components/erp/viz"
import { ChartEmptyState } from "@/components/erp/charts"
import { cn } from "@/lib/utils"

import { dateShort, inrTick, inrWords, monthWords, num, numTick, pct, qty } from "./format"
import { useChartMotion } from "./motion"

// ── palette ─────────────────────────────────────────────────────────────────────────────────────

/** The house chart colours (theme tokens: dark mode follows). */
export const CHART = {
  c1: "hsl(var(--chart-1))", // brand teal: the main series (dispatched, packed, usable)
  c2: "hsl(var(--chart-2))", // blue: the second series (booked, received)
  c3: "hsl(var(--chart-3))", // violet
  c4: "hsl(var(--chart-4))", // orange
  c5: "hsl(var(--chart-5))", // rose: failed, late, over
  c6: "hsl(var(--chart-6))", // amber: waiting, watch
  c7: "hsl(var(--chart-7))", // green: passed, on time
  c8: "hsl(var(--chart-8))", // cyan
  good: "hsl(var(--chart-7))",
  bad: "hsl(var(--chart-5))",
  warn: "hsl(var(--chart-6))",
  neutral: "hsl(var(--muted-foreground) / 0.45)",
  plan: "hsl(var(--foreground) / 0.7)",
  grid: "hsl(var(--chart-grid))",
  axis: "hsl(var(--chart-axis))",
} as const

/** Series colours in order. */
export const SERIES = [CHART.c1, CHART.c2, CHART.c3, CHART.c4, CHART.c8, CHART.c6, CHART.c5, CHART.c7]

/** Stage colours, the same on every page. */
export const STAGE_COLORS: Record<string, string> = {
  SLITTING: CHART.c8, WINDER: CHART.c2, OVEN: CHART.c4, PROCESS: CHART.c3, PACKING: CHART.c1, DISPATCH: CHART.c7,
}

// ── units and ticks ─────────────────────────────────────────────────────────────────────────────

/** "₹" for money, "%" for percentages, else a unit word ("pcs", "kg", "bamboos", "orders", "h"). */
export type ChartUnit = "₹" | "%" | string

/** Axis tick words for a unit: ₹ in L / Cr, % with the sign, others en-IN compact. */
export function tickFor(unit: ChartUnit): (value: number) => string {
  if (unit === "₹") return (value) => inrTick(value)
  if (unit === "%") return (value) => `${num(value)}%`
  return (value) => numTick(value)
}

/** Tooltip / label words for a unit: "₹38.6 lakh", "86%", "1,34,400 pcs". */
export function valueFor(unit: ChartUnit): (value: number) => string {
  if (unit === "₹") return (value) => inrWords(value)
  if (unit === "%") return (value) => pct(value)
  return (value) => qty(value, unit)
}

/** X tick words for a date bucket: "3 Nov" (day and week), "Nov" (month). */
export function dateTickFor(granularity: "day" | "week" | "month" = "day"): (value: string) => string {
  if (granularity === "month") return (value) => monthWords(String(value).slice(0, 7), false)
  return (value) => dateShort(String(value).slice(0, 10))
}

const axisTick = { fontSize: 11, fill: CHART.axis }

// ── tooltip ─────────────────────────────────────────────────────────────────────────────────────

/** A tooltip in the chart's unit. `labelFormat` turns the x value into words. */
export function ReportTooltip({ active, payload, label, unit, labelFormat }: { active?: boolean; payload?: any[]; label?: any; unit: ChartUnit; labelFormat?: (value: any) => string }) {
  if (!active || !payload?.length) return null
  const format = valueFor(unit)
  return (
    <div className="min-w-[150px] rounded-lg border border-border bg-popover px-3 py-2 text-popover-foreground shadow-[var(--shadow-pop)]">
      {label !== undefined && label !== null ? <p className="mb-1.5 border-b border-border pb-1.5 text-[11.5px] font-semibold">{labelFormat ? labelFormat(label) : String(label)}</p> : null}
      <div className="space-y-1">
        {payload.map((entry: any, index: number) => (
          <div key={`${entry.dataKey}-${index}`} className="flex items-center justify-between gap-3 text-[12px]">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-[3px]" style={{ background: entry.color || entry.fill || SERIES[index % SERIES.length] }} />
              <span className="text-muted-foreground">{entry.name}</span>
            </span>
            <span className="font-semibold tabular-nums">{entry.value === null || entry.value === undefined ? "—" : format(Number(entry.value))}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ── legend ──────────────────────────────────────────────────────────────────────────────────────

export type LegendItem = { label: string; color: string; line?: boolean; dashed?: boolean }

export function ChartLegend({ items, className }: { items: LegendItem[]; className?: string }) {
  return (
    <div className={cn("flex flex-wrap gap-x-3 gap-y-1 text-[12px] text-muted-foreground", className)}>
      {items.map((item) => (
        <span key={item.label} className="inline-flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className={cn("inline-block", item.line ? "h-0.5 w-3.5" : "h-2.5 w-2.5 rounded-[3px]")}
            style={item.line && item.dashed ? { backgroundImage: `linear-gradient(90deg, ${item.color} 60%, transparent 0)`, backgroundSize: "5px 2px" } : { background: item.color }}
          />
          {item.label}
        </span>
      ))}
    </div>
  )
}

// ── bar chart (one unit) ────────────────────────────────────────────────────────────────────────

export type BarSeries = { key: string; label: string; color?: string; stack?: string }

/**
 * Bars over time (or over names) in ONE unit, with an optional target line and an optional line series in
 * the same unit (e.g. the plan). The words for every tick and tooltip come from `unit`.
 */
export function ReportBarChart({
  data,
  x,
  series,
  unit,
  height = 240,
  granularity,
  xFormat,
  target,
  line,
  emptyText = "Nothing in this period.",
  ariaLabel,
  className,
}: {
  data: Array<Record<string, any>>
  /** The x key ("date", "label"). Dates are formatted with `granularity` unless `xFormat` is given. */
  x: string
  series: BarSeries[]
  unit: ChartUnit
  height?: number
  granularity?: "day" | "week" | "month"
  xFormat?: (value: any) => string
  target?: { value: number; label: string }
  line?: { key: string; label: string; color?: string; dashed?: boolean }
  emptyText?: string
  /** What the chart shows, for screen readers ("Dispatched ₹ per week, 1–30 Nov 2026"). */
  ariaLabel: string
  className?: string
}) {
  const motion = useChartMotion()
  const tick = tickFor(unit)
  const xWords = xFormat || (granularity ? dateTickFor(granularity) : (value: any) => String(value))
  const empty = !data.length || data.every((row) => series.every((s) => !Number(row[s.key])) && (!line || !Number(row[line.key])))
  const legend: LegendItem[] = [
    ...series.map((s, index) => ({ label: s.label, color: s.color || SERIES[index % SERIES.length] })),
    ...(line ? [{ label: line.label, color: line.color || CHART.plan, line: true, dashed: line.dashed }] : []),
    ...(target ? [{ label: target.label, color: CHART.plan, line: true, dashed: true }] : []),
  ]
  return (
    <div className={cn("min-w-0", className)}>
      {legend.length > 1 || target ? <ChartLegend items={legend} className="mb-2" /> : null}
      <div style={{ height }} role="img" aria-label={ariaLabel}>
        {empty ? (
          <ChartEmptyState label={emptyText} />
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 8, right: 6, left: 0, bottom: 0 }} barGap={2} barCategoryGap="22%">
              <CartesianGrid vertical={false} strokeDasharray="3 3" stroke={CHART.grid} />
              <XAxis dataKey={x} tick={axisTick} tickLine={false} axisLine={false} tickFormatter={xWords} minTickGap={8} interval="preserveStartEnd" />
              <YAxis tick={axisTick} tickLine={false} axisLine={false} width={unit === "₹" ? 58 : 46} tickFormatter={(value) => tick(Number(value))} allowDecimals={unit === "%"} />
              <Tooltip cursor={{ fill: "hsl(var(--foreground) / .04)" }} content={<ReportTooltip unit={unit} labelFormat={xFormat || (granularity ? (value) => (granularity === "week" ? `Week of ${dateShort(value)}` : xWords(value)) : undefined)} />} />
              {series.map((s, index) => (
                <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color || SERIES[index % SERIES.length]} stackId={s.stack} radius={s.stack ? undefined : [3, 3, 0, 0]} maxBarSize={28} {...motion} />
              ))}
              {line ? <Line type="monotone" dataKey={line.key} name={line.label} stroke={line.color || CHART.plan} strokeWidth={2} strokeDasharray={line.dashed ? "5 4" : undefined} dot={false} {...motion} /> : null}
              {target ? <ReferenceLine y={target.value} stroke={CHART.plan} strokeDasharray="4 4" ifOverflow="extendDomain" label={{ value: target.label, position: "insideTopRight", fill: CHART.axis, fontSize: 11 }} /> : null}
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  )
}

// ── sparkline ───────────────────────────────────────────────────────────────────────────────────

/** A thin trend line for a tile. Fewer than 2 numbers → nothing (a dot is not a trend). */
export function Sparkline({ values, color = CHART.c1, height = 22, area = true, label, className }: { values: Array<number | null | undefined>; color?: string; height?: number; area?: boolean; label: string; className?: string }) {
  const id = useId().replace(/:/g, "")
  const points = values.map((value) => (value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Number(value)))
  const known = points.filter((value): value is number => value !== null)
  if (known.length < 2) return null
  const min = Math.min(...known)
  const max = Math.max(...known)
  const span = max - min || 1
  const width = 120
  const step = points.length > 1 ? width / (points.length - 1) : width
  const xy = points.map((value, index) => (value === null ? null : [index * step, height - 2 - ((value - min) / span) * (height - 4)] as const))
  const path = xy.reduce((acc, point, index) => (point ? `${acc}${acc && xy[index - 1] ? " L" : " M"}${point[0].toFixed(1)} ${point[1].toFixed(1)}` : acc), "").trim()
  const firstX = xy.find(Boolean)?.[0] ?? 0
  const lastX = [...xy].reverse().find(Boolean)?.[0] ?? width
  return (
    <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" className={cn("block w-full overflow-visible", className)} style={{ height }} role="img" aria-label={label}>
      {area ? (
        <>
          <defs>
            <linearGradient id={`spark-${id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.22} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <path className="rf-spark-area" d={`${path} L${lastX.toFixed(1)} ${height} L${firstX.toFixed(1)} ${height} Z`} fill={`url(#spark-${id})`} stroke="none" />
        </>
      ) : null}
      <path className="rf-spark-line rf-draw" d={path} pathLength={1} fill="none" stroke={color} strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  )
}

// ── mini bar / stacked bar ──────────────────────────────────────────────────────────────────────

export type BarPart = { label: string; value: number | null | undefined; color: string }

/** A thin bar of parts for a tile (aria words list every part). Nothing to show → nothing. */
export function MiniBar({ parts, total, height = 5, format = (value: number) => num(value), className }: { parts: BarPart[]; total?: number; height?: number; format?: (value: number) => string; className?: string }) {
  const clean = parts.map((part) => ({ ...part, value: Math.max(0, Number(part.value) || 0) }))
  const sum = total ?? clean.reduce((acc, part) => acc + part.value, 0)
  if (!(sum > 0) || !clean.some((part) => part.value > 0)) return null
  const words = clean.map((part) => `${part.label} ${format(part.value)}`).join(", ")
  return (
    <div className={cn("flex overflow-hidden rounded-full bg-muted", className)} style={{ height }} role="img" aria-label={words} title={words}>
      {clean.map((part, index) => (
        <i key={part.label} className="rf-bar-x block h-full" style={{ width: `${Math.min(100, (part.value / sum) * 100)}%`, background: part.color, ["--rf-delay" as string]: `${index * 80}ms` }} />
      ))}
    </div>
  )
}

/** One 100% bar for 2–5 parts of a whole, with the parts named under it (instead of a ring). */
export function StackedBar({ parts, format = (value: number) => num(value), height = 12, className, legend = true }: { parts: BarPart[]; format?: (value: number) => string; height?: number; className?: string; legend?: boolean }) {
  const clean = parts.map((part) => ({ ...part, value: Math.max(0, Number(part.value) || 0) }))
  const sum = clean.reduce((acc, part) => acc + part.value, 0)
  if (!(sum > 0)) return <p className="text-[12.5px] text-muted-foreground">Nothing to show.</p>
  return (
    <div className={className}>
      <MiniBar parts={clean} total={sum} height={height} format={format} />
      {legend ? (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
          {clean.map((part) => (
            <span key={part.label} className="inline-flex items-center gap-1.5 text-[12px] text-muted-foreground">
              <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: part.color }} />
              {part.label} <b className="font-semibold tabular-nums text-foreground">{format(part.value)}</b>
              <span className="tabular-nums">· {num((part.value / sum) * 100)}%</span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  )
}

/** Ranked horizontal bars (top customers, fail reasons), one unit. Rows can open something. */
export function BarList({ rows, unit, max, onRowClick, className, emptyText = "Nothing in this period." }: {
  rows: Array<{ key: string; label: ReactNode; value: number | null | undefined; detail?: ReactNode; color?: string }>
  unit: ChartUnit
  max?: number
  onRowClick?: (key: string) => void
  className?: string
  emptyText?: string
}) {
  const format = valueFor(unit)
  const top = max ?? Math.max(0, ...rows.map((row) => Number(row.value) || 0))
  if (!rows.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">{emptyText}</p>
  return (
    <ul className={cn("space-y-2", className)}>
      {rows.map((row, index) => {
        const value = Number(row.value) || 0
        const body = (
          <>
            <span className="flex items-baseline justify-between gap-2 text-[13px]">
              <span className="min-w-0 truncate font-semibold">{row.label}</span>
              <span className="shrink-0 font-semibold tabular-nums">{row.value === null || row.value === undefined ? "—" : format(value)}</span>
            </span>
            <span className="mt-1 block h-2 overflow-hidden rounded-full bg-muted">
              <span className="rf-bar-x block h-full rounded-full" style={{ width: `${top > 0 ? Math.max(value > 0 ? 1.5 : 0, (value / top) * 100) : 0}%`, background: row.color || CHART.c1, ["--rf-delay" as string]: `${Math.min(index, 10) * 40}ms` }} />
            </span>
            {row.detail ? <span className="mt-0.5 block text-[11.5px] text-muted-foreground">{row.detail}</span> : null}
          </>
        )
        return (
          <li key={row.key}>
            {onRowClick ? (
              <button type="button" onClick={() => onRowClick(row.key)} className="rf-row rf-focus block w-full rounded-md px-1.5 py-1 text-left max-sm:min-h-11">{body}</button>
            ) : (
              <div className="px-1.5 py-1">{body}</div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

// ── donut that refuses one slice ────────────────────────────────────────────────────────────────

/** A big number with its words: what a chart renders when the data cannot make a picture. */
export function StatBlock({ value, label, detail, className }: { value: ReactNode; label: ReactNode; detail?: ReactNode; className?: string }) {
  return (
    <div className={cn("py-3", className)}>
      <p className="text-[26px] font-bold tabular-nums tracking-tight">{value}</p>
      <p className="text-[12.5px] font-semibold text-foreground/85">{label}</p>
      {detail ? <p className="mt-0.5 text-[12px] text-muted-foreground">{detail}</p> : null}
    </div>
  )
}

/**
 * A ring for parts of a whole. With fewer than 2 slices that are not 0 it renders a stat instead (a one-slice
 * ring says nothing). The plan prefers <StackedBar> for 2–5 parts; keep the ring for a "share of one thing".
 */
export function Donut({ slices, centerLabel, centerValue, format = (value: number) => num(value), size, stacked }: { slices: DonutSlice[]; centerLabel: string; centerValue?: string; format?: (value: number) => string; size?: number; stacked?: boolean }) {
  const live = slices.filter((slice) => Number(slice.value) > 0)
  if (live.length < 2) {
    const only = live[0]
    return only ? <StatBlock value={format(only.value)} label={only.label} detail={`All of ${centerLabel.toLowerCase()}`} /> : <p className="py-6 text-center text-[13px] text-muted-foreground">Nothing to show for this period.</p>
  }
  return <RingChart slices={live} centerLabel={centerLabel} centerValue={centerValue} format={format} size={size} stacked={stacked} />
}

export type { DonutSlice }
