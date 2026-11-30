"use client"

// 30 Nov Stream E: the panels of the Stock overview (layout of the 29 Nov sample, theme tokens only).
import type { ReactNode } from "react"
import Link from "next/link"
import { AlertTriangle, ChevronRight, Clock3, Hourglass, IndianRupee, LayoutGrid, Scale } from "lucide-react"
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"

import { ChartTooltip } from "@/components/erp/charts"
import { Donut } from "@/components/erp/viz"
import { PartError, PartLoading } from "@/components/reports/kpi-info"
import type { StockAttention, StockGrade, StockMovement, StockOtherMaterial, StockRack, StockSummary, StockTiles } from "@/hooks/use-stock-summary"
import { cn } from "@/lib/utils"

import { STOCK_COLORS, inrExact, inrWords, kg, num, qty, whenIst } from "./format"

export type PartState = { loading: boolean; error: string | null; retry: () => void }

export function StockPanel({ title, sub, more, id, state, children, className }: {
  title: string
  sub?: string
  more?: { href: string; label: string }
  id?: string
  state: PartState
  children: ReactNode
  className?: string
}) {
  return (
    <section id={id} aria-label={title} className={cn("erp-panel min-w-0 scroll-mt-20 rounded-xl border border-border bg-card p-4 sm:p-5", className)}>
      <div className="mb-3 flex items-start gap-3">
        <div className="min-w-0">
          <h2 className="text-[15px] font-semibold tracking-tight text-foreground">{title}</h2>
          {sub ? <p className="mt-0.5 text-[12.5px] leading-5 text-muted-foreground">{sub}</p> : null}
        </div>
        {more ? (
          <Link href={more.href} className="ml-auto inline-flex min-h-8 shrink-0 items-center gap-0.5 whitespace-nowrap text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
            {more.label} <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        ) : null}
      </div>
      {state.loading ? <PartLoading /> : state.error ? <PartError reason={state.error} onRetry={state.retry} /> : children}
    </section>
  )
}

function Legend({ items }: { items: Array<{ label: string; color: string; line?: boolean }> }) {
  return (
    <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
      {items.map((item) => (
        <span key={item.label} className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className={cn("inline-block rounded-[3px]", item.line ? "h-3 w-0.5" : "h-2.5 w-2.5")} style={{ background: item.color }} />
          {item.label}
        </span>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- Paper by grade

export function CoverPill({ days }: { days: number | null }) {
  if (days === null || days === undefined) return <span className="inline-flex whitespace-nowrap rounded-full border border-border bg-muted px-2 py-0.5 text-[11.5px] font-semibold text-muted-foreground">No use</span>
  const rounded = Math.round(days)
  if (days < 10) return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-rose-ink">{num(rounded)} d · low</span>
  if (days < 15) return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-amber-ink">{num(rounded)} d · watch</span>
  return <span className="inline-flex whitespace-nowrap rounded-full border border-signal-emerald-line bg-signal-emerald-soft px-2 py-0.5 text-[11.5px] font-semibold text-signal-emerald-ink">{num(rounded)} d</span>
}

function gradeTitle(grade: StockGrade) {
  const bits = [grade.gsm && !grade.grade.includes(String(grade.gsm)) ? `${num(grade.gsm)} GSM` : null, grade.bf ? `${num(grade.bf)} BF` : null].filter(Boolean)
  return bits.length ? `${grade.grade} · ${bits.join(" · ")}` : grade.grade
}

function GradeBar({ grade, scale }: { grade: StockGrade; scale: number }) {
  const width = (value: number) => `${scale > 0 ? Math.max(0, (value / scale) * 100) : 0}%`
  const parts = [
    { label: "Usable", value: grade.usable_kg, color: STOCK_COLORS.usable },
    { label: "Reserved", value: grade.reserved_kg, color: STOCK_COLORS.reserved },
    { label: "QC pending", value: grade.qc_pending_kg, color: STOCK_COLORS.qc },
    { label: "On hold", value: grade.hold_kg, color: STOCK_COLORS.hold },
  ]
  const words = `${parts.map((part) => `${part.label} ${kg(part.value)}`).join(", ")}. Reorder level ${grade.reorder_level_kg ? kg(grade.reorder_level_kg) : "not set"}.`
  return (
    <div className="relative flex h-4 min-w-[140px] rounded-[5px] bg-muted" role="img" aria-label={words} title={words}>
      {parts.map((part, index) => (
        <span key={part.label} className={cn("block h-full", index === 0 && "rounded-l-[5px]")} style={{ width: width(part.value), background: part.color }} />
      ))}
      {grade.reorder_level_kg ? <span aria-hidden="true" className="absolute -bottom-[3px] -top-[3px] w-0.5 bg-foreground" style={{ left: width(grade.reorder_level_kg) }} /> : null}
    </div>
  )
}

export function GradeTable({ grades }: { grades: StockGrade[] }) {
  if (!grades.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">No paper in stock.</p>
  const scale = Math.max(...grades.map((g) => Math.max(g.on_hand_kg, g.reorder_level_kg || 0)), 1)
  return (
    <>
      <Legend items={[
        { label: "Usable", color: STOCK_COLORS.usable },
        { label: "Reserved", color: STOCK_COLORS.reserved },
        { label: "QC pending", color: STOCK_COLORS.qc },
        { label: "On hold", color: STOCK_COLORS.hold },
        { label: "Reorder level", color: "hsl(var(--foreground))", line: true },
      ]} />
      <ul className="space-y-2 sm:hidden">
        {grades.map((grade) => (
          <li key={grade.grade} className="rounded-xl border border-border p-3">
            <div className="flex items-start justify-between gap-2">
              <span className="text-[13px] font-semibold">{gradeTitle(grade)}</span>
              <CoverPill days={grade.cover_days} />
            </div>
            {grade.below_reorder ? <span className="mt-1 inline-flex rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11px] font-semibold text-signal-rose-ink">Below reorder</span> : null}
            <div className="mt-2"><GradeBar grade={grade} scale={scale} /></div>
            <p className="mt-2 text-[12px] text-muted-foreground">{kg(grade.on_hand_kg)} on hand · {num(grade.reels)} reels{grade.coils ? ` · ${num(grade.coils)} coils` : ""} · {kg(grade.use_per_day_kg)} a day</p>
          </li>
        ))}
      </ul>
      <div className="hidden overflow-x-auto sm:block">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="border-b border-border bg-[hsl(var(--surface-2))] text-left text-[11.5px] font-semibold text-muted-foreground">
              <th className="px-2 py-2">Grade</th>
              <th className="px-2 py-2 text-right">On hand</th>
              <th className="w-[40%] px-2 py-2">Split</th>
              <th className="px-2 py-2 text-right">Reels</th>
              <th className="px-2 py-2 text-right">Use / day</th>
              <th className="px-2 py-2 text-right">Cover</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {grades.map((grade) => (
              <tr key={grade.grade}>
                <td className="px-2 py-2 align-middle">
                  <span className="font-semibold">{gradeTitle(grade)}</span>
                  {grade.below_reorder ? <span className="ml-1.5 inline-flex rounded-full border border-signal-rose-line bg-signal-rose-soft px-2 py-0.5 text-[11px] font-semibold text-signal-rose-ink">Below reorder</span> : null}
                </td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{num(grade.on_hand_kg)}</td>
                <td className="px-2 py-2"><GradeBar grade={grade} scale={scale} /></td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{num(grade.reels)}{grade.coils ? <span className="block text-[11px] text-muted-foreground">+{num(grade.coils)} coils</span> : null}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{num(grade.use_per_day_kg)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right"><CoverPill days={grade.cover_days} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

// ---------------------------------------------------------------- Needs attention

const ATTENTION_ICON: Record<string, typeof AlertTriangle> = {
  below_reorder: AlertTriangle, low_cover: AlertTriangle, qc_waiting: Clock3, not_moved_90: Hourglass,
  no_rack: LayoutGrid, no_cost: IndianRupee, lighter_than_bill: Scale,
}
const SEVERITY = {
  critical: { word: "Urgent", tone: "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" },
  warning: { word: "Check", tone: "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink" },
  info: { word: "Tidy up", tone: "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink" },
} as const

export function AttentionList({ items }: { items: Array<StockAttention & { type?: string | null }> }) {
  if (!items.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">Nothing needs attention right now.</p>
  return (
    <ul className="divide-y divide-border">
      {items.map((item) => {
        const Icon = ATTENTION_ICON[item.key.split(":")[0]] || AlertTriangle
        const severity = SEVERITY[item.severity] || SEVERITY.info
        return (
          <li key={item.key}>
            <Link href={item.href} className="group flex min-h-11 items-start gap-3 py-2.5">
              <span className={cn("grid h-7 w-7 shrink-0 place-items-center rounded-lg border", severity.tone)} aria-hidden="true"><Icon className="h-3.5 w-3.5" /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-[13.5px] font-semibold text-foreground">
                  <span className="sr-only">{severity.word}: </span>{item.title}
                </span>
                <span className="block text-[12.5px] text-muted-foreground">{item.detail}</span>
              </span>
              <span className="hidden shrink-0 items-center self-center whitespace-nowrap text-[12.5px] font-semibold text-primary group-hover:underline sm:inline-flex">
                {item.action || "Open"} <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </Link>
          </li>
        )
      })}
    </ul>
  )
}

// ---------------------------------------------------------------- In and out

export function FlowChart({ weeks, expected }: { weeks: StockSummary["flow_weeks"]; expected: StockSummary["expected"] }) {
  const data = [
    ...weeks.map((week) => ({ label: week.label, Received: week.received_kg, "Issued to floor": week.issued_kg, "Due on POs": 0, Overdue: 0 })),
    ...expected.map((row) => ({ label: `${row.label} (due)`, Received: 0, "Issued to floor": 0, "Due on POs": Math.max(0, row.kg - row.overdue_kg), Overdue: row.overdue_kg })),
  ]
  const nothing = data.every((row) => !row.Received && !row["Issued to floor"] && !row["Due on POs"] && !row.Overdue)
  const expectedWords = expected.map((row) => `${row.label}: ${kg(row.kg)} due${row.overdue_kg ? ` (${kg(row.overdue_kg)} overdue)` : ""}`).join(" · ")
  return (
    <>
      <div className="h-[270px]" role="img" aria-label={`Paper received and issued per week, in kg. ${expectedWords}`}>
        {nothing ? (
          <p className="grid h-full place-items-center text-[13px] text-muted-foreground">No paper received or issued in the last 5 weeks.</p>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 6, right: 4, left: 0, bottom: 0 }} barGap={2}>
              <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="hsl(var(--chart-grid))" />
              <XAxis dataKey="label" tick={{ fontSize: 10.5, fill: "hsl(var(--muted-foreground))" }} tickLine={false} axisLine={false} interval={0} angle={-35} textAnchor="end" height={84} />
              <YAxis tick={{ fontSize: 10.5, fill: "hsl(var(--muted-foreground))" }} tickLine={false} axisLine={false} width={44} tickFormatter={(value) => (Number(value) >= 1000 ? `${num(Number(value) / 1000)}t` : num(value))} />
              <Tooltip cursor={{ fill: "hsl(var(--muted) / .6)" }} content={<ChartTooltip />} />
              <Bar dataKey="Received" fill={STOCK_COLORS.received} radius={[3, 3, 0, 0]} maxBarSize={22} />
              <Bar dataKey="Issued to floor" fill={STOCK_COLORS.issued} radius={[3, 3, 0, 0]} maxBarSize={22} />
              <Bar dataKey="Due on POs" stackId="due" fill={STOCK_COLORS.expected} maxBarSize={22} />
              <Bar dataKey="Overdue" stackId="due" fill={STOCK_COLORS.overdue} radius={[3, 3, 0, 0]} maxBarSize={22} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>
      <Legend items={[
        { label: "Received", color: STOCK_COLORS.received },
        { label: "Issued to floor", color: STOCK_COLORS.issued },
        { label: "Due on POs", color: STOCK_COLORS.expected },
        { label: "Overdue", color: STOCK_COLORS.overdue },
      ]} />
      <p className="text-[12px] text-muted-foreground">{expectedWords}</p>
    </>
  )
}

// ---------------------------------------------------------------- Stock health and age

export function HealthDonut({ health }: { health: StockSummary["health"] }) {
  const total = health.usable_kg + health.reserved_kg + health.qc_pending_kg + health.hold_kg
  return (
    <Donut
      size={150}
      stacked
      centerLabel="usable"
      centerValue={total > 0 ? `${num((health.usable_kg / total) * 100)}%` : "—"}
      format={(value) => kg(value)}
      slices={[
        { label: "Usable", value: health.usable_kg, color: STOCK_COLORS.usable, href: "/inventory/balances" },
        { label: "Reserved", value: health.reserved_kg, color: STOCK_COLORS.reserved },
        { label: "QC pending", value: health.qc_pending_kg, color: STOCK_COLORS.qc, href: "/quality/incoming" },
        { label: "On hold", value: health.hold_kg, color: STOCK_COLORS.hold, href: "/quality/incoming" },
      ]}
    />
  )
}

const AGE_COLORS = [STOCK_COLORS.usable, "hsl(var(--chart-1) / 0.5)", STOCK_COLORS.qc, STOCK_COLORS.hold]

export function AgeBars({ age, noCostNote }: { age: StockSummary["age"]; noCostNote?: string | null }) {
  const max = Math.max(...age.map((row) => row.kg), 1)
  if (!age.some((row) => row.kg > 0)) return <p className="py-6 text-center text-[13px] text-muted-foreground">No paper in stock.</p>
  return (
    <>
      <ul className="space-y-3">
        {age.map((row, index) => (
          <li key={row.bucket} className="grid grid-cols-[72px_minmax(0,1fr)] items-center gap-2">
            <span className="text-[12.5px] font-semibold">{row.bucket}</span>
            <span className="min-w-0">
              <span className="flex items-center gap-2">
                <span className="block h-[18px] rounded-[4px]" style={{ width: `${Math.max(row.kg > 0 ? 2 : 0, (row.kg / max) * 70)}%`, background: AGE_COLORS[index] }} aria-hidden="true" />
                <span className="whitespace-nowrap text-[12px] font-semibold tabular-nums">{kg(row.kg)}</span>
              </span>
              <span className="block text-[11.5px] text-muted-foreground" title={inrExact(row.value_inr)}>{inrWords(row.value_inr)}</span>
            </span>
          </li>
        ))}
      </ul>
      {noCostNote ? <p className="mt-2 text-[11.5px] text-muted-foreground">{noCostNote}</p> : null}
    </>
  )
}

// ---------------------------------------------------------------- Other materials

export function OtherMaterials({ cards, expanded = false }: { cards: StockOtherMaterial[]; expanded?: boolean }) {
  if (!cards.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">No other materials in stock.</p>
  return (
    <div className={cn("grid gap-3", expanded ? "grid-cols-1" : "sm:grid-cols-2 xl:grid-cols-4")}>
      {cards.map((card) => (
        <div key={card.type} className={cn("rounded-xl border p-3", card.low_count ? "border-signal-amber-line" : "border-border")}>
          <div className="flex items-baseline justify-between gap-2">
            <b className="text-[14px]">{card.label}</b>
            {card.low_count ? <span className="rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[11px] font-semibold text-signal-amber-ink">{num(card.low_count)} low</span> : null}
          </div>
          <p className="mb-1.5 mt-0.5 text-[19px] font-bold tabular-nums">
            {card.totals_by_unit.map((total) => qty(total.qty, total.unit)).join(" · ")}
          </p>
          {card.notes.map((note) => (
            <div key={`${note.label}-${note.unit}`} className="flex justify-between gap-2 border-t border-dashed border-border py-1 text-[12.5px]">
              <span className="text-muted-foreground">{note.label}</span>
              <span className="font-semibold tabular-nums">{qty(note.value, note.unit)}</span>
            </div>
          ))}
          {(expanded ? card.lines : card.lines.slice(0, 3)).map((line) => (
            <div key={line.item_id} className="flex justify-between gap-2 border-t border-dashed border-border py-1 text-[12.5px]">
              <span className="min-w-0 truncate" title={line.name}>{line.name}</span>
              <span className={cn("shrink-0 font-semibold tabular-nums", line.low && "text-signal-amber-ink")}>
                {qty(line.qty, line.unit)}
                {line.cover_days !== null ? ` · ${num(line.cover_days)} d` : ""}
                {line.low ? " · low" : ""}
              </span>
            </div>
          ))}
          {card.line_count > (expanded ? card.lines.length : 3) ? <p className="pt-1 text-[11.5px] text-muted-foreground">and {num(card.line_count - (expanded ? card.lines.length : 3))} more</p> : null}
        </div>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- Racks

export function RackMap({ racks, plantName }: { racks: StockRack[]; plantName?: (id: string) => string }) {
  if (!racks.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">No racks yet. Add them in Locations.</p>
  const multiPlant = new Set(racks.map((rack) => rack.plant_id)).size > 1
  return (
    <>
      <ul className="grid grid-cols-3 gap-1.5 sm:grid-cols-4 lg:grid-cols-6 2xl:grid-cols-8">
        {racks.map((rack) => {
          const share = rack.fill_percent ?? rack.share_of_fullest_percent
          const empty = rack.kg <= 0 && rack.pcs <= 0 && rack.reels <= 0 && rack.lots <= 0
          const words = empty ? "empty" : [rack.kg > 0 ? kg(rack.kg) : null, rack.pcs > 0 ? `${num(rack.pcs)} pcs` : null].filter(Boolean).join(" · ")
          return (
            <li key={rack.location_id}>
              <Link
                href={`/inventory/locations/${rack.location_id}`}
                className="block min-h-11 rounded-lg border border-border px-1.5 py-1.5 text-center text-[11px] font-bold hover:border-primary/40"
                style={{ background: empty ? "hsl(var(--muted))" : `hsl(var(--chart-1) / ${(0.1 + (Math.min(100, share) / 100) * 0.45).toFixed(2)})` }}
                title={`${rack.code}${rack.name ? ` · ${rack.name}` : ""}: ${words}${rack.reels ? ` · ${num(rack.reels)} reels` : ""}${rack.lots ? ` · ${num(rack.lots)} lots` : ""}`}
              >
                <span className="block truncate">{rack.code}</span>
                <small className="block truncate text-[10px] font-semibold opacity-80">{words}</small>
                {multiPlant && plantName ? <small className="block truncate text-[10px] font-normal opacity-70">{plantName(rack.plant_id)}</small> : null}
              </Link>
            </li>
          )
        })}
      </ul>
      <p className="mt-2 text-[11.5px] text-muted-foreground">No rack has a usual load set yet, so the shading compares each rack with the fullest one. Tap a rack to see what is on it.</p>
    </>
  )
}

// ---------------------------------------------------------------- Latest movements

function signedQty(row: StockMovement) {
  const sign = row.qty > 0 ? "+" : row.qty < 0 ? "−" : ""
  return `${sign}${qty(Math.abs(row.qty), row.unit)}`
}

export function MovementsTable({ rows, today }: { rows: StockMovement[]; today?: string }) {
  if (!rows.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">No stock movements yet.</p>
  const tone = (row: StockMovement) => (row.qty > 0 ? "text-signal-emerald-ink" : row.qty < 0 ? "text-signal-rose-ink" : "")
  return (
    <>
      <ul className="divide-y divide-border sm:hidden">
        {rows.map((row, index) => (
          <li key={`${row.kind}-${row.at}-${index}`}>
            <Link href={row.href} className="flex min-h-11 items-start justify-between gap-3 py-2">
              <span className="min-w-0">
                <span className="block text-[13px] font-semibold">{row.what}</span>
                <span className="block text-[12px] text-muted-foreground">{whenIst(row.at, today)}{row.document ? ` · ${row.document}` : ""}</span>
              </span>
              <span className={cn("shrink-0 text-[13px] font-semibold tabular-nums", tone(row))}>{signedQty(row)}</span>
            </Link>
          </li>
        ))}
      </ul>
      <div className="hidden overflow-x-auto sm:block">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="border-b border-border bg-[hsl(var(--surface-2))] text-left text-[11.5px] font-semibold text-muted-foreground">
              <th className="px-2 py-2">When</th>
              <th className="px-2 py-2">What</th>
              <th className="px-2 py-2 text-right">Qty</th>
              <th className="px-2 py-2">Document</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row, index) => (
              <tr key={`${row.kind}-${row.at}-${index}`}>
                <td className="whitespace-nowrap px-2 py-2 text-muted-foreground">{whenIst(row.at, today)}</td>
                <td className="min-w-[13rem] px-2 py-2">{row.what}</td>
                <td className={cn("whitespace-nowrap px-2 py-2 text-right font-semibold tabular-nums", tone(row))}>{signedQty(row)}</td>
                <td className="max-w-[150px] truncate px-2 py-2" title={row.document || undefined}>
                  <Link href={row.href} className="text-primary hover:underline">{row.document || "Stock book"}</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

// ---------------------------------------------------------------- All plants

export function PlantTable({ plants, plantName }: { plants: NonNullable<StockSummary["plants"]>; plantName: (id: string) => string }) {
  const rows = plants.map((row) => ({ id: row.plant_id, name: plantName(row.plant_id), tiles: row.tiles as StockTiles, low: row.low_stock_count }))
  const cover = (days: number | null) => (days === null ? "No use" : `${num(days)} d`)
  return (
    <>
      <ul className="space-y-2 sm:hidden">
        {rows.map((row) => (
          <li key={row.id} className="rounded-xl border border-border p-3 text-[12.5px]">
            <b className="text-[13.5px]">{row.name}</b>
            <p className="mt-1 text-muted-foreground">{inrWords(row.tiles.value.total_inr)} · {kg(row.tiles.paper_on_hand.kg)} paper · {kg(row.tiles.usable_now.kg)} usable</p>
            <p className="text-muted-foreground">{kg(row.tiles.qc_or_held.kg)} waiting or held · {kg(row.tiles.coming_in_7_days.kg)} coming in 7 days · cover {cover(row.tiles.paper_cover.days)} · {num(row.low)} low</p>
          </li>
        ))}
      </ul>
      <div className="hidden overflow-x-auto sm:block">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="border-b border-border bg-[hsl(var(--surface-2))] text-left text-[11.5px] font-semibold text-muted-foreground">
              <th className="px-2 py-2">Plant</th>
              <th className="px-2 py-2 text-right">Stock value</th>
              <th className="px-2 py-2 text-right">Paper on hand</th>
              <th className="px-2 py-2 text-right">Usable now</th>
              <th className="px-2 py-2 text-right">QC / held</th>
              <th className="px-2 py-2 text-right">Coming in · 7 days</th>
              <th className="px-2 py-2 text-right">Paper cover</th>
              <th className="px-2 py-2 text-right">Low stock</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => (
              <tr key={row.id}>
                <td className="px-2 py-2 font-semibold">{row.name}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums" title={inrExact(row.tiles.value.total_inr)}>{inrWords(row.tiles.value.total_inr)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{kg(row.tiles.paper_on_hand.kg)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{kg(row.tiles.usable_now.kg)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{kg(row.tiles.qc_or_held.kg)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{kg(row.tiles.coming_in_7_days.kg)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{cover(row.tiles.paper_cover.days)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{num(row.low)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
