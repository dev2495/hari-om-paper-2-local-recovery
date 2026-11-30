"use client"

// 30 Nov 2026 Reports R4: Slitting on the report frame. "What went to the slitter, what came back, and which
// cards are not written?" Priority first: the cards still to write, grouped by day, shift and paper with their
// age (no flat wall of 70 "Pending" rows), and the cards written today. Wastage says "Not recorded" when no
// card is written, never 0 kg. By day: kg sent and coils made in two charts (two units).
import { useMemo, useState } from "react"
import Link from "next/link"
import { Scissors } from "lucide-react"

import { RoleGate } from "@/components/workspace/role-gate"
import { Collapsible, Pill } from "@/components/reports/material/bits"
import {
  CHART,
  EmptyState,
  KpiRow,
  KpiTile,
  MissingData,
  ReportBarChart,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  Refreshing,
  addDays,
  dateShort,
  dateWords,
  daysBetween,
  exportReportExcel,
  num,
  partState,
  pct,
  qty,
  timeIst,
  todayIst,
  useReportPeriod,
  useReportPlant,
  type ReportColumn,
} from "@/components/reports/frame"
import { useSlittingPeriod, type SlittingRow } from "@/hooks/use-report-material"

const WRITE_HREF = "/inventory/reels/issue"
const paperWords = (row: SlittingRow) => {
  const name = String(row.paper_name || row.paper_code || "Paper")
  const match = name.match(/^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$/i)
  return match ? match[1].trim() : name
}
const recordedDay = (row: SlittingRow) => {
  const at = row.slitting_card?.recorded_at
  if (!at) return null
  return todayIst(new Date(/Z|[+-]\d\d:?\d\d$/.test(at) ? at : `${at}Z`))
}

type Group = { key: string; day: string; shift: string; paper: string; rows: SlittingRow[]; kg: number; age: number }

function Slitting() {
  const period = useReportPeriod()
  const { plantName, allPlants, plantNameOf } = useReportPlant()
  const q = useSlittingPeriod({ from: period.from, to: period.to })
  const data = q.data
  const s = data?.summary
  const rows: SlittingRow[] = useMemo(() => data?.rows || [], [data])
  const state = partState(q)
  const today = todayIst()
  const [tab, setTab] = useState<"pending" | "all">("pending")
  const [excelBusy, setExcelBusy] = useState(false)

  const pending = useMemo(() => rows.filter((row) => !row.slitting_card), [rows])
  const doneToday = useMemo(() => rows.filter((row) => recordedDay(row) === today), [rows, today])
  const groups: Group[] = useMemo(() => {
    const map = new Map<string, Group>()
    for (const row of pending) {
      const key = `${row.issue_date}|${row.shift}|${row.paper_code}|${allPlants ? row.plant_id : ""}`
      const group = map.get(key) || { key, day: row.issue_date, shift: row.shift, paper: paperWords(row) + (allPlants ? ` · ${plantNameOf(row.plant_id)}` : ""), rows: [], kg: 0, age: Math.max(0, daysBetween(row.issue_date, today)) }
      group.rows.push(row)
      group.kg += Number(row.issued_weight_kg || 0)
      map.set(key, group)
    }
    return [...map.values()].sort((a, b) => a.day.localeCompare(b.day) || a.shift.localeCompare(b.shift))
  }, [pending, today, allPlants, plantNameOf])
  const oldest = groups.length ? groups[0].age : null
  // A day per bar up to 14 days; a longer period is grouped by week so a month is not a row of thin spikes.
  const periodDays = Math.round((Date.parse(`${period.to}T00:00:00Z`) - Date.parse(`${period.from}T00:00:00Z`)) / 86_400_000) + 1
  const weekly = periodDays > 14
  const bucket = weekly ? "week" : "day"
  const byDay = useMemo(() => {
    const map = new Map<string, { date: string; sent_kg: number; coils: number }>()
    for (let day = period.from; day <= period.to && day <= today; day = addDays(day, 1)) map.set(day, { date: day, sent_kg: 0, coils: 0 })
    for (const row of rows) {
      const entry = map.get(row.issue_date) || { date: row.issue_date, sent_kg: 0, coils: 0 }
      entry.sent_kg += Number(row.issued_weight_kg || 0)
      entry.coils += Number(row.slitting_card?.coils_made || 0)
      map.set(row.issue_date, entry)
    }
    const daily = [...map.values()].sort((a, b) => a.date.localeCompare(b.date))
    if (!weekly) return daily
    // Longer than 14 days: one bar per week (Monday to Sunday), keyed by its first day inside the period.
    const weeks = new Map<string, { date: string; sent_kg: number; coils: number }>()
    for (const entry of daily) {
      const weekday = (new Date(`${entry.date}T00:00:00Z`).getUTCDay() + 6) % 7 // Monday 0
      const monday = addDays(entry.date, -weekday)
      const key = monday < period.from ? period.from : monday
      const week = weeks.get(key) || { date: key, sent_kg: 0, coils: 0 }
      week.sent_kg += entry.sent_kg
      week.coils += entry.coils
      weeks.set(key, week)
    }
    return [...weeks.values()].sort((a, b) => a.date.localeCompare(b.date))
  }, [rows, period.from, period.to, today, weekly])
  const anyCards = Boolean(s && s.cards_written > 0)

  const reelColumns: Array<ReportColumn<SlittingRow>> = [
    { key: "date", header: "Sent", card: "meta", sortValue: (row) => `${row.issue_date}${row.shift}`, cell: (row) => <span>{dateWords(row.issue_date)}<span className="block text-[11.5px] text-muted-foreground">Shift {row.shift}</span></span> },
    { key: "reel", header: "Reel", card: "title", sortValue: (row) => row.reel_code, cell: (row) => <span><b>{row.reel_code}</b><span className="block text-[11.5px] text-muted-foreground">{paperWords(row)}{row.paper_code ? ` · ${row.paper_code}` : ""}{allPlants ? ` · ${plantNameOf(row.plant_id)}` : ""}</span></span> },
    { key: "kg", header: "Sent", align: "right", card: "value", sortValue: (row) => row.issued_weight_kg, cell: (row) => qty(row.issued_weight_kg, "kg") },
    { key: "coils", header: "Coils", align: "right", card: "fact", sortValue: (row) => row.slitting_card?.coils_made ?? null, cell: (row) => (row.slitting_card ? num(row.slitting_card.coils_made) : <span className="text-muted-foreground">—</span>) },
    {
      key: "waste", header: "Wastage", align: "right", card: "fact", sortValue: (row) => row.slitting_card?.wastage_kg ?? null,
      cell: (row) => (row.slitting_card ? <span>{qty(row.slitting_card.wastage_kg, "kg")}<span className="block text-[11.5px] text-muted-foreground">{pct(row.slitting_card.wastage_pct)}</span></span> : <span className="text-muted-foreground">Not recorded</span>),
    },
    { key: "card", header: "Card", card: "fact", sortValue: (row) => (row.slitting_card ? 1 : 0), cell: (row) => (row.slitting_card ? <Pill tone="good">Written</Pill> : <Pill tone="warn">To write</Pill>) },
  ]

  const excel = async () => {
    setExcelBusy(true)
    try {
      await exportReportExcel({
        report: "Slitting",
        plant: plantName || "Plant",
        from: period.from,
        to: period.to,
        periodLabel: period.label,
        sheets: [{ name: "Reels", rows, columns: [
          { head: "Sent on", width: 12, value: (row: SlittingRow) => dateWords(row.issue_date) },
          { head: "Shift", width: 6, value: (row: SlittingRow) => row.shift },
          { head: "Reel", width: 12, value: (row: SlittingRow) => row.reel_code },
          { head: "Paper", width: 20, value: (row: SlittingRow) => paperWords(row) },
          ...(allPlants ? [{ head: "Plant", width: 12, value: (row: SlittingRow) => plantNameOf(row.plant_id) }] : []),
          { head: "Sent kg", width: 10, value: (row: SlittingRow) => row.issued_weight_kg, fmt: "#,##0.0" },
          { head: "Coils", width: 8, value: (row: SlittingRow) => row.slitting_card?.coils_made ?? null, fmt: "0" },
          { head: "Wastage kg", width: 10, value: (row: SlittingRow) => (row.slitting_card ? row.slitting_card.wastage_kg : "Not recorded") },
          { head: "Wastage %", width: 9, value: (row: SlittingRow) => row.slitting_card?.wastage_pct ?? null, fmt: "0.00" },
          { head: "Card", width: 10, value: (row: SlittingRow) => (row.slitting_card ? "Written" : "To write") },
        ] }],
      })
    } finally {
      setExcelBusy(false)
    }
  }

  const notes = s && s.cards_pending
    ? [{ key: "pending", text: `${num(s.cards_pending)} ${s.cards_pending === 1 ? "reel sent to the slitter has" : "reels sent to the slitter have"} no slitting card, so their coils and wastage are not recorded and Material check shows no recipe use for them`, href: WRITE_HREF }]
    : []

  return (
    <ReportPage
      title="Slitting"
      purpose="What went to the slitter, what came back, and which cards are not written."
      plant={plantName}
      period={period}
      compare={false}
      onRefresh={() => q.refetch()}
      refreshing={q.isFetching}
      onExcel={rows.length ? excel : undefined}
      excelBusy={excelBusy}
      actions={<Link href={WRITE_HREF} className="erp-btn-primary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11"><Scissors className="h-3.5 w-3.5" aria-hidden="true" />Write slitting cards</Link>}
      testId="slitting-report"
    >
      <Refreshing busy={q.isPlaceholderData}>
        <KpiRow cols={5}>
          <KpiTile label="Cards to write" scope="now" value={s?.cards_pending} unit={s?.cards_pending === 1 ? "reel" : "reels"} state={state} tone={s?.cards_pending ? "warn" : null}
            detail={oldest !== null ? <>oldest sent <b>{oldest === 0 ? "today" : `${num(oldest)} ${oldest === 1 ? "day" : "days"} ago`}</b></> : "every reel has its card"} href={WRITE_HREF} />
          <KpiTile label="Written today" scope="now" value={doneToday.length} unit={doneToday.length === 1 ? "card" : "cards"} state={state}
            detail={doneToday.length ? <>{qty(doneToday.reduce((sum, row) => sum + Number(row.slitting_card?.coils_made || 0), 0), "coils")} made</> : "no card written today yet"} />
          <KpiTile label="Sent to the slitter" scope="period" periodTag={period.tag} value={s?.issued_kg} unit="kg" state={state} detail={s ? <><b>{qty(s.reels_issued, "reels")}</b></> : null} />
          <KpiTile label="Coils made" scope="period" periodTag={period.tag} value={s?.coils_made} unit="coils" state={state}
            notMeasured={s && !anyCards && s.reels_issued ? { label: "Not recorded", reason: `No slitting card is written for the ${num(s.reels_issued)} reels sent`, fix: { href: WRITE_HREF, label: "Write slitting cards" } } : null}
            detail={s ? <>from {qty(s.carded_kg, "kg")} with a card</> : null} />
          <KpiTile label="Wastage" scope="period" periodTag={period.tag} value={s?.wastage_kg} unit="kg" state={state}
            notMeasured={s && !anyCards ? { label: "Not recorded", reason: s.reels_issued ? `No slitting card is written for the ${num(s.reels_issued)} reels sent` : "Nothing was sent to the slitter", fix: s.reels_issued ? { href: WRITE_HREF, label: "Write slitting cards" } : undefined } : null}
            detail={s ? <><b>{pct(s.wastage_pct)}</b> of {qty(s.carded_kg, "kg")} carded</> : null}
            info={{ how: "Wastage kg written on the slitting cards ÷ the kg of those reels. Reels with no card are left out (not counted as 0).", period: period.label }} />
        </KpiRow>
      </Refreshing>
      <MissingData notes={notes} />

      <ReportGrid wide>
        <ReportPanel
          title={tab === "pending" ? "Cards to write" : "Every reel"}
          hint={tab === "pending" ? "Oldest first, grouped by day, shift and paper. Open a group to see its reels." : "Every reel sent to the slitter in the period, 25 at a time."}
          state={state}
          tabs={[{ key: "pending", label: "To write", count: pending.length }, { key: "all", label: "Every reel", count: rows.length }]}
          tab={tab}
          onTabChange={setTab}
          action={{ href: WRITE_HREF, label: "Write cards" }}
        >
          {tab === "pending" ? (
            groups.length ? (
              <div className="space-y-2" data-testid="slitting-pending-groups">
                {groups.map((group, index) => (
                  <Collapsible
                    key={group.key}
                    defaultOpen={index === 0 && groups.length === 1}
                    title={`${dateWords(group.day)} · Shift ${group.shift} · ${group.paper}`}
                    meta={`${qty(group.kg, "kg")} · sent ${group.age === 0 ? "today" : `${num(group.age)} ${group.age === 1 ? "day" : "days"} ago`}`}
                    count={`${num(group.rows.length)} ${group.rows.length === 1 ? "reel" : "reels"}`}
                    tone={group.age >= 3 ? "alert" : "warn"}
                  >
                    <ul className="grid gap-1 text-[12.5px] sm:grid-cols-2 lg:grid-cols-3">
                      {group.rows.map((row) => (
                        <li key={row.id} className="flex justify-between gap-2 tabular-nums"><b>{row.reel_code}</b><span className="text-muted-foreground">{qty(row.issued_weight_kg, "kg")}</span></li>
                      ))}
                    </ul>
                    <Link href={WRITE_HREF} className="mt-2 inline-flex min-h-9 items-center text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">Write these cards ›</Link>
                  </Collapsible>
                ))}
              </div>
            ) : (
              <EmptyState title="Every reel sent to the slitter has its card." hint="New reels sent to the slitter show here until their card is written." />
            )
          ) : (
            <ReportTable caption="Reels sent to the slitter" columns={reelColumns} rows={rows} rowKey={(row) => row.id} initialSort={{ key: "date", dir: "desc" }}
              rowTone={(row) => (row.slitting_card ? null : "warn")} empty={{ title: "Nothing was sent to the slitter in this period." }} />
          )}
        </ReportPanel>

        <div className="space-y-3">
          <ReportPanel title="Written today" hint={`Slitting cards written on ${dateWords(today)}.`} state={state} reveal={false}>
            {doneToday.length ? (
              <ul className="divide-y divide-border text-[12.5px]">
                {doneToday.map((row) => (
                  <li key={row.id} className="flex items-center justify-between gap-2 py-1.5">
                    <span><b>{row.reel_code}</b> · {paperWords(row)}<span className="block text-[11.5px] text-muted-foreground">{row.slitting_card?.recorded_by || "—"} · {timeIst(row.slitting_card?.recorded_at ? `${row.slitting_card.recorded_at}${/Z|[+-]\d\d:?\d\d$/.test(row.slitting_card.recorded_at) ? "" : "Z"}` : null)}</span></span>
                    <span className="tabular-nums">{qty(row.slitting_card?.coils_made, "coils")} · {qty(row.slitting_card?.wastage_kg, "kg")} waste</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="py-3 text-center text-[13px] text-muted-foreground">No card written today yet.</p>
            )}
          </ReportPanel>
          <ReportPanel title="By paper" hint="Reels with a card: coils and wastage." state={state} reveal={false}>
            {data?.by_paper?.length ? (
              <ul className="space-y-1.5 text-[12.5px]">
                {data.by_paper.map((row) => (
                  <li key={row.paper_code} className="flex justify-between gap-2 tabular-nums">
                    <span><b>{row.paper_name ? row.paper_name.replace(/^(.*?\b(\d+(?:\.\d+)?))\s+\2\s*GSM$/i, "$1") : row.paper_code}</b><span className="text-muted-foreground"> · {qty(row.reels, "reels")}</span></span>
                    <span>{qty(row.coils_made, "coils")} · <span className={Number(row.wastage_pct) > 3 ? "font-semibold text-signal-rose-ink" : undefined}>{pct(row.wastage_pct)} waste</span></span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="py-3 text-center text-[13px] text-muted-foreground">No slitting card in this period, so nothing to show per paper.</p>
            )}
          </ReportPanel>
        </div>
      </ReportGrid>

      <ReportGrid>
        <ReportPanel title={`Sent to the slitter, by ${bucket}`} hint={weekly ? "kg of reels sent each week (Monday to Sunday; each bar is the week of the date under it)." : "kg of reels sent each day."} state={state}>
          <ReportBarChart data={byDay} x="date" granularity={bucket} xFormat={weekly ? (value) => `Week of ${dateShort(value)}` : undefined} unit="kg" height={190} series={[{ key: "sent_kg", label: "Sent", color: CHART.c8 }]} emptyText="Nothing sent to the slitter in this period." ariaLabel={`kg sent to the slitter per ${bucket}, ${period.label}`} />
        </ReportPanel>
        <ReportPanel title={`Coils made, by ${bucket} of sending`} hint={weekly ? "Coils written on the cards of the reels sent each week (Monday to Sunday)." : "Coils written on the cards of the reels sent each day."} state={state}>
          <ReportBarChart data={byDay} x="date" granularity={bucket} xFormat={weekly ? (value) => `Week of ${dateShort(value)}` : undefined} unit="coils" height={190} series={[{ key: "coils", label: "Coils", color: CHART.c1 }]} emptyText={anyCards ? "No coils in this period." : "Not recorded: no slitting card is written yet."} ariaLabel={`Coils made per ${bucket} of sending, ${period.label}`} />
        </ReportPanel>
      </ReportGrid>
    </ReportPage>
  )
}

export default function SlittingReportPage() {
  return (
    <RoleGate allow={["PlantManager", "Store", "Planner", "RMIssue"]}>
      <ReportBoundary>
        <Slitting />
      </ReportBoundary>
    </RoleGate>
  )
}
