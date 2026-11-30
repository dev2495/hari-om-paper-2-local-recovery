"use client"

// 30 Nov 2026 Reports R0: the report table (as Stock balances): sortable headers, 25 rows at a time with
// "Show 25 more", a tap on a row opens the record or a side drawer, a sticky header, cards below `sm` (the
// less important columns stay in the drawer), and the honest empty / loading / error states.
import { useMemo, useRef, useState, type ReactNode } from "react"
import { useRouter } from "next/navigation"
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight } from "lucide-react"

import { cn } from "@/lib/utils"

import { num } from "./format"
import { ReportDrawer } from "./drawer"
import { EmptyState, PartBody, type FixLink, type PartState } from "./states"

export type ReportColumn<T> = {
  key: string
  header: string
  /** The cell. Names first, a code small under them; numbers with their unit. */
  cell: (row: T) => ReactNode
  /** Sort by this (numbers, ISO dates or text). No sortValue → the header does not sort. */
  sortValue?: (row: T) => number | string | null | undefined
  align?: "left" | "right"
  /** Hidden below this width on the table (still in the drawer and, when `card`, on the phone card). */
  hideBelow?: "md" | "lg" | "xl"
  /** On the phone card: "title" (the row's name), "meta" (a small line under it), "value" (right side), or a fact line. */
  card?: "title" | "meta" | "value" | "fact"
  className?: string
  /** Column width hint ("12rem", "30%"). */
  width?: string
}

export type ReportTableProps<T> = {
  columns: Array<ReportColumn<T>>
  rows: T[]
  rowKey: (row: T) => string
  /** What the table lists, for screen readers ("Late orders, oldest first"). */
  caption: string
  pageSize?: number
  initialSort?: { key: string; dir: "asc" | "desc" }
  /** A row opens something (a link: use `rowHref`; this page's drawer: `drawer`). */
  onRowClick?: (row: T) => void
  rowHref?: (row: T) => string | null | undefined
  /** The side drawer of a row: its title and body. */
  drawer?: { title: (row: T) => ReactNode; subtitle?: (row: T) => ReactNode; body: (row: T) => ReactNode; footer?: (row: T) => ReactNode }
  /** Tone of a row (late, failed): a coloured edge, said in the row's words too. */
  rowTone?: (row: T) => "alert" | "warn" | null | undefined
  state?: PartState
  empty?: { title: string; hint?: ReactNode; action?: FixLink }
  /** Scroll inside the panel with a sticky header beyond this height (px). */
  maxHeight?: number
  className?: string
  testId?: string
}

type SortState = { key: string; dir: "asc" | "desc" } | null

const compareValues = (a: unknown, b: unknown) => {
  const empty = (value: unknown) => value === null || value === undefined || value === ""
  if (empty(a) && empty(b)) return 0
  if (empty(a)) return 1
  if (empty(b)) return -1
  if (typeof a === "number" && typeof b === "number") return a - b
  return String(a).localeCompare(String(b), "en-IN", { numeric: true, sensitivity: "base" })
}

const HIDE: Record<NonNullable<ReportColumn<unknown>["hideBelow"]>, string> = { md: "hidden md:table-cell", lg: "hidden lg:table-cell", xl: "hidden xl:table-cell" }

export function ReportTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  pageSize = 25,
  initialSort,
  onRowClick,
  rowHref,
  drawer,
  rowTone,
  state,
  empty = { title: "Nothing in this period." },
  maxHeight,
  className,
  testId,
}: ReportTableProps<T>) {
  const [sort, setSort] = useState<SortState>(initialSort || null)
  const [shown, setShown] = useState(pageSize)
  const [openKey, setOpenKey] = useState<string | null>(null)
  const router = useRouter()
  // The drawer keeps showing the last row while it slides out.
  const lastOpen = useRef<T | null>(null)

  const sorted = useMemo(() => {
    if (!sort) return rows
    const column = columns.find((entry) => entry.key === sort.key)
    if (!column?.sortValue) return rows
    const factor = sort.dir === "asc" ? 1 : -1
    return [...rows].sort((a, b) => {
      const result = compareValues(column.sortValue!(a), column.sortValue!(b))
      // empty values stay last in both directions
      const av = column.sortValue!(a)
      const bv = column.sortValue!(b)
      if (av === null || av === undefined || av === "" || bv === null || bv === undefined || bv === "") return result
      return result * factor
    })
  }, [rows, sort, columns])

  const visible = sorted.slice(0, shown)
  const openRow = openKey === null ? null : rows.find((row) => rowKey(row) === openKey) || null
  if (openRow) lastOpen.current = openRow
  const drawerRow = openRow || lastOpen.current
  const clickable = Boolean(onRowClick || rowHref || drawer)

  const open = (row: T) => {
    if (drawer) setOpenKey(rowKey(row))
    else if (onRowClick) onRowClick(row)
    else if (rowHref) {
      const href = rowHref(row)
      if (href) router.push(href)
    }
  }

  const toggleSort = (column: ReportColumn<T>) => {
    if (!column.sortValue) return
    setSort((current) => {
      if (!current || current.key !== column.key) return { key: column.key, dir: column.align === "right" ? "desc" : "asc" }
      return { key: column.key, dir: current.dir === "asc" ? "desc" : "asc" }
    })
    setShown(pageSize)
  }

  const titleColumn = columns.find((column) => column.card === "title") || columns[0]
  const metaColumns = columns.filter((column) => column.card === "meta")
  const valueColumn = columns.find((column) => column.card === "value")
  const factColumns = columns.filter((column) => column.card === "fact")

  return (
    <div className={cn("min-w-0", className)} data-testid={testId}>
      <PartBody state={state} skeletonLines={6}>
        {!rows.length ? (
          <EmptyState title={empty.title} hint={empty.hint} action={empty.action} />
        ) : (
          <>
            {/* phone: cards */}
            <ul className="rf-cards space-y-2 sm:hidden" aria-label={caption}>
              {visible.map((row) => {
                const tone = rowTone?.(row)
                const body = (
                  <>
                    <span className="flex items-start justify-between gap-3">
                      <span className="min-w-0">
                        <span className="block text-[13.5px] font-semibold">{titleColumn.cell(row)}</span>
                        {metaColumns.map((column) => <span key={column.key} className="block text-[12px] text-muted-foreground">{column.cell(row)}</span>)}
                      </span>
                      {valueColumn ? <span className="shrink-0 text-right text-[13px] font-semibold tabular-nums">{valueColumn.cell(row)}</span> : null}
                    </span>
                    {factColumns.length ? (
                      <span className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[12px]">
                        {factColumns.map((column) => (
                          <span key={column.key} className="min-w-0">
                            <span className="text-muted-foreground">{column.header}: </span>
                            <span className="font-semibold tabular-nums">{column.cell(row)}</span>
                          </span>
                        ))}
                      </span>
                    ) : null}
                  </>
                )
                const cardClass = cn(
                  "block w-full rounded-xl border bg-card p-3 text-left",
                  tone === "alert" ? "border-l-[3px] border-signal-rose-line border-l-signal-rose-ink" : tone === "warn" ? "border-l-[3px] border-signal-amber-line border-l-signal-amber-ink" : "border-border",
                )
                return (
                  <li key={rowKey(row)}>
                    {clickable ? (
                      <button type="button" onClick={() => open(row)} className={cn(cardClass, "rf-lift rf-focus min-h-11")}>
                        {body}
                      </button>
                    ) : (
                      <div className={cardClass}>{body}</div>
                    )}
                  </li>
                )
              })}
            </ul>

            {/* computer: the table */}
            <div className={cn("rf-table-wrap rf-table-desktop hidden overflow-auto rounded-lg border border-border sm:block")} style={maxHeight ? { maxHeight } : undefined}>
              <table className="rf-table w-full border-collapse text-[13px]">
                <caption className="sr-only">{caption}</caption>
                <thead>
                  <tr>
                    {columns.map((column) => {
                      const active = sort?.key === column.key
                      const Icon = active ? (sort?.dir === "asc" ? ArrowUp : ArrowDown) : ArrowUpDown
                      return (
                        <th
                          key={column.key}
                          scope="col"
                          aria-sort={active ? (sort?.dir === "asc" ? "ascending" : "descending") : undefined}
                          className={cn(
                            "sticky top-0 z-[1] whitespace-nowrap border-b border-border bg-[hsl(var(--surface-2))] px-2.5 py-2 text-[11px] font-bold uppercase tracking-[.03em] text-muted-foreground",
                            column.align === "right" ? "text-right" : "text-left",
                            column.hideBelow && HIDE[column.hideBelow],
                          )}
                          style={column.width ? { width: column.width } : undefined}
                        >
                          {column.sortValue ? (
                            <button type="button" onClick={() => toggleSort(column)} className={cn("rf-focus inline-flex items-center gap-1 rounded uppercase hover:text-foreground", column.align === "right" && "flex-row-reverse", active && "text-foreground")}>
                              {column.header}
                              <Icon className={cn("h-3 w-3", !active && "opacity-40")} aria-hidden="true" />
                            </button>
                          ) : (
                            column.header
                          )}
                        </th>
                      )
                    })}
                    {clickable ? <th scope="col" className="sticky top-0 z-[1] w-6 border-b border-border bg-[hsl(var(--surface-2))]"><span className="sr-only">Open</span></th> : null}
                  </tr>
                </thead>
                <tbody>
                  {visible.map((row) => {
                    const tone = rowTone?.(row)
                    return (
                      <tr
                        key={rowKey(row)}
                        onClick={clickable ? () => open(row) : undefined}
                        onKeyDown={clickable ? (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(row) } } : undefined}
                        tabIndex={clickable ? 0 : undefined}
                        className={cn("border-b border-border last:border-b-0", clickable && "rf-row cursor-pointer", tone === "alert" && "shadow-[inset_3px_0_0_hsl(var(--signal-rose-ink))]", tone === "warn" && "shadow-[inset_3px_0_0_hsl(var(--signal-amber-ink))]")}
                      >
                        {columns.map((column) => (
                          <td key={column.key} className={cn("px-2.5 py-2 align-middle", column.align === "right" && "whitespace-nowrap text-right tabular-nums", column.hideBelow && HIDE[column.hideBelow], column.className)}>
                            {column.cell(row)}
                          </td>
                        ))}
                        {clickable ? <td className="pr-2 text-muted-foreground"><ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></td> : null}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>

            <div className="rf-print-hide mt-2 flex flex-wrap items-center gap-3 text-[12px] text-muted-foreground">
              <span>
                Showing {num(visible.length)} of {num(rows.length)}
              </span>
              {shown < sorted.length ? (
                <button type="button" onClick={() => setShown((count) => count + pageSize)} className="erp-btn-secondary inline-flex min-h-8 items-center rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">
                  Show {num(Math.min(pageSize, sorted.length - shown))} more
                </button>
              ) : null}
              {shown > pageSize ? (
                <button type="button" onClick={() => setShown(pageSize)} className="rf-focus rounded font-semibold text-primary hover:underline max-sm:min-h-11">
                  Show fewer
                </button>
              ) : null}
            </div>
          </>
        )}
      </PartBody>
      {drawer ? (
        <ReportDrawer
          open={openRow !== null}
          onClose={() => setOpenKey(null)}
          title={drawerRow ? drawer.title(drawerRow) : ""}
          subtitle={drawerRow && drawer.subtitle ? drawer.subtitle(drawerRow) : undefined}
          footer={drawerRow && drawer.footer ? drawer.footer(drawerRow) : undefined}
        >
          {drawerRow ? drawer.body(drawerRow) : null}
        </ReportDrawer>
      ) : null}
    </div>
  )
}
