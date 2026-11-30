"use client"

// 30 Nov: the Stock balances side drawer for one material: split, reorder level, its reels / lots and its
// recent movements, with links to Reel trace, the stock book and the reorder rules.
import { useMemo, useState } from "react"
import Link from "next/link"
import * as DialogPrimitive from "@radix-ui/react-dialog"
import { BookOpen, ExternalLink, GitBranch, SlidersHorizontal, X } from "lucide-react"

import { PartError, partErrorReason } from "@/components/reports/kpi-info"
import { inrExact, inrWords, num, whenIst } from "@/components/inventory/stock-overview/format"
import { useBalancesRegisterItem, type RegisterMove, type RegisterRow } from "@/hooks/use-stock-register"
import { cn } from "@/lib/utils"

import { dayWords } from "./model"
import { CoverWords, LowBadge, SplitBar, SplitLegend, StatusPill, TypeBadge, q } from "./parts"

function Fact({ label, children, tone }: { label: string; children: React.ReactNode; tone?: "warn" | "alert" }) {
  return (
    <div className="min-w-0 rounded-lg border border-border bg-[hsl(var(--surface-2))] px-2.5 py-2">
      <dt className="text-[11px] font-semibold text-muted-foreground">{label}</dt>
      <dd className={cn("mt-0.5 truncate text-[14px] font-bold tabular-nums", tone === "warn" && "text-signal-amber-ink", tone === "alert" && "text-signal-rose-ink")}>{children}</dd>
    </div>
  )
}

export function signedQty(move: Pick<RegisterMove, "qty" | "unit">) {
  const sign = move.qty > 0 ? "+" : move.qty < 0 ? "−" : ""
  return `${sign}${q(Math.abs(move.qty), move.unit)} ${move.unit}`.trim()
}

export function ItemDrawer({ row, open, onClose, plantName, showPlant, today }: {
  row: RegisterRow | null
  open: boolean
  onClose: () => void
  plantName: (id: string) => string
  showPlant: boolean
  today: string
}) {
  const detail = useBalancesRegisterItem(open && row ? row.item_id : null)
  const [tab, setTab] = useState<"pieces" | "moves">("pieces")
  const [stateFilter, setStateFilter] = useState<"all" | "UNRESTRICTED" | "QC_HOLD" | "other">("all")
  const data = detail.data?.detail
  const reels = useMemo(() => (data?.reels || []).filter((r) => stateFilter === "all" || (stateFilter === "other" ? !["UNRESTRICTED", "QC_HOLD"].includes(r.stock_status) : r.stock_status === stateFilter)), [data?.reels, stateFilter])
  const lots = useMemo(() => (data?.lots || []).filter((r) => stateFilter === "all" || (stateFilter === "other" ? !["UNRESTRICTED", "QC_HOLD"].includes(r.stock_status) : r.stock_status === stateFilter)), [data?.lots, stateFilter])
  const pieceCount = (data?.reels.length || 0) + (data?.lots.length || 0)
  const tracksReels = row?.tracking === "REEL"
  const pieceWord = tracksReels ? (row?.type === "PARCHMENT" ? "Rolls" : "Reels") : row?.type === "FINISHED_GOODS" ? "Boxes" : "Lots"

  return (
    <DialogPrimitive.Root open={open && Boolean(row)} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[hsl(224_30%_6%/.38)] backdrop-blur-[2px]" />
        <DialogPrimitive.Content
          className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[560px] flex-col border-l border-border bg-card text-card-foreground shadow-2xl outline-none sm:w-[92vw]"
          aria-describedby={undefined}
        >
          {row ? (
            <>
              <header className="border-b border-border px-4 pb-3 pt-4 sm:px-5">
                <div className="flex items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="font-mono text-[11.5px] text-muted-foreground">{row.item_code}{showPlant ? ` · ${plantName(row.plant_id)}` : ""}</p>
                    <DialogPrimitive.Title className="text-[18px] font-semibold leading-6 tracking-tight">{row.name}</DialogPrimitive.Title>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
                      <TypeBadge type={row.type} label={row.type_label} />
                      <LowBadge low={row.low} />
                      {row.gsm ? <span>{num(row.gsm)} GSM</span> : null}
                      {row.bf ? <span>· {num(row.bf)} BF</span> : null}
                      <span>· counted in {row.unit}</span>
                    </div>
                  </div>
                  <DialogPrimitive.Close className="grid h-11 w-11 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40" aria-label="Close the material panel">
                    <X className="h-4 w-4" aria-hidden="true" />
                  </DialogPrimitive.Close>
                </div>
              </header>

              <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-5">
                <SplitBar row={row} height="h-4" />
                <SplitLegend className="mt-2" />
                <dl className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <Fact label="On hand">{q(row.on_hand, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></Fact>
                  <Fact label="Available">{q(row.usable, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></Fact>
                  <Fact label="Reserved">{q(row.reserved, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></Fact>
                  <Fact label="QC pending" tone={row.qc_pending > 0 ? "warn" : undefined}>{q(row.qc_pending, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></Fact>
                  <Fact label="On hold" tone={row.hold > 0 ? "alert" : undefined}>{q(row.hold, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></Fact>
                  <Fact label="Value">
                    <span title={inrExact(row.value_inr)}>{row.value_inr > 0 ? inrWords(row.value_inr) : row.no_cost_qty > 0 ? "No cost set" : "—"}</span>
                  </Fact>
                  <Fact label="Reorder level">{row.reorder_level ? <>{q(row.reorder_level, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></> : <span className="text-[13px] font-semibold text-muted-foreground">Not set</span>}</Fact>
                  <Fact label="Use a day (30 days)">{row.use_per_day > 0 ? <>{q(row.use_per_day, row.unit)} <small className="text-[11px] text-muted-foreground">{row.unit}</small></> : <span className="text-[13px] font-semibold text-muted-foreground">No use</span>}</Fact>
                  <Fact label="Days of cover"><CoverWords days={row.cover_days} /></Fact>
                </dl>
                <p className="mt-2 text-[12px] text-muted-foreground">
                  {row.reorder_level
                    ? `Reorder level from ${row.reorder_source === "POLICY" ? "the stock-alert rule" : "the material master"}${row.safety_stock ? `, safety stock ${q(row.safety_stock, row.unit)} ${row.unit}` : ""}.`
                    : "No reorder level, so this material is never shown as low."}
                  {row.unit_rate ? ` Rate ₹${num(row.unit_rate, 2)} per ${row.unit}.` : ""}
                  {row.last_movement_at ? ` Last movement ${dayWords(row.last_movement_at, true)}.` : ""}
                </p>

                <nav aria-label="Open elsewhere" className="mt-3 flex flex-wrap gap-2">
                  <Link href={`/inventory/ledger?item_id=${encodeURIComponent(row.item_id)}`} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-border px-3 text-[12.5px] font-semibold hover:border-primary/40 max-sm:min-h-11">
                    <BookOpen className="h-3.5 w-3.5" aria-hidden="true" /> Stock book
                  </Link>
                  {tracksReels ? (
                    <Link href="/inventory/genealogy" className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-border px-3 text-[12.5px] font-semibold hover:border-primary/40 max-sm:min-h-11">
                      <GitBranch className="h-3.5 w-3.5" aria-hidden="true" /> Reel trace
                    </Link>
                  ) : null}
                  <Link href="/inventory/stock-alert-policies" className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-border px-3 text-[12.5px] font-semibold hover:border-primary/40 max-sm:min-h-11">
                    <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" /> Reorder rules
                  </Link>
                </nav>

                <div role="tablist" aria-label="Material detail" className="mt-4 flex gap-1 border-b border-border">
                  {([
                    { key: "pieces", label: pieceWord, count: data ? pieceCount : undefined },
                    { key: "moves", label: "Movements", count: data ? data.movements.length : undefined },
                  ] as const).map((t) => (
                    <button
                      key={t.key}
                      type="button"
                      role="tab"
                      aria-selected={tab === t.key}
                      onClick={() => setTab(t.key)}
                      className={cn("-mb-px inline-flex min-h-11 items-center gap-1.5 border-b-2 px-3 text-[13px] font-semibold", tab === t.key ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}
                    >
                      {t.label}
                      {typeof t.count === "number" ? <span className="rounded-full bg-muted px-1.5 text-[10.5px] font-bold tabular-nums text-muted-foreground">{num(t.count)}</span> : null}
                    </button>
                  ))}
                </div>

                {detail.isLoading ? (
                  <div className="space-y-2 pt-3" role="status" aria-label="Loading">
                    {[0, 1, 2, 3].map((n) => <div key={n} className="skeleton h-12 rounded-lg" />)}
                  </div>
                ) : detail.isError ? (
                  <div className="pt-3"><PartError reason={partErrorReason(detail.error)} onRetry={() => void detail.refetch()} /></div>
                ) : !data ? (
                  <p className="py-6 text-center text-[13px] text-muted-foreground">This material is not in this plant.</p>
                ) : tab === "pieces" ? (
                  <div className="pt-3">
                    {pieceCount ? (
                      <div role="group" aria-label="Show by state" className="mb-2 flex flex-wrap gap-1.5">
                        {([["all", "All"], ["UNRESTRICTED", "Usable"], ["QC_HOLD", "Waiting for QC"], ["other", "On hold"]] as const).map(([key, label]) => (
                          <button key={key} type="button" aria-pressed={stateFilter === key} onClick={() => setStateFilter(key)} className={cn("min-h-8 rounded-full border px-2.5 text-[12px] font-semibold max-sm:min-h-10", stateFilter === key ? "border-foreground bg-foreground text-background" : "border-border text-muted-foreground hover:text-foreground")}>
                            {label}
                          </button>
                        ))}
                      </div>
                    ) : null}
                    {tracksReels ? (
                      reels.length ? (
                        <ul className="divide-y divide-border rounded-xl border border-border">
                          {reels.map((reel) => (
                            <li key={reel.reel_id} className="flex items-start gap-3 px-3 py-2.5">
                              <div className="min-w-0 flex-1">
                                <p className="flex flex-wrap items-center gap-1.5">
                                  <b className="font-mono text-[13px]">{reel.code}</b>
                                  <StatusPill status={reel.stock_status} word={reel.status_word} />
                                </p>
                                <p className="mt-0.5 text-[12px] text-muted-foreground">
                                  {[reel.mill_no ? `Mill no. ${reel.mill_no}` : null, reel.rack ? `Rack ${reel.rack}` : "No rack", reel.age_days !== null ? `${num(reel.age_days)} ${reel.age_days === 1 ? "day" : "days"} old` : null, reel.gsm ? `${num(reel.gsm)} GSM` : null, reel.width_mm ? `${num(reel.width_mm)} mm` : null].filter(Boolean).join(" · ")}
                                </p>
                                <p className="text-[11.5px] text-muted-foreground">
                                  {reel.grn_no ? (reel.receipt_id ? <Link href={`/purchase/receipts/${reel.receipt_id}`} className="font-semibold text-primary hover:underline">GRN {reel.grn_no}</Link> : `GRN ${reel.grn_no}`) : "Opening stock"}
                                  {reel.inward_date ? ` · in ${dayWords(reel.inward_date, true)}` : ""}
                                  {reel.supplier ? ` · ${reel.supplier}` : ""}
                                </p>
                              </div>
                              <div className="shrink-0 text-right">
                                <p className="text-[13.5px] font-bold tabular-nums">{q(reel.weight_kg, "kg")} <small className="text-[11px] font-medium text-muted-foreground">kg</small></p>
                                {reel.inward_kg && Math.abs(reel.inward_kg - reel.weight_kg) > 0.5 ? <p className="text-[11px] text-muted-foreground">of {q(reel.inward_kg, "kg")} kg</p> : null}
                                <Link href={`/inventory/genealogy?reel=${encodeURIComponent(reel.reel_id)}`} className="mt-0.5 inline-flex min-h-8 items-center gap-0.5 text-[11.5px] font-semibold text-primary hover:underline">
                                  Trace <ExternalLink className="h-3 w-3" aria-hidden="true" />
                                </Link>
                              </div>
                            </li>
                          ))}
                        </ul>
                      ) : <p className="py-6 text-center text-[13px] text-muted-foreground">{pieceCount ? "No pieces in this state." : "No reels in stock."}</p>
                    ) : lots.length ? (
                      <ul className="divide-y divide-border rounded-xl border border-border">
                        {lots.map((lot) => (
                          <li key={lot.batch_id} className="flex items-start gap-3 px-3 py-2.5">
                            <div className="min-w-0 flex-1">
                              <p className="flex flex-wrap items-center gap-1.5">
                                <b className="font-mono text-[13px]">{lot.code}</b>
                                <StatusPill status={lot.stock_status} word={lot.status_word} />
                              </p>
                              <p className="mt-0.5 text-[12px] text-muted-foreground">
                                {[lot.rack ? `Rack ${lot.rack}` : "No rack", lot.age_days !== null ? `${num(lot.age_days)} ${lot.age_days === 1 ? "day" : "days"} old` : null, lot.received_date ? `in ${dayWords(lot.received_date, true)}` : null, lot.supplier].filter(Boolean).join(" · ")}
                              </p>
                            </div>
                            <p className="shrink-0 text-[13.5px] font-bold tabular-nums">{q(lot.qty, row.unit)} <small className="text-[11px] font-medium text-muted-foreground">{row.unit}</small></p>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="py-6 text-center text-[13px] text-muted-foreground">{pieceCount ? "No pieces in this state." : row.on_hand > 0 ? "Kept in bulk without lots." : "Nothing in stock."}</p>
                    )}
                  </div>
                ) : (
                  <div className="pt-3">
                    <p className="mb-2 text-[12px] text-muted-foreground">Last {num(data.movement_days)} days{data.movements_capped ? `, latest ${num(data.movements.length)} shown` : ""}.</p>
                    {data.movements.length ? (
                      <ul className="divide-y divide-border rounded-xl border border-border">
                        {data.movements.map((move, index) => (
                          <li key={`${move.kind}-${move.at}-${index}`} className="flex items-start gap-3 px-3 py-2.5">
                            <div className="min-w-0 flex-1">
                              <p className="text-[13px] font-semibold">{move.what}{move.status ? <span className="font-normal text-muted-foreground"> · {move.status}</span> : null}</p>
                              <p className="text-[12px] text-muted-foreground">
                                {whenIst(move.at, today)}
                                {move.document ? <> · {move.href ? <Link href={move.href} className="font-semibold text-primary hover:underline">{move.document}</Link> : move.document}</> : null}
                              </p>
                            </div>
                            <p className={cn("shrink-0 text-[13px] font-bold tabular-nums", move.qty > 0 ? "text-signal-emerald-ink" : move.qty < 0 ? "text-signal-rose-ink" : "text-muted-foreground")}>{signedQty(move)}</p>
                          </li>
                        ))}
                      </ul>
                    ) : <p className="py-6 text-center text-[13px] text-muted-foreground">No movements in the last {num(data.movement_days)} days.</p>}
                  </div>
                )}
              </div>
            </>
          ) : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
