"use client"

// 30 Nov 2026 Reports R3 (Floor): Tooling on the report frame. Every figure stands as of now (a ledger, not a
// period). When no tool is entered the page says so once ("No tools entered yet…") instead of five empty tables
// and four 0 cards; otherwise: tools by type, what is away or retired, output per tool, output between
// sharpenings (each grinding starts the next cycle) and the tool history, in plain words.
import { useMemo } from "react"

import {
  BarList,
  CHART,
  EmptyState,
  KpiRow,
  KpiTile,
  MiniBar,
  ReportBoundary,
  ReportGrid,
  ReportPage,
  ReportPanel,
  ReportTable,
  num,
  partState,
  qty,
  whenIst,
  useReportPlant,
  words,
  type ReportColumn,
} from "@/components/reports/frame"
import { useToolAssetReport } from "@/hooks/use-inventory"
import { useToolReport } from "@/hooks/use-master-data"
import { TOOL_CATEGORY_LABELS } from "@/lib/spec-sheet"

const typeWord = (category: unknown) => TOOL_CATEGORY_LABELS[String(category || "")] || words(category)
const STATUS: Record<string, string> = {
  AVAILABLE: "In the store", ISSUED: "On a machine", MAINTENANCE: "In maintenance", GRINDING_OUT: "Out for grinding", SCRAP: "Scrapped",
  ACTIVE: "In use", INACTIVE: "Not in use",
}
const EVENT: Record<string, string> = {
  SPEC_SELECTED: "Chosen on a spec", PRODUCTION_USED: "Used in production", STATUS_CHANGE: "Status changed", MAINTENANCE: "Sent for maintenance", SCRAP: "Scrapped",
}
const SOURCE: Record<string, string> = { SPEC: "Spec", SPEC_SHEET: "Spec", JOB_CARD: "Job card", MANUAL: "By hand", MASTER: "Masters" }
const statusWord = (value: unknown) => STATUS[String(value || "")] || words(value)
const eventWord = (value: unknown) => EVENT[String(value || "")] || words(value)

function Tooling() {
  const { plantName } = useReportPlant()
  const toolsQ = useToolReport()
  const assetsQ = useToolAssetReport()
  const tools: any = toolsQ.data || {}
  const assets: any = assetsQ.data || {}
  const ts = tools.summary || {}
  const as = assets.summary || {}
  const toolsState = partState(toolsQ)
  const assetsState = partState(assetsQ)
  const loaded = !toolsState.loading && !assetsState.loading && !toolsState.error && !assetsState.error
  const nothing = loaded && !Number(ts.total_tools || 0) && !Number(as.total_assets || 0) && !(tools.recent_logs || []).length

  const byType = useMemo(() => {
    const map = new Map<string, any>()
    for (const row of (assets.by_category || []) as any[]) map.set(row.category, { ...row, definitions: 0, usage: 0 })
    for (const row of (tools.by_category || []) as any[]) {
      const entry = map.get(row.category) || { category: row.category, assets: 0, available: 0, issued: 0, maintenance: 0, grinding_out: 0, scrap: 0, produced_qty: 0, definitions: 0, usage: 0 }
      entry.definitions += Number(row.count || 0)
      entry.usage += Number(row.usage_count || 0)
      map.set(row.category, entry)
    }
    return Array.from(map.values())
  }, [assets.by_category, tools.by_category])
  const away = ((assets.asset_output || []) as any[]).filter((row) => ["MAINTENANCE", "GRINDING_OUT", "SCRAP"].includes(String(row.status)))

  const toolName = (row: any) => (
    <span><span className="font-semibold">{row.definition_name || row.tool_name || "Tool"}</span><span className="block text-[11.5px] text-muted-foreground">{[row.asset_no, typeWord(row.category)].filter(Boolean).join(" · ")}</span></span>
  )
  const typeColumns: Array<ReportColumn<any>> = [
    { key: "type", header: "Type", card: "title", sortValue: (row) => typeWord(row.category), cell: (row) => <span className="font-semibold">{typeWord(row.category)}</span> },
    { key: "tools", header: "Tools", align: "right", card: "value", sortValue: (row) => Number(row.assets || 0), cell: (row) => num(row.assets) },
    { key: "where", header: "Where they are", card: "fact", cell: (row) => (
      <MiniBar className="w-28" parts={[
        { label: "In the store", value: row.available, color: CHART.good },
        { label: "On a machine", value: row.issued, color: CHART.c2 },
        { label: "Out for grinding", value: row.grinding_out, color: CHART.warn },
        { label: "In maintenance", value: row.maintenance, color: CHART.c4 },
        { label: "Scrapped", value: row.scrap, color: CHART.bad },
      ]} />
    ) },
    { key: "store", header: "In the store", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.available || 0), cell: (row) => num(row.available) },
    { key: "away", header: "Away", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.grinding_out || 0) + Number(row.maintenance || 0), cell: (row) => num(Number(row.grinding_out || 0) + Number(row.maintenance || 0)) },
    { key: "output", header: "Output", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => Number(row.produced_qty || 0), cell: (row) => qty(row.produced_qty, "pcs") },
    { key: "defs", header: "Kinds in Masters", align: "right", hideBelow: "xl", sortValue: (row) => Number(row.definitions || 0), cell: (row) => num(row.definitions) },
  ]
  const outputColumns: Array<ReportColumn<any>> = [
    { key: "tool", header: "Tool", card: "title", sortValue: (row) => row.asset_no, cell: toolName },
    { key: "status", header: "Now", card: "meta", sortValue: (row) => statusWord(row.status), cell: (row) => <span className={row.status === "SCRAP" ? "text-signal-rose-ink" : row.status === "GRINDING_OUT" || row.status === "MAINTENANCE" ? "text-signal-amber-ink" : ""}>{statusWord(row.status)}</span> },
    { key: "cycle", header: "Sharpened", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.grind_version || 0), cell: (row) => `${num(row.grind_version)} time${Number(row.grind_version) === 1 ? "" : "s"}` },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.usage_count || 0), cell: (row) => num(row.usage_count) },
    { key: "good", header: "Good output", align: "right", card: "value", sortValue: (row) => Number(row.produced_qty || 0), cell: (row) => <b>{qty(row.produced_qty, "pcs")}</b> },
    { key: "scrap", header: "Scrap output", align: "right", card: "fact", hideBelow: "lg", sortValue: (row) => Number(row.scrap_qty || 0), cell: (row) => (Number(row.scrap_qty) ? <span className="text-signal-rose-ink">{qty(row.scrap_qty, "pcs")}</span> : "0") },
  ]
  const cycleColumns: Array<ReportColumn<any>> = [
    { key: "tool", header: "Tool", card: "title", sortValue: (row) => row.asset_no, cell: toolName },
    { key: "cycle", header: "Between sharpenings", card: "meta", sortValue: (row) => Number(row.grind_version || 0), cell: (row) => (Number(row.grind_version) ? `After sharpening ${num(row.grind_version)}` : "Before the first sharpening") },
    { key: "runs", header: "Runs", align: "right", card: "fact", sortValue: (row) => Number(row.usage_count || 0), cell: (row) => num(row.usage_count) },
    { key: "good", header: "Good output", align: "right", card: "value", sortValue: (row) => Number(row.produced_qty || 0), cell: (row) => <b>{qty(row.produced_qty, "pcs")}</b> },
    { key: "scrap", header: "Scrap output", align: "right", card: "fact", hideBelow: "md", sortValue: (row) => Number(row.scrap_qty || 0), cell: (row) => qty(row.scrap_qty, "pcs") },
    { key: "last", header: "Last used", card: "fact", hideBelow: "lg", sortValue: (row) => row.last_used_at, cell: (row) => whenIst(row.last_used_at) },
  ]
  const historyColumns: Array<ReportColumn<any>> = [
    { key: "when", header: "When", card: "meta", sortValue: (row) => row.created_at, cell: (row) => whenIst(row.created_at) },
    { key: "tool", header: "Tool", card: "title", sortValue: (row) => row.tool_name, cell: (row) => <span><span className="font-semibold">{row.tool_name}</span><span className="block text-[11.5px] text-muted-foreground">{typeWord(row.category)}</span></span> },
    { key: "event", header: "What happened", card: "value", sortValue: (row) => eventWord(row.event_type), cell: (row) => <span className={row.event_type === "SCRAP" ? "text-signal-rose-ink" : row.event_type === "MAINTENANCE" ? "text-signal-amber-ink" : ""}>{eventWord(row.event_type)}</span> },
    { key: "source", header: "From", card: "fact", hideBelow: "md", cell: (row) => <span>{SOURCE[String(row.source_type)] || words(row.source_type)}{row.source_ref ? <span className="block text-[11.5px] text-muted-foreground">{row.source_ref}</span> : null}</span> },
    { key: "notes", header: "Notes", card: "fact", hideBelow: "lg", cell: (row) => <span className="text-muted-foreground">{row.notes || "—"}</span> },
  ]

  return (
    <ReportPage
      title="Tooling"
      purpose="Which tools we have and where they are, what each tool made, what it made between sharpenings, and what happened to it. As it stands now."
      plant={plantName}
      calculatedAt={assetsQ.dataUpdatedAt ? new Date(assetsQ.dataUpdatedAt).toISOString() : null}
      onRefresh={() => { void toolsQ.refetch(); void assetsQ.refetch() }}
      refreshing={toolsQ.isFetching || assetsQ.isFetching}
      testId="tooling-report-page"
    >
      {nothing ? (
        <ReportPanel title="No tools yet">
          <EmptyState title="No tools entered yet." hint="Add tools in Masters › Tools to see usage here: tools by type, output per tool and between sharpenings, and each tool's history." action={{ href: "/masters/tools", label: "Masters › Tools" }} />
        </ReportPanel>
      ) : (
        <>
          <KpiRow cols={6}>
            <KpiTile label="Tools" scope="now" value={as.total_assets} unit="tools" state={assetsState} testId="kpi-tools"
              detail={<><b>{num(ts.active)}</b> of {num(ts.total_tools)} kinds in use in Masters</>}
              info={{ how: "Physical tools received with a QR (each one counted), and the kinds of tool set up in Masters › Tools." }} />
            <KpiTile label="In the store" scope="now" value={as.available} unit="tools" state={assetsState}
              detail="ready to issue" visual={<MiniBar parts={[{ label: "In the store", value: as.available, color: CHART.good }]} total={Number(as.total_assets || 0) || undefined} />} />
            <KpiTile label="On a machine" scope="now" value={as.issued} unit="tools" state={assetsState} detail="issued now" />
            <KpiTile label="Away" scope="now" value={Number(as.grinding_out || 0) + Number(as.maintenance || 0)} unit="tools" state={assetsState}
              tone={Number(as.grinding_out || 0) + Number(as.maintenance || 0) > 0 ? "warn" : null}
              detail={<>{num(as.grinding_out)} out for grinding · {num(as.maintenance)} in maintenance</>} />
            <KpiTile label="Scrapped" scope="now" value={as.scrap} unit="tools" state={assetsState} detail={<>{num(ts.scrap)} kinds retired in Masters</>} />
            <KpiTile label="Output on tools" scope="now" value={as.produced_qty} unit="pcs" state={assetsState}
              detail="good output recorded against the tools, all time"
              info={{ how: "Good output of the job-card stages a tool was used on, from each tool's usage record. No planned quantity is used." }} />
          </KpiRow>

          <ReportGrid wide>
            <ReportPanel title="Tools by type" hint="How many of each type, and where they are now." state={assetsState} action={{ href: "/masters/tools", label: "Manage tools" }}>
              <ReportTable caption="Tools by type" rows={byType} rowKey={(row) => row.category} columns={typeColumns} pageSize={10}
                empty={{ title: "No tool received with a QR yet.", action: { href: "/masters/tools", label: "Masters › Tools" } }} />
            </ReportPanel>
            <ReportPanel title="Away or retired" hint="Tools out for grinding, in maintenance or scrapped." state={assetsState}>
              <ReportTable caption="Tools away or retired" rows={away} rowKey={(row) => row.asset_no} pageSize={10}
                rowTone={(row) => (row.status === "SCRAP" ? "alert" : "warn")}
                empty={{ title: "Every tool is in the store or on a machine." }}
                columns={[outputColumns[0], outputColumns[1], outputColumns[4]]} />
            </ReportPanel>
          </ReportGrid>

          <ReportGrid wide>
            <ReportPanel title="Output per tool" hint="Good and scrap output of every tool over its life, the most output first." state={assetsState}>
              <ReportTable caption="Output per tool" rows={assets.asset_output || []} rowKey={(row: any) => row.asset_no} columns={outputColumns} initialSort={{ key: "good", dir: "desc" }}
                empty={{ title: "No tool received with a QR yet." }} />
            </ReportPanel>
            <ReportPanel title="Most used kinds" hint="How often each kind of tool was chosen or used, from Masters › Tools." state={toolsState}>
              <BarList unit="times" emptyText="No tool use logged yet."
                rows={((tools.usage || []) as any[]).slice(0, 10).map((row, index) => ({
                  key: `${row.category}-${row.tool_name}-${row.event_type}-${index}`,
                  label: `${typeWord(row.category)}: ${row.tool_name}`,
                  value: Number(row.count || 0),
                  color: CHART.c2,
                  detail: `${eventWord(row.event_type)} · last ${whenIst(row.last_used_at)}`,
                }))} />
            </ReportPanel>
          </ReportGrid>

          <ReportPanel title="Output between sharpenings" hint="Each return from grinding starts the next cycle; what each cycle made." state={assetsState}>
            <ReportTable caption="Output between sharpenings" rows={assets.grind_cycles || []} rowKey={(row: any) => `${row.asset_no}-${row.grind_version}`} columns={cycleColumns}
              empty={{ title: "Nothing yet.", hint: "This fills once an issued tool is used on a finished job-card stage." }} />
          </ReportPanel>

          <ReportPanel title="Tool history" hint="The latest events: chosen on a spec, used in production, status changed." state={toolsState}>
            <ReportTable caption="Tool history, newest first" rows={tools.recent_logs || []} rowKey={(row: any) => String(row.id)} columns={historyColumns} initialSort={{ key: "when", dir: "desc" }}
              empty={{ title: "No tool event yet.", hint: "Events show once a spec names a tool or a job card uses one." }} />
          </ReportPanel>
        </>
      )}
    </ReportPage>
  )
}

export default function ToolingReportPage() {
  return (
    <ReportBoundary>
      <Tooling />
    </ReportBoundary>
  )
}
