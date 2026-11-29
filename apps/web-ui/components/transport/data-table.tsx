"use client"

/**
 * One table for the transport pages: sort and filter on every column (components/common/column-filter),
 * cards below the small breakpoint, an optional totals row, and a row click for a detail drawer.
 */
import type { ReactNode } from "react"

import { ColumnFilterSummary, useColumnFilters, type FilterColumn } from "@/components/common/column-filter"
import { cn } from "@/lib/utils"

export type TableColumn<T> = {
  key: string
  label: string
  /** Text or number used by sort and filter (defaults to the rendered cell). */
  value?: (row: T) => unknown
  render: (row: T) => ReactNode
  align?: "left" | "right"
  /** Hidden on the phone card. */
  cardHidden?: boolean
  /** No sort / filter (actions). */
  plain?: boolean
  className?: string
}

/** "Net payable" as two short lines, so a dense header is no wider than its money. */
function stacked(label: string): ReactNode {
  // "Trips · km" → "Trips ·" / "km": a lone dot or slash never takes a line.
  const words = label.split(" ").reduce<string[]>((out, word) => ((word === "·" || word === "/") && out.length ? [...out.slice(0, -1), `${out[out.length - 1]} ${word}`] : [...out, word]), [])
  return words.length < 2 ? label : <span className="inline-block leading-[1.15]">{words.map((word, index) => <span key={index}>{index ? <br /> : null}{word}</span>)}</span>
}

export function DataTable<T>({ rows, columns, rowKey, onRowClick, rowLabel, totals, cardTitle, empty, testId, caption, dense }: {
  rows: T[]
  columns: Array<TableColumn<T>>
  rowKey: (row: T) => string
  onRowClick?: (row: T) => void
  /** Accessible name of the row button ("Open trip TR/26/0412"). */
  rowLabel?: (row: T) => string
  /** Cells of a totals row, by column key. */
  totals?: Partial<Record<string, ReactNode>>
  /** The heading of a phone card (defaults to the first column). */
  cardTitle?: (row: T) => ReactNode
  empty?: ReactNode
  testId?: string
  caption?: string
  /** Tighter cells and two-line headers for a wide money table (driver pay), so every column fits a 1366 px screen. */
  dense?: boolean
}) {
  const pad = dense ? "px-1.5" : "px-2.5"
  const filterColumns: FilterColumn<T>[] = columns.map((column) => ({ key: column.key, label: column.label, value: column.value || column.render, disabled: column.plain }))
  const table = useColumnFilters(rows, filterColumns)
  const shown = table.rows
  const first = columns[0]
  return (
    <div className="min-w-0" data-testid={testId}>
      <div className="relative hidden overflow-x-auto rounded-xl border border-border bg-card sm:block">
        <table className="w-full text-[13px]">
          {caption ? <caption className="sr-only">{caption}</caption> : null}
          <thead className="border-b border-border bg-[hsl(var(--surface-2))] text-[11.5px] font-semibold uppercase tracking-[.04em] text-muted-foreground">
            <tr>
              {columns.map((column) => (
                <th key={column.key} scope="col" aria-sort={column.plain ? undefined : table.ariaSort(column.key)} className={cn("whitespace-nowrap py-2", pad, column.align === "right" ? "text-right" : "text-left", column.className)}>
                  {column.plain ? <span className="sr-only">{column.label}</span> : table.header(column.key, dense ? stacked(column.label) : undefined)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {shown.map((row) => (
              <tr key={rowKey(row)} className={cn(onRowClick ? "cursor-pointer hover:bg-muted/60" : "")} onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={onRowClick ? (event) => { if (event.key === "Enter" && event.target === event.currentTarget) onRowClick(row) } : undefined}
                tabIndex={onRowClick ? 0 : undefined} aria-label={onRowClick && rowLabel ? rowLabel(row) : undefined}>
                {columns.map((column) => (
                  <td key={column.key} className={cn("py-2 align-top", pad, column.align === "right" ? "text-right tabular-nums" : "", column.className)}>{column.render(row)}</td>
                ))}
              </tr>
            ))}
          </tbody>
          {totals && shown.length ? (
            <tfoot className="border-t-2 border-border bg-[hsl(var(--surface-2))] font-semibold">
              <tr>
                {columns.map((column, index) => (
                  <td key={column.key} className={cn("py-2", pad, column.align === "right" ? "text-right tabular-nums" : "", column.className)}>{totals[column.key] ?? (index === 0 ? "Total" : null)}</td>
                ))}
              </tr>
            </tfoot>
          ) : null}
        </table>
        {!shown.length ? <div className="px-4 py-6 text-center text-[13px] text-muted-foreground">{rows.length ? "No row matches the column filters." : empty || "Nothing to show."}</div> : null}
        <ColumnFilterSummary shown={shown.length} total={rows.length} activeCount={table.activeCount} sorted={Boolean(table.sorted)} onClear={table.clearAll} />
      </div>

      {/* Phone: one card per row. */}
      <ul className="space-y-2 sm:hidden">
        {shown.map((row) => (
          <li key={rowKey(row)}>
            <div role={onRowClick ? "button" : undefined} tabIndex={onRowClick ? 0 : undefined} aria-label={onRowClick && rowLabel ? rowLabel(row) : undefined}
              onClick={onRowClick ? () => onRowClick(row) : undefined} onKeyDown={onRowClick ? (event) => { if (event.key === "Enter") onRowClick(row) } : undefined}
              className={cn("rounded-xl border border-border bg-card p-3", onRowClick ? "active:bg-muted" : "")}>
              <div className="text-[14px] font-semibold text-foreground">{cardTitle ? cardTitle(row) : first.render(row)}</div>
              <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-2">
                {columns.slice(cardTitle ? 0 : 1).filter((column) => !column.cardHidden).map((column) => (
                  <div key={column.key} className={cn("min-w-0", column.plain ? "col-span-2" : "")}>
                    {column.plain ? null : <dt className="text-[11px] font-semibold uppercase tracking-[.04em] text-muted-foreground">{column.label}</dt>}
                    <dd className="mt-0.5 break-words text-[13px] text-foreground">{column.render(row)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          </li>
        ))}
        {!shown.length ? <li className="rounded-xl border border-dashed border-border px-4 py-6 text-center text-[13px] text-muted-foreground">{empty || "Nothing to show."}</li> : null}
        {totals && shown.length ? (
          <li className="rounded-xl border border-border bg-muted p-3 text-[13px]">
            <p className="font-semibold">Total</p>
            <dl className="mt-1 grid grid-cols-2 gap-2">
              {columns.filter((column) => totals[column.key] != null).map((column) => (
                <div key={column.key}><dt className="text-[11px] font-semibold uppercase text-muted-foreground">{column.label}</dt><dd className="font-semibold tabular-nums">{totals[column.key]}</dd></div>
              ))}
            </dl>
          </li>
        ) : null}
      </ul>
    </div>
  )
}
