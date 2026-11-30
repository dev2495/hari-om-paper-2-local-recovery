"use client"

// 30 Nov 2026 Reports R1: Exceptions, one page (the two old pages merged, decision 4) on the report frame.
// "What is stuck and who must act?": late orders, stopped cards, QC holds, short materials, floor entries to
// review and expiring orders. Counts as chips at the top (no ring), each list oldest first, 25 at a time, each
// row opens its record. ?kind=late|stopped|held|short|review|expiring shows one list (the Owner pack links here).
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import {
  EmptyState,
  HeadlineBand,
  MissingData,
  Refreshing,
  ReportPage,
  ReportPanel,
  ReportTable,
  Segmented,
  dateWords,
  num,
  partState,
  qty,
  stageWords,
  statusWords,
  useReportPeriod,
  useReportPlant,
  type PartState,
} from "@/components/reports/frame"
import { useExceptionReport } from "@/hooks/use-analytics"
import { canonicalShift } from "@/lib/shift"
import { useSalesOrderAggregates } from "@/hooks/use-sales"

type Kind = "all" | "late" | "stopped" | "held" | "short" | "review" | "expiring"
const KINDS: Kind[] = ["all", "late", "stopped", "held", "short", "review", "expiring"]

const isoDay = (value: unknown) => String(value || "").slice(0, 10)

export function ExceptionsReport() {
  const period = useReportPeriod()
  const { plantName, plantId, allPlants } = useReportPlant()
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const asked = String(search?.get("kind") || "all") as Kind
  const kind: Kind = KINDS.includes(asked) ? asked : "all"
  const q = useExceptionReport({ startDate: period.from, endDate: period.to, granularity: period.granularity, plant: allPlants ? "ALL" : plantId || undefined })
  const agg = useSalesOrderAggregates()
  const data: any = q.data || {}
  const summary: any = data.summary || {}
  const aggData: any = agg.data || {}
  const st = (key: string): PartState => partState(q, key)
  const list = (key: string): any[] => (Array.isArray(data[key]) ? data[key] : [])

  const late = [...list("delayed_orders")].sort((a, b) => isoDay(a.due_date).localeCompare(isoDay(b.due_date)))
  const stopped = list("blocked_jobs")
  const held = list("active_holds")
  const short = [...list("low_stock")].sort((a, b) => (a.severity === "CRITICAL" ? 0 : 1) - (b.severity === "CRITICAL" ? 0 : 1))
  const review = [...list("unscheduled_entries")].sort((a, b) => isoDay(a.business_date).localeCompare(isoDay(b.business_date)))
  const expired = agg.isError ? null : Number(aggData.expired_open_count ?? NaN)
  const expiring = agg.isError ? null : Number(aggData.expiring_7d_count ?? NaN)

  const counts: Record<Exclude<Kind, "all">, number | null> = {
    late: summary.delayed_orders ?? null,
    stopped: summary.blocked_jobs ?? null,
    held: summary.active_qc_holds ?? null,
    short: summary.low_stock_items ?? null,
    review: summary.floor_entries_to_review ?? null,
    expiring: Number.isFinite(expired) && Number.isFinite(expiring) ? Number(expired) + Number(expiring) : null,
  }
  const setKind = (next: Kind) => {
    const params = new URLSearchParams(search?.toString() || "")
    if (next === "all") params.delete("kind")
    else params.set("kind", next)
    const text = params.toString()
    router.replace(text ? `${pathname}?${text}` : pathname, { scroll: false })
  }
  const show = (k: Kind) => kind === "all" || kind === k
  const sentence = (() => {
    if (!q.data) return null
    const parts: string[] = []
    if (counts.late) parts.push(`${qty(counts.late, "orders")} late`)
    if (counts.stopped) parts.push(`${qty(counts.stopped, "cards")} stopped`)
    if (counts.held) parts.push(`${num(counts.held)} on QC hold`)
    if (counts.short) parts.push(`${num(counts.short)} ${counts.short === 1 ? "material" : "materials"} short`)
    if (counts.review) parts.push(`${num(counts.review)} floor ${counts.review === 1 ? "entry" : "entries"} to review`)
    if (expired) parts.push(`${qty(expired, "orders")} expired`)
    return parts.length ? `${parts.join("; ")}.` : "Nothing is late, stopped, held, short or expiring right now."
  })()
  const tone = (value: number | null) => (value ? ("alert" as const) : null)
  const chip = (k: Exclude<Kind, "all">, label: string, unit: string, detail: string) => ({
    label, value: counts[k] === null ? "—" : num(counts[k]), unit, tone: k === "review" || k === "expiring" ? (counts[k] ? ("warn" as const) : null) : tone(counts[k]), detail, href: `${pathname}?${new URLSearchParams({ ...Object.fromEntries(search?.entries() || []), kind: k }).toString()}`,
  })

  return (
    <ReportPage
      title="Exceptions"
      purpose="What is stuck and who must act: late, stopped, held, short and expiring. Oldest first; tap a row for the record."
      plant={plantName}
      period={period}
      compare={false}
      calculatedAt={data.meta?.calculated_at}
      onRefresh={() => { void q.refetch(); void agg.refetch() }}
      refreshing={q.isFetching}
      testId="exceptions-report-page"
    >
      <HeadlineBand
        title="Right now"
        sentence={sentence}
        state={partState(q)}
        chips={[
          chip("late", "Late", "orders", "Past the due date"),
          chip("stopped", "Stopped", "cards", "Hold or not started"),
          chip("held", "On QC hold", "holds", "Waiting for a decision"),
          chip("short", "Short", "materials", "Below reorder level"),
          chip("review", "To review", "entries", `Floor entries, ${period.tag}`),
          chip("expiring", "Expiring", "orders", "Expired or within 7 days"),
        ]}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Segmented ariaLabel="Which list" value={kind} onChange={setKind} options={[
          { key: "all", label: "All" }, { key: "late", label: "Late", count: counts.late }, { key: "stopped", label: "Stopped", count: counts.stopped },
          { key: "held", label: "Held", count: counts.held }, { key: "short", label: "Short", count: counts.short }, { key: "review", label: "To review", count: counts.review },
          { key: "expiring", label: "Expiring", count: counts.expiring },
        ]} />
      </div>
      <MissingData notes={data.meta?.data_notes || []} />

      <Refreshing busy={q.isPlaceholderData} dataKey={kind}>
        <div className="space-y-3">
          {show("late") ? (
            <ReportPanel id="late" title="Late orders" hint="Open orders with a line still to ship past its due date. Who acts: sales, with the plant head." action={{ href: "/sales-orders", label: "Orders" }} state={st("delayed_orders")}>
              <ReportTable caption="Late orders, oldest due first" rows={late} rowKey={(row: any) => row.order_id} rowHref={(row: any) => `/sales-orders/${row.order_id}`} rowTone={() => "alert"}
                empty={{ title: "No order is late", hint: "Every open order is within its due date." }}
                columns={[
                  { key: "order", header: "Order", card: "title", cell: (row: any) => row.order_no || "Order", sortValue: (row: any) => row.order_no },
                  { key: "customer", header: "Customer", card: "meta", cell: (row: any) => row.customer_name || "—", sortValue: (row: any) => row.customer_name },
                  { key: "due", header: "Due", card: "fact", cell: (row: any) => dateWords(row.due_date), sortValue: (row: any) => isoDay(row.due_date) },
                  { key: "late", header: "Late by", align: "right", card: "value", cell: (row: any) => qty(row.days_late, "days"), sortValue: (row: any) => row.days_late },
                  { key: "status", header: "Status", hideBelow: "md", cell: (row: any) => statusWords(row.status) },
                ]} />
            </ReportPanel>
          ) : null}

          {show("stopped") ? (
            <ReportPanel id="stopped" title="Stopped job cards" hint="Open cards on a QC hold, or whose current stage is planned but not started. Who acts: the plant head." action={{ href: "/production/job-cards", label: "Job cards" }} state={st("blocked_jobs")}>
              <ReportTable caption="Stopped job cards" rows={stopped} rowKey={(row: any) => row.job_card_id || row.job_card_no} rowHref={(row: any) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)} rowTone={() => "alert"}
                empty={{ title: "No card is stopped" }}
                columns={[
                  { key: "card", header: "Job card", card: "title", cell: (row: any) => row.job_card_no || "Card", sortValue: (row: any) => row.job_card_no },
                  { key: "customer", header: "Customer", card: "meta", cell: (row: any) => row.customer_name || "—", sortValue: (row: any) => row.customer_name },
                  { key: "stage", header: "Stage", card: "fact", cell: (row: any) => stageWords(row.current_stage), sortValue: (row: any) => row.current_stage },
                  { key: "why", header: "Why", card: "fact", cell: (row: any) => row.reason || statusWords(row.status) },
                  { key: "qty", header: "Planned", align: "right", hideBelow: "md", cell: (row: any) => qty(row.planned_qty, "pcs"), sortValue: (row: any) => row.planned_qty },
                ]} />
            </ReportPanel>
          ) : null}

          {show("held") ? (
            <ReportPanel id="held" title="QC holds" hint="Quality holds still open. Who acts: QC, then the plant head." action={{ href: "/quality/results", label: "Holds & inspections" }} state={st("active_qc_holds")}>
              <ReportTable caption="QC holds" rows={held} rowKey={(row: any) => String(row.id || row.job_card_id || row.job_card_no)} rowHref={(row: any) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : "/quality/results")} rowTone={() => "warn"}
                empty={{ title: "No QC hold is open" }}
                columns={[
                  { key: "card", header: "Job card", card: "title", cell: (row: any) => row.job_card_no || "—", sortValue: (row: any) => row.job_card_no },
                  { key: "stage", header: "Stage", card: "fact", cell: (row: any) => stageWords(row.stage_type), sortValue: (row: any) => row.stage_type },
                  { key: "why", header: "Reason", card: "meta", cell: (row: any) => row.reason || row.hold_reason || "Quality hold" },
                  { key: "since", header: "Since", hideBelow: "md", cell: (row: any) => dateWords(row.created_at || row.held_at), sortValue: (row: any) => isoDay(row.created_at || row.held_at) },
                ]} />
            </ReportPanel>
          ) : null}

          {show("short") ? (
            <ReportPanel id="short" title="Short materials" hint="Usable stock below the reorder level (critical first). A material with no reorder level is never shown here. Who acts: store and purchase." action={{ href: "/inventory/stock-alerts", label: "Stock alerts" }} state={st("low_stock_items")}>
              <ReportTable caption="Materials below the reorder level" rows={short} rowKey={(row: any) => `${row.plant_id}-${row.item_id || row.id}`} rowHref={() => "/inventory/stock-alerts"} rowTone={(row: any) => (row.severity === "CRITICAL" ? "alert" : "warn")}
                empty={{ title: "No material is below its reorder level" }}
                columns={[
                  { key: "item", header: "Material", card: "title", cell: (row: any) => row.name || row.item_code || "Material", sortValue: (row: any) => row.name },
                  { key: "usable", header: "Usable", align: "right", card: "value", cell: (row: any) => qty(row.usable_qty ?? row.available_qty, String(row.unit || "").toLowerCase()), sortValue: (row: any) => row.usable_qty ?? row.available_qty },
                  { key: "reorder", header: "Reorder at", align: "right", card: "fact", cell: (row: any) => qty(row.reorder_level, String(row.unit || "").toLowerCase()), sortValue: (row: any) => row.reorder_level },
                  { key: "level", header: "Level", card: "fact", cell: (row: any) => (row.severity === "CRITICAL" ? "Critical" : "Warning") },
                ]} />
            </ReportPanel>
          ) : null}

          {show("review") ? (
            <ReportPanel id="review" title="Floor entries to review" hint={`Floor entries saved with a flag (before planning, other machine, QC out of band…), ${period.label}. Who acts: the plant head.`} action={{ href: "/production/job-cards", label: "Job cards" }} state={st("floor_entries_to_review")}>
              <ReportTable caption="Floor entries to review, oldest first" rows={review} rowKey={(row: any) => `${row.entry_no || row.job_card_id}-${row.business_date}-${row.check}`} rowHref={(row: any) => (row.job_card_id ? `/production/job-cards/${row.job_card_id}` : null)} rowTone={() => "warn"}
                empty={{ title: "No floor entry waits for review" }}
                columns={[
                  { key: "check", header: "Check", card: "title", cell: (row: any) => row.check || "Review", sortValue: (row: any) => row.check },
                  { key: "card", header: "Job card", card: "meta", cell: (row: any) => row.job_card_no || "—", sortValue: (row: any) => row.job_card_no },
                  { key: "stage", header: "Stage", card: "fact", cell: (row: any) => stageWords(row.stage) },
                  { key: "date", header: "Date", card: "fact", cell: (row: any) => `${dateWords(row.business_date)}${canonicalShift(row.shift_code) ? ` · Shift ${canonicalShift(row.shift_code).slice(-1)}` : row.shift_code ? ` · ${row.shift_code}` : ""}`, sortValue: (row: any) => isoDay(row.business_date) },
                  { key: "who", header: "Operator", hideBelow: "md", cell: (row: any) => row.operator_name || "—" },
                  { key: "why", header: "Note", hideBelow: "lg", cell: (row: any) => row.reason || "—" },
                ]} />
            </ReportPanel>
          ) : null}

          {show("expiring") ? (
            <ReportPanel id="expiring" title="Expiring orders" hint="Open orders past their expiry date, and those that expire in the next 7 days. Who acts: sales." action={{ href: "/sales-orders?expired=1", label: "Expired orders" }} state={partState(agg)}>
              {expired || expiring ? (
                <div className="grid gap-2 sm:grid-cols-2">
                  <Link href="/sales-orders?expired=1" className="rf-lift rf-focus rounded-xl border border-signal-rose-line bg-card p-3">
                    <span className="block text-[12px] font-semibold text-muted-foreground">Expired, still open</span>
                    <span className="block text-[20px] font-bold tabular-nums text-signal-rose-ink">{qty(expired, "orders")}</span>
                    <span className="block text-[12px] text-muted-foreground">Extend, close or short close them ›</span>
                  </Link>
                  <Link href="/sales-orders" className="rf-lift rf-focus rounded-xl border border-signal-amber-line bg-card p-3">
                    <span className="block text-[12px] font-semibold text-muted-foreground">Expire within 7 days</span>
                    <span className="block text-[20px] font-bold tabular-nums text-signal-amber-ink">{qty(expiring, "orders")}</span>
                    <span className="block text-[12px] text-muted-foreground">Open orders ›</span>
                  </Link>
                </div>
              ) : <EmptyState title="No order is expired or about to expire" />}
            </ReportPanel>
          ) : null}
        </div>
      </Refreshing>
    </ReportPage>
  )
}
