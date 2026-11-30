"use client"

// 30 Nov 2026 Reports R4 (decision 5): "Fast and slow movers" on Stock overview, the one extra of the retired
// Inventory intelligence page (/reports/inventory opens here, at #movers). Each material in its own unit:
// moving fast (shortest cover first), moving slowly (cover over 90 days) and not moving (nothing out in 30
// days, the ₹ tied up and when anything last went out). Finished goods in pcs, never kg.
import { useState } from "react"
import Link from "next/link"

import { Segmented } from "@/components/reports/frame"
import { cn } from "@/lib/utils"

import { inrWords, num, qty } from "./format"

export type StockMover = {
  item_id: string
  item_code: string
  name: string
  type: string
  type_label: string
  unit: string
  plant_id: string
  on_hand: number
  usable: number
  out_30d: number
  per_day: number | null
  cover_days: number | null
  value_inr: number
  has_cost: boolean
  last_out: string | null
  days_since_out: number | null
}

export type StockMovers = {
  window_days: number
  slow_cover_days: number
  counts: { fast: number; slow: number; not_moving: number }
  not_moving_value_inr: number
  not_moving_by_unit: Array<{ unit: string; qty: number }>
  fast: StockMover[]
  slow: StockMover[]
  not_moving: StockMover[]
}

type Group = "fast" | "slow" | "not_moving"

const shortName = (name: string) => {
  const match = String(name || "").match(/^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$/i)
  return match ? match[1].trim() : name
}
const dayWords = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "")

export function MoversPanel({ movers, plantName }: { movers: StockMovers; plantName?: (id: string) => string }) {
  const [group, setGroup] = useState<Group>(movers.counts.fast ? "fast" : movers.counts.not_moving ? "not_moving" : "slow")
  const rows = movers[group]
  const total = movers.counts[group]
  const maxCover = Math.max(1, ...movers.fast.map((row) => row.cover_days || 0))
  return (
    <div data-testid="stock-movers">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Segmented
          size="sm"
          ariaLabel="Movers"
          value={group}
          onChange={setGroup}
          options={[
            { key: "fast", label: "Moving fast", count: movers.counts.fast },
            { key: "slow", label: "Moving slowly", count: movers.counts.slow },
            { key: "not_moving", label: "Not moving", count: movers.counts.not_moving },
          ]}
        />
        {group === "not_moving" && movers.counts.not_moving ? (
          <p className="text-[12.5px] text-muted-foreground">
            <b className="text-foreground">{inrWords(movers.not_moving_value_inr)}</b> tied up ·{" "}
            {movers.not_moving_by_unit.map((row) => qty(row.qty, row.unit)).join(" · ")}
          </p>
        ) : null}
      </div>
      {rows.length ? (
        <ul className="rf-swap divide-y divide-border" key={group}>
          {rows.map((row) => (
            <li key={row.item_id}>
              <Link href={`/inventory/ledger?item_id=${encodeURIComponent(row.item_id)}`} className="rf-row flex items-center gap-3 rounded-md px-1 py-2 max-sm:min-h-11">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold">{shortName(row.name)}</span>
                  <span className="block truncate text-[11.5px] text-muted-foreground">
                    {row.item_code} · {row.type_label}
                    {plantName ? ` · ${plantName(row.plant_id)}` : ""}
                  </span>
                </span>
                {group === "not_moving" ? (
                  <span className="shrink-0 text-right text-[12.5px] tabular-nums">
                    <b>{qty(row.on_hand, row.unit)}</b>
                    <span className="block text-[11.5px] text-muted-foreground">
                      {row.has_cost ? inrWords(row.value_inr) : "no cost"} · {row.last_out ? `last out ${dayWords(row.last_out)}` : "never issued"}
                    </span>
                  </span>
                ) : (
                  <span className="w-[46%] shrink-0 text-right text-[12.5px] tabular-nums sm:w-[42%]">
                    <span className="flex items-center justify-end gap-2">
                      <span className="hidden h-1.5 flex-1 overflow-hidden rounded-full bg-muted sm:block" aria-hidden="true">
                        <span
                          className={cn("rf-bar-x block h-full rounded-full", (row.cover_days ?? 0) < 10 ? "bg-signal-rose-ink" : group === "slow" ? "bg-muted-foreground/50" : "bg-primary")}
                          style={{ width: `${Math.min(100, ((row.cover_days || 0) / (group === "slow" ? Math.max(1, row.cover_days || 1) : maxCover)) * 100)}%` }}
                        />
                      </span>
                      <b className={(row.cover_days ?? 0) < 10 ? "text-signal-rose-ink" : undefined}>{row.cover_days === null ? "—" : `${num(row.cover_days)} days`}</b>
                    </span>
                    <span className="block text-[11.5px] text-muted-foreground">
                      {qty(row.out_30d, row.unit)} out in {movers.window_days} days · {qty(row.usable, row.unit)} usable
                    </span>
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="py-4 text-center text-[13px] text-muted-foreground">
          {group === "fast" ? "Nothing went out in the last 30 days." : group === "slow" ? `Nothing in use lasts more than ${movers.slow_cover_days} days.` : "Every material in stock moved in the last 30 days."}
        </p>
      )}
      {total > rows.length ? <p className="mt-1 text-[11.5px] text-muted-foreground">The top {num(rows.length)} of {num(total)}. Stock balances lists every material.</p> : null}
      <p className="mt-2 text-[11.5px] text-muted-foreground">
        Out = reels issued, issues to production less returns, and finished goods dispatched, last {movers.window_days} days. Days of cover = usable ÷ use per day. Each in its own unit.
      </p>
    </div>
  )
}
