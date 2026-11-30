"use client"

// 30 Nov: the Stock balances summary strip and register (one row per material, grouped by type or flat).
import { Fragment } from "react"
import { ArrowDown, ArrowUp, ChevronRight } from "lucide-react"

import { inrExact, inrWords, num } from "@/components/inventory/stock-overview/format"
import type { RegisterRow, RegisterTypeTotal } from "@/hooks/use-stock-register"
import type { StockTypeKey } from "@/hooks/use-stock-summary"
import { cn } from "@/lib/utils"

import { dayWords, daysAgo, totalsByUnit, type SortKey } from "./model"
import { CoverWords, LowBadge, QtyCell, SplitBar, TypeBadge, q } from "./parts"

// ---------------------------------------------------------------- summary strip

const SUMMARY_TYPES: StockTypeKey[] = ["PAPER", "PARCHMENT", "ADHESIVE", "PACKAGING", "FINISHED_GOODS", "OTHER"]

function piecesWords(t: RegisterTypeTotal) {
  const bits = [
    t.reels ? `${num(t.reels)} ${t.reels === 1 ? "reel" : "reels"}` : null,
    t.coils ? `${num(t.coils)} ${t.type === "PARCHMENT" ? (t.coils === 1 ? "roll" : "rolls") : t.coils === 1 ? "coil" : "coils"}` : null,
    t.lots ? `${num(t.lots)} ${t.type === "FINISHED_GOODS" ? (t.lots === 1 ? "box" : "boxes") : t.lots === 1 ? "lot" : "lots"}` : null,
  ].filter(Boolean)
  return bits.length ? bits.join(" · ") : null
}

export function SummaryStrip({ types, active, onPick, loading }: { types: RegisterTypeTotal[]; active: string; onPick: (type: StockTypeKey | "ALL") => void; loading: boolean }) {
  if (loading) {
    return (
      <section aria-label="Stock by type" className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {[0, 1, 2, 3, 4].map((n) => <div key={n} className="skeleton h-[148px] rounded-xl" />)}
      </section>
    )
  }
  const cards = SUMMARY_TYPES.map((key) => types.find((t) => t.type === key)).filter((t): t is RegisterTypeTotal => Boolean(t) && (t!.type !== "OTHER" || t!.items_in_stock > 0))
  return (
    <section aria-label="Stock by type" className={cn("-mx-1 flex snap-x snap-mandatory gap-2.5 overflow-x-auto px-1 pb-1 sm:mx-0 sm:grid sm:grid-cols-2 sm:overflow-visible sm:px-0 sm:pb-0 lg:grid-cols-3", cards.length >= 5 ? "xl:grid-cols-5" : cards.length === 4 ? "xl:grid-cols-4" : "")}>
      {cards.map((t) => {
        const selected = active === t.type
        const pieces = piecesWords(t)
        return (
          <button
            key={t.type}
            type="button"
            aria-pressed={selected}
            onClick={() => onPick(selected ? "ALL" : t.type)}
            className={cn(
              "group flex min-w-0 shrink-0 snap-start flex-col rounded-xl border bg-card max-sm:w-[80%] px-3.5 py-3 text-left transition-colors hover:border-primary/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
              selected ? "border-primary ring-1 ring-primary/40" : t.low_count ? "border-signal-amber-line" : "border-border",
            )}
          >
            <div className="flex items-center justify-between gap-2">
              <p className="text-[11.5px] font-semibold uppercase tracking-[.04em] text-muted-foreground">{t.label}</p>
              {t.low_count ? (
                <span className="rounded-full border border-signal-amber-line bg-signal-amber-soft px-2 py-0.5 text-[10.5px] font-semibold text-signal-amber-ink">{num(t.low_count)} low</span>
              ) : selected ? (
                <span className="text-[11px] font-semibold text-primary">Showing</span>
              ) : null}
            </div>
            {t.units.map((u) => (
              <div key={u.unit} className="mt-1">
                <p className="text-[21px] font-bold leading-7 tabular-nums tracking-tight">
                  {q(u.on_hand, u.unit)}
                  <small className="ml-1 text-[12.5px] font-semibold text-muted-foreground">{u.unit}</small>
                </p>
                <SplitBar row={{ ...u, unit: u.unit, reorder_level: null }} height="h-[6px]" className="mt-1" />
                <dl className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11.5px] xl:grid-cols-1">
                  <div className="flex justify-between gap-1"><dt className="text-muted-foreground">Usable</dt><dd className="font-semibold tabular-nums">{q(u.usable, u.unit)}</dd></div>
                  <div className="flex justify-between gap-1"><dt className="text-muted-foreground">Reserved</dt><dd className="font-semibold tabular-nums">{q(u.reserved, u.unit)}</dd></div>
                  <div className="flex justify-between gap-1"><dt className="text-muted-foreground">QC pending</dt><dd className={cn("font-semibold tabular-nums", u.qc_pending > 0 && "text-signal-amber-ink")}>{q(u.qc_pending, u.unit)}</dd></div>
                  <div className="flex justify-between gap-1"><dt className="text-muted-foreground">On hold</dt><dd className={cn("font-semibold tabular-nums", u.hold > 0 && "text-signal-rose-ink")}>{q(u.hold, u.unit)}</dd></div>
                </dl>
              </div>
            ))}
            <span aria-hidden="true" className="block h-2 shrink-0" />
            <p className="mt-auto flex flex-wrap items-center gap-x-1.5 border-t border-dashed border-border pt-1.5 text-[11.5px] text-muted-foreground">
              <span className="font-semibold text-foreground" title={inrExact(t.value_inr)}>{t.value_inr > 0 ? inrWords(t.value_inr) : "No value"}</span>
              {t.no_cost_items ? <span className="text-signal-amber-ink">· {num(t.no_cost_items)} without cost</span> : null}
              {pieces ? <span>· {pieces}</span> : null}
              <span>· {num(t.items_in_stock)} of {num(t.items)} in stock</span>
            </p>
          </button>
        )
      })}
    </section>
  )
}

// ---------------------------------------------------------------- the register

export type SortState = { key: SortKey; dir: "asc" | "desc" }

function piecesCell(row: RegisterRow) {
  const parts: string[] = []
  if (row.reels) parts.push(`${num(row.reels)} ${row.reels === 1 ? "reel" : "reels"}`)
  if (row.coils) parts.push(`${num(row.coils)} ${row.type === "PARCHMENT" ? (row.coils === 1 ? "roll" : "rolls") : row.coils === 1 ? "coil" : "coils"}`)
  if (row.lots) parts.push(`${num(row.lots)} ${row.type === "FINISHED_GOODS" ? (row.lots === 1 ? "box" : "boxes") : row.lots === 1 ? "lot" : "lots"}`)
  return parts.length ? parts.join(" · ") : "—"
}

function subtitle(row: RegisterRow) {
  const bits = [
    row.grade && row.grade !== row.name ? row.grade : null,
    row.gsm && !String(row.name).includes(String(row.gsm)) ? `${num(row.gsm)} GSM` : null,
    row.bf ? `${num(row.bf)} BF` : null,
  ].filter(Boolean)
  return bits.join(" · ")
}

function SortHeader({ label, sortKey, sort, onSort, align = "right", className }: { label: string; sortKey?: SortKey; sort: SortState; onSort: (key: SortKey) => void; align?: "left" | "right"; className?: string }) {
  const active = sortKey && sort.key === sortKey
  return (
    <th scope="col" aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : undefined} className={cn("px-2.5 py-2 align-middle font-semibold", align === "right" ? "text-right" : "text-left", className)}>
      {sortKey ? (
        <button type="button" onClick={() => onSort(sortKey)} className={cn("inline-flex items-center gap-0.5 rounded leading-4 hover:text-foreground", active && "text-foreground", align === "right" && "flex-row-reverse")}>
          {label}
          {active ? (sort.dir === "asc" ? <ArrowUp className="h-3 w-3" aria-hidden="true" /> : <ArrowDown className="h-3 w-3" aria-hidden="true" />) : <span className="inline-block w-3" aria-hidden="true" />}
        </button>
      ) : <span className="inline-flex items-center leading-4">{label}</span>}
    </th>
  )
}

function UnitTotalsWords({ rows }: { rows: RegisterRow[] }) {
  const totals = totalsByUnit(rows)
  return (
    <>
      {totals.map((t) => (
        <span key={t.unit} className="sm:whitespace-nowrap">
          <b className="font-semibold text-foreground tabular-nums">{q(t.on_hand, t.unit)} {t.unit}</b> on hand · {q(t.usable, t.unit)} {t.unit} available
          {t.qc_pending + t.hold > 0 ? ` · ${q(t.qc_pending + t.hold, t.unit)} ${t.unit} QC / hold` : ""}
        </span>
      ))}
    </>
  )
}

export function RegisterTable({ rows, grouped, sort, onSort, onOpen, selectedId, showPlant, plantName, today }: {
  rows: RegisterRow[]
  grouped: boolean
  sort: SortState
  onSort: (key: SortKey) => void
  onOpen: (row: RegisterRow) => void
  selectedId?: string
  showPlant: boolean
  plantName: (id: string) => string
  today: string
}) {
  const groups: Array<{ key: string; label: string; type: StockTypeKey | null; rows: RegisterRow[] }> = []
  if (grouped) {
    for (const row of rows) {
      let group = groups.find((g) => g.key === row.type)
      if (!group) {
        group = { key: row.type, label: row.type_label, type: row.type, rows: [] }
        groups.push(group)
      }
      group.rows.push(row)
    }
    const order: StockTypeKey[] = ["PAPER", "PARCHMENT", "ADHESIVE", "PACKAGING", "FINISHED_GOODS", "OTHER"]
    groups.sort((a, b) => order.indexOf(a.type as StockTypeKey) - order.indexOf(b.type as StockTypeKey))
  } else {
    groups.push({ key: "all", label: "All", type: null, rows })
  }
  const showType = !grouped
  const colCount = 10 + (showType ? 1 : 0)

  const lastMove = (row: RegisterRow) => {
    const ago = daysAgo(row.last_movement_at, today)
    if (!row.last_movement_at) return <span className="text-muted-foreground/70">—</span>
    return (
      <span className="whitespace-nowrap">
        {dayWords(row.last_movement_at)}
        {ago !== null && ago >= 30 ? <small className={cn("block text-[11px]", ago >= 90 ? "text-signal-rose-ink" : "text-signal-amber-ink")}>{num(ago)} days ago</small> : null}
      </span>
    )
  }

  return (
    <>
      {/* Phone: one card per material. */}
      <div className="space-y-3 sm:hidden">
        {groups.map((group) => (
          <section key={group.key} aria-label={group.label}>
            {grouped ? (
              <div className="mb-1.5 flex items-baseline justify-between gap-2 px-0.5">
                <h3 className="text-[13px] font-semibold">{group.label} <span className="font-normal text-muted-foreground">· {num(group.rows.length)}</span></h3>
              </div>
            ) : null}
            {grouped ? <p className="mb-1.5 flex flex-col px-0.5 text-[11.5px] text-muted-foreground"><UnitTotalsWords rows={group.rows} /></p> : null}
            <ul className="space-y-2">
              {group.rows.map((row) => (
                <li key={row.item_id}>
                  <button
                    type="button"
                    onClick={() => onOpen(row)}
                    className={cn("block w-full rounded-xl border bg-card p-3 text-left active:bg-muted", selectedId === row.item_id ? "border-primary" : row.low ? "border-signal-amber-line" : "border-border")}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="min-w-0">
                        <span className="block font-mono text-[11px] text-muted-foreground">{row.item_code}{showPlant ? ` · ${plantName(row.plant_id)}` : ""}</span>
                        <span className="block text-[13.5px] font-semibold leading-5">{row.name}</span>
                        {subtitle(row) ? <span className="block text-[12px] text-muted-foreground">{subtitle(row)}</span> : null}
                      </span>
                      <ChevronRight className="mt-1 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-1"><TypeBadge type={row.type} label={row.type_label} /><LowBadge low={row.low} /></div>
                    <SplitBar row={row} className="mt-2" />
                    <dl className="mt-2 grid grid-cols-3 gap-x-2 gap-y-1 text-[12px]">
                      <div><dt className="text-muted-foreground">On hand</dt><dd><QtyCell value={row.on_hand} unit={row.unit} strong zeroDash={false} /></dd></div>
                      <div><dt className="text-muted-foreground">Available</dt><dd><QtyCell value={row.usable} unit={row.unit} strong zeroDash={false} /></dd></div>
                      <div><dt className="text-muted-foreground">QC / hold</dt><dd><QtyCell value={row.qc_pending + row.hold} unit={row.unit} /></dd></div>
                      <div><dt className="text-muted-foreground">Value</dt><dd className="font-semibold tabular-nums" title={inrExact(row.value_inr)}>{row.value_inr > 0 ? inrWords(row.value_inr) : row.no_cost_qty > 0 ? <span className="font-normal text-signal-amber-ink">No cost</span> : "—"}</dd></div>
                      <div><dt className="text-muted-foreground">Pieces</dt><dd className="tabular-nums">{piecesCell(row)}</dd></div>
                      <div><dt className="text-muted-foreground">Cover</dt><dd><CoverWords days={row.cover_days} /></dd></div>
                    </dl>
                    <p className="mt-1.5 text-[11.5px] text-muted-foreground">Last movement {dayWords(row.last_movement_at, true)}{row.reserved > 0 ? ` · ${q(row.reserved, row.unit)} ${row.unit} reserved` : ""}</p>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      {/* sm and up: the register table. */}
      <div className="hidden overflow-x-auto rounded-xl border border-border sm:block">
        <table className={cn("w-full text-[13px]", showType ? "min-w-[1060px]" : "min-w-[960px]")}>
          <thead>
            <tr className="border-b border-border bg-[hsl(var(--surface-2))] text-[11.5px] text-muted-foreground">
              <SortHeader label="Material" sortKey="name" sort={sort} onSort={onSort} align="left" className="pl-3" />
              {showType ? <SortHeader label="Type" sort={sort} onSort={onSort} align="left" /> : null}
              <SortHeader label="Split" sort={sort} onSort={onSort} align="left" className="min-w-[140px]" />
              <SortHeader label="On hand" sortKey="qty" sort={sort} onSort={onSort} />
              <SortHeader label="Reserved" sort={sort} onSort={onSort} />
              <SortHeader label="Available" sortKey="available" sort={sort} onSort={onSort} />
              <SortHeader label="QC / hold" sort={sort} onSort={onSort} />
              <SortHeader label="Value" sortKey="value" sort={sort} onSort={onSort} />
              <SortHeader label="Reels / lots" sort={sort} onSort={onSort} />
              <SortHeader label="Last move" sortKey="moved" sort={sort} onSort={onSort} />
              <SortHeader label="Cover" sortKey="cover" sort={sort} onSort={onSort} className="pr-3" />
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <Fragment key={group.key}>
                {grouped ? (
                  <tr className="border-b border-border bg-muted/60">
                    <th scope="rowgroup" colSpan={colCount} className="px-3 py-1.5 text-left text-[12px] font-normal text-muted-foreground">
                      <span className="mr-2 text-[12.5px] font-semibold text-foreground">{group.label}</span>
                      <span className="mr-3">{num(group.rows.length)} {group.rows.length === 1 ? "material" : "materials"}</span>
                      <span className="inline-flex flex-wrap gap-x-3"><UnitTotalsWords rows={group.rows} /></span>
                      {group.rows.some((r) => r.value_inr > 0) ? (
                        <span className="ml-3 font-semibold text-foreground" title={inrExact(group.rows.reduce((s, r) => s + r.value_inr, 0))}>
                          {inrWords(group.rows.reduce((s, r) => s + r.value_inr, 0))}
                        </span>
                      ) : null}
                    </th>
                  </tr>
                ) : null}
                {group.rows.map((row) => {
                  const qcHold = row.qc_pending + row.hold
                  return (
                    <tr
                      key={row.item_id}
                      onClick={() => onOpen(row)}
                      className={cn("cursor-pointer border-b border-border transition-colors last:border-b-0 hover:bg-muted/50", selectedId === row.item_id && "bg-primary/[.06]")}
                    >
                      <td className="max-w-[300px] py-2 pl-3 pr-2.5 align-middle">
                        <button
                          type="button"
                          onClick={(event) => { event.stopPropagation(); onOpen(row) }}
                          className="block max-w-full text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                          aria-label={`Open ${row.name}`}
                        >
                          <span className="block font-mono text-[11px] text-muted-foreground">{row.item_code}{showPlant ? <span className="font-sans font-semibold text-foreground/80"> · {plantName(row.plant_id)}</span> : null}</span>
                          <span className="block truncate font-semibold text-foreground" title={row.name}>{row.name}</span>
                          {subtitle(row) || row.low ? (
                            <span className="mt-0.5 flex flex-wrap items-center gap-1 text-[11.5px] text-muted-foreground">
                              {subtitle(row) ? <span>{subtitle(row)}</span> : null}
                              <LowBadge low={row.low} />
                            </span>
                          ) : null}
                        </button>
                      </td>
                      {showType ? <td className="px-2.5 py-2"><TypeBadge type={row.type} label={row.type_label} /></td> : null}
                      <td className="min-w-[140px] px-2.5 py-2">
                        <SplitBar row={row} />
                        {row.reorder_level ? <span className="mt-0.5 block whitespace-nowrap text-[10.5px] text-muted-foreground">Reorder {q(row.reorder_level, row.unit)} {row.unit}</span> : null}
                      </td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right"><QtyCell value={row.on_hand} unit={row.unit} strong zeroDash={false} /></td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right"><QtyCell value={row.reserved} unit={row.unit} /></td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right"><span className={cn(row.usable > 0 && "text-signal-emerald-ink")}><QtyCell value={row.usable} unit={row.unit} strong zeroDash={false} /></span></td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right">
                        {qcHold > 0 ? (
                          <span title={`QC pending ${q(row.qc_pending, row.unit)} ${row.unit} · On hold ${q(row.hold, row.unit)} ${row.unit}`}>
                            <QtyCell value={qcHold} unit={row.unit} />
                            <small className="block text-[10.5px] text-muted-foreground">{row.qc_pending > 0 && row.hold > 0 ? "QC + hold" : row.qc_pending > 0 ? "QC pending" : "On hold"}</small>
                          </span>
                        ) : <span className="text-muted-foreground/70">—</span>}
                      </td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right tabular-nums" title={row.value_inr > 0 ? `${inrExact(row.value_inr)}${row.unit_rate ? ` · ₹${num(row.unit_rate, 2)} per ${row.unit}` : ""}` : undefined}>
                        {row.value_inr > 0 ? (
                          <>
                            <span className="font-semibold">{inrWords(row.value_inr)}</span>
                            {row.unit_rate ? <small className="block text-[10.5px] text-muted-foreground">₹{num(row.unit_rate, 2)} / {row.unit}</small> : null}
                          </>
                        ) : row.no_cost_qty > 0 ? <span className="text-[12px] text-signal-amber-ink">No cost</span> : <span className="text-muted-foreground/70">—</span>}
                      </td>
                      <td className="whitespace-nowrap px-2.5 py-2 text-right text-[12.5px] tabular-nums text-muted-foreground">{piecesCell(row)}</td>
                      <td className="px-2.5 py-2 text-right text-[12.5px]">{lastMove(row)}</td>
                      <td className="py-2 pl-2.5 pr-3 text-right"><CoverWords days={row.cover_days} /></td>
                    </tr>
                  )
                })}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

export function RegisterSkeleton() {
  return (
    <div className="space-y-2" role="status" aria-label="Loading the stock register">
      {[0, 1, 2, 3, 4, 5].map((n) => <div key={n} className="skeleton h-14 rounded-lg" />)}
    </div>
  )
}
