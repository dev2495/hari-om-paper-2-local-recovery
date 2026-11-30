"use client"

// 30 Nov: Stock balances, the rack grid (click filters the register) and the movements list with filters.
import { useMemo, useState } from "react"
import Link from "next/link"
import { ArrowDownLeft, ArrowLeftRight, ArrowUpRight, Check, Search } from "lucide-react"

import { num, whenIst } from "@/components/inventory/stock-overview/format"
import type { RegisterMove, RegisterRack } from "@/hooks/use-stock-register"
import { cn } from "@/lib/utils"

import { signedQty } from "./item-drawer"
import { MOVE_GROUPS, dayWords, type Filters } from "./model"
import { Segmented, q } from "./parts"

// ---------------------------------------------------------------- racks

const PURPOSE_WORD: Record<string, string> = { STORAGE: "Store", WIP: "Floor", DISPATCH: "Dispatch", QC: "QC area", RECEIVING: "Receiving" }

export function RackGrid({ racks, active, onPick, plantName, showPlant }: { racks: RegisterRack[]; active: string; onPick: (id: string) => void; plantName: (id: string) => string; showPlant: boolean }) {
  if (!racks.length) return <p className="py-6 text-center text-[13px] text-muted-foreground">No racks yet. Add them in Locations.</p>
  const isEmpty = (rack: RegisterRack) => rack.kg <= 0 && rack.pcs <= 0 && rack.reels <= 0 && rack.lots <= 0
  const sorted = [...racks].filter((rack) => !isEmpty(rack) || rack.location_id === active).sort((a, b) => b.kg + b.pcs - (a.kg + a.pcs) || a.code.localeCompare(b.code))
  const emptyRacks = racks.filter((rack) => isEmpty(rack) && rack.location_id !== active).sort((a, b) => a.code.localeCompare(b.code))
  return (
    <>
      {!sorted.length ? <p className="py-4 text-center text-[13px] text-muted-foreground">Nothing is on a rack yet.</p> : null}
      <ul className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
        {sorted.map((rack) => {
          const empty = rack.kg <= 0 && rack.pcs <= 0 && rack.reels <= 0 && rack.lots <= 0
          const share = rack.fill_percent ?? rack.share_of_fullest_percent
          const selected = active === rack.location_id
          return (
            <li key={rack.location_id}>
              <button
                type="button"
                aria-pressed={selected}
                onClick={() => onPick(selected ? "" : rack.location_id)}
                disabled={empty && !selected}
                className={cn(
                  "block h-full w-full rounded-xl border bg-card p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40",
                  selected ? "border-primary ring-1 ring-primary/40" : "border-border hover:border-primary/40",
                  empty && !selected && "cursor-default opacity-70 hover:border-border",
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="font-mono text-[13px] font-bold">{rack.code}</p>
                    <p className="truncate text-[12px] text-muted-foreground">
                      {[rack.name, rack.purpose ? PURPOSE_WORD[rack.purpose] || rack.purpose : null, showPlant ? plantName(rack.plant_id) : null].filter(Boolean).join(" · ")}
                    </p>
                  </div>
                  {selected ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-primary px-2 py-0.5 text-[11px] font-semibold text-primary-foreground"><Check className="h-3 w-3" aria-hidden="true" /> Filtering</span>
                  ) : empty ? (
                    <span className="rounded-full border border-border bg-muted px-2 py-0.5 text-[11px] font-semibold text-muted-foreground">Empty</span>
                  ) : null}
                </div>
                {!empty ? (
                  <>
                    <p className="mt-2 text-[17px] font-bold tabular-nums">
                      {rack.kg > 0 ? <>{q(rack.kg, "kg")}<small className="ml-0.5 text-[11.5px] font-semibold text-muted-foreground">kg</small></> : null}
                      {rack.kg > 0 && rack.pcs > 0 ? <span className="mx-1 text-muted-foreground">·</span> : null}
                      {rack.pcs > 0 ? <>{q(rack.pcs, "pcs")}<small className="ml-0.5 text-[11.5px] font-semibold text-muted-foreground">pcs</small></> : null}
                    </p>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={`${num(share)}% of the fullest rack`}>
                      <span className="block h-full rounded-full bg-[hsl(var(--chart-1))]" style={{ width: `${Math.max(2, Math.min(100, share))}%` }} />
                    </div>
                    <p className="mt-1 text-[11.5px] text-muted-foreground">
                      {[rack.reels ? `${num(rack.reels)} reels` : null, rack.lots ? `${num(rack.lots)} lots` : null, `${num(rack.item_count)} ${rack.item_count === 1 ? "material" : "materials"}`].filter(Boolean).join(" · ")}
                    </p>
                    <ul className="mt-2 space-y-0.5 border-t border-dashed border-border pt-1.5">
                      {rack.items.slice(0, 3).map((item) => (
                        <li key={item.item_id} className="flex justify-between gap-2 text-[12px]">
                          <span className="min-w-0 truncate" title={item.name}>{item.name}</span>
                          <span className="shrink-0 font-semibold tabular-nums">{q(item.qty, item.unit)} {item.unit}</span>
                        </li>
                      ))}
                      {rack.items.length > 3 ? <li className="text-[11.5px] text-muted-foreground">and {num(rack.items.length - 3)} more</li> : null}
                    </ul>
                  </>
                ) : <p className="mt-2 text-[12px] text-muted-foreground">Nothing on this rack.</p>}
              </button>
            </li>
          )
        })}
      </ul>
      {emptyRacks.length ? (
        <p className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
          <span className="font-semibold">Empty:</span>
          {emptyRacks.map((rack) => (
            <span key={rack.location_id} className="rounded-md border border-dashed border-border px-1.5 py-0.5 font-mono text-[11.5px]" title={[rack.name, showPlant ? plantName(rack.plant_id) : null].filter(Boolean).join(" · ") || undefined}>
              {rack.code}{showPlant ? <span className="font-sans"> · {plantName(rack.plant_id)}</span> : null}
            </span>
          ))}
        </p>
      ) : null}
      <p className="mt-2 text-[11.5px] text-muted-foreground">No rack has a usual load set yet, so the bar compares each rack with the fullest one. Tap a rack to show only what is on it in the register.</p>
    </>
  )
}

// ---------------------------------------------------------------- movements

const DIRS = [
  { key: "all", label: "In and out" },
  { key: "in", label: "In" },
  { key: "out", label: "Out" },
] as const

const PAGE = 15

function DirIcon({ move }: { move: RegisterMove }) {
  if (move.group === "transfer" || move.direction === "none") return <ArrowLeftRight className="h-3.5 w-3.5" aria-hidden="true" />
  return move.direction === "in" ? <ArrowDownLeft className="h-3.5 w-3.5" aria-hidden="true" /> : <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
}

export function MovementsPanel({ moves, window, filters, setFilters, today, showPlant, plantName, onOpenItem, fetching }: {
  moves: RegisterMove[]
  window: { from: string; to: string; capped: boolean; cap: number }
  filters: Filters
  setFilters: (patch: Partial<Filters>) => void
  today: string
  showPlant: boolean
  plantName: (id: string) => string
  onOpenItem: (itemId: string) => void
  fetching: boolean
}) {
  const [shown, setShown] = useState(PAGE)
  const counts = useMemo(() => {
    const out: Record<string, number> = { all: moves.length }
    for (const m of moves) out[m.group] = (out[m.group] || 0) + 1
    return out
  }, [moves])
  const rows = useMemo(() => {
    const needle = filters.mq.trim().toLowerCase()
    return moves.filter((m) => {
      if (filters.mtype !== "all" && m.group !== filters.mtype) return false
      if (filters.mdir !== "all" && m.direction !== filters.mdir) return false
      if (!needle) return true
      return [m.what, m.item, m.item_code, m.document].some((f) => String(f || "").toLowerCase().includes(needle))
    })
  }, [moves, filters.mtype, filters.mdir, filters.mq])
  const tone = (m: RegisterMove) => (m.qty > 0 ? "text-signal-emerald-ink" : m.qty < 0 ? "text-signal-rose-ink" : "text-muted-foreground")
  const iconTone = (m: RegisterMove) => (m.direction === "in" ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" : m.direction === "out" ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" : "border-border bg-muted text-muted-foreground")

  return (
    <>
      <div className="mb-3 flex flex-wrap items-end gap-2">
        <Segmented
          label="Movement type"
          value={filters.mtype as (typeof MOVE_GROUPS)[number]["key"]}
          options={MOVE_GROUPS.filter((g) => g.key === "all" || counts[g.key]).map((g) => ({ key: g.key, label: g.label, count: counts[g.key] || 0 }))}
          onChange={(key) => { setFilters({ mtype: key }); setShown(PAGE) }}
        />
        <Segmented label="Direction" value={filters.mdir} options={DIRS} onChange={(key) => { setFilters({ mdir: key }); setShown(PAGE) }} />
        <div className="grid grid-cols-2 gap-2 max-sm:w-full">
        <label className="flex flex-col text-[11.5px] font-semibold text-muted-foreground">
          From
          <input type="date" value={filters.mfrom || window.from} max={filters.mto || window.to} onChange={(e) => setFilters({ mfrom: e.target.value })} className="mt-0.5 h-9 rounded-lg border border-border bg-card px-2 text-[13px] font-normal text-foreground max-sm:h-11" />
        </label>
        <label className="flex flex-col text-[11.5px] font-semibold text-muted-foreground">
          To
          <input type="date" value={filters.mto || window.to} min={filters.mfrom || window.from} max={today} onChange={(e) => setFilters({ mto: e.target.value })} className="mt-0.5 h-9 rounded-lg border border-border bg-card px-2 text-[13px] font-normal text-foreground max-sm:h-11" />
        </label>
        </div>
        <label className="relative flex min-w-[200px] flex-1 items-center sm:max-w-[280px]">
          <span className="sr-only">Find a movement</span>
          <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          <input type="search" value={filters.mq} onChange={(e) => setFilters({ mq: e.target.value })} placeholder="Material, GRN, job card, reel…" className="h-9 w-full rounded-lg border border-border bg-card pl-8 pr-3 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40 max-sm:h-11" />
        </label>
      </div>
      <p className="mb-2 text-[12px] text-muted-foreground" role="status">
        {fetching ? "Loading… " : ""}
        {num(rows.length)} {rows.length === 1 ? "movement" : "movements"} from {dayWords(window.from, true)} to {dayWords(window.to, true)}
        {window.capped ? ` · only the latest ${num(window.cap)} are listed, pick a shorter range to see older ones` : ""}
      </p>
      {!rows.length ? (
        <p className="rounded-xl border border-dashed border-border py-8 text-center text-[13px] text-muted-foreground">No movements match. Try a longer date range or clear the filters.</p>
      ) : (
        <>
          <ul className="divide-y divide-border rounded-xl border border-border sm:hidden">
            {rows.slice(0, shown).map((m, index) => (
              <li key={`${m.kind}-${m.at}-${index}`} className="flex items-start gap-2.5 px-3 py-2.5">
                <span className={cn("mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg border", iconTone(m))}><DirIcon move={m} /></span>
                <span className="min-w-0 flex-1">
                  <button type="button" onClick={() => onOpenItem(m.item_id)} className="block text-left text-[13px] font-semibold">{m.item || "Material"}</button>
                  <span className="block text-[12px] text-muted-foreground">{m.what} · {whenIst(m.at, today)}</span>
                  {m.document ? <span className="block text-[12px]">{m.href ? <Link href={m.href} className="font-semibold text-primary hover:underline">{m.document}</Link> : <span className="text-muted-foreground">{m.document}</span>}</span> : null}
                </span>
                <span className={cn("shrink-0 text-[13px] font-bold tabular-nums", tone(m))}>{signedQty(m)}</span>
              </li>
            ))}
          </ul>
          <div className="hidden overflow-x-auto rounded-xl border border-border sm:block">
            <table className="w-full min-w-[760px] text-[13px]">
              <thead>
                <tr className="border-b border-border bg-[hsl(var(--surface-2))] text-left text-[11.5px] font-semibold text-muted-foreground">
                  <th scope="col" className="px-3 py-2">When</th>
                  <th scope="col" className="px-2.5 py-2">Movement</th>
                  <th scope="col" className="px-2.5 py-2">Material</th>
                  {showPlant ? <th scope="col" className="px-2.5 py-2">Plant</th> : null}
                  <th scope="col" className="px-2.5 py-2 text-right">Quantity</th>
                  <th scope="col" className="px-3 py-2">Document</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {rows.slice(0, shown).map((m, index) => (
                  <tr key={`${m.kind}-${m.at}-${index}`} className="hover:bg-muted/40">
                    <td className="whitespace-nowrap px-3 py-2 text-muted-foreground">{whenIst(m.at, today)}</td>
                    <td className="px-2.5 py-2">
                      <span className="inline-flex items-center gap-2">
                        <span className={cn("grid h-6 w-6 shrink-0 place-items-center rounded-md border", iconTone(m))}><DirIcon move={m} /></span>
                        <span>{m.what}{m.status ? <span className="text-muted-foreground"> · {m.status}</span> : null}</span>
                      </span>
                    </td>
                    <td className="max-w-[260px] px-2.5 py-2">
                      <button type="button" onClick={() => onOpenItem(m.item_id)} className="block max-w-full truncate text-left font-semibold hover:text-primary hover:underline" title={m.item || undefined}>{m.item || "Material"}</button>
                      {m.item_code ? <span className="block font-mono text-[11px] text-muted-foreground">{m.item_code}</span> : null}
                    </td>
                    {showPlant ? <td className="whitespace-nowrap px-2.5 py-2 text-muted-foreground">{plantName(m.plant_id)}</td> : null}
                    <td className={cn("whitespace-nowrap px-2.5 py-2 text-right font-bold tabular-nums", tone(m))}>{signedQty(m)}</td>
                    <td className="max-w-[200px] truncate px-3 py-2" title={m.document || undefined}>
                      {m.document ? (m.href ? <Link href={m.href} className="font-semibold text-primary hover:underline">{m.document}</Link> : <span className="text-muted-foreground">{m.document}</span>) : <span className="text-muted-foreground/70">—</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > shown ? (
            <div className="mt-2 flex justify-center">
              <button type="button" onClick={() => setShown((n) => n + PAGE * 2)} className="erp-btn-secondary inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] max-sm:min-h-11">
                Show more ({num(rows.length - shown)} left)
              </button>
            </div>
          ) : null}
        </>
      )}
    </>
  )
}
