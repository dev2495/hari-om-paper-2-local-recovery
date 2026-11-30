"use client"

// Stock overview (30 Nov 2026 Stream E, plan section 13; layout of the 29 Nov sample). One server call
// (GET /api/inventory/stock/summary) works out every figure: no row caps, kg and pcs never added, items with
// no cost listed instead of counted as ₹0, low stock from reorder levels and the stock-alert rules.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import Link from "next/link"
import { RotateCw, Search } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { useStockSummary, type StockSummary } from "@/hooks/use-stock-summary"
import { usePlants } from "@/hooks/use-system"
import { DataLine, KpiInfo, PartError, partErrorReason, type KpiInfoSpec } from "@/components/reports/kpi-info"
import { STOCK_COLORS, TYPE_FILTERS, inrShort, inrExact, kg, matches, num, timeIst, type TypeFilter } from "@/components/inventory/stock-overview/format"
import {
  AgeBars,
  AttentionList,
  FlowChart,
  GradeTable,
  HealthDonut,
  MovementsTable,
  OtherMaterials,
  PlantTable,
  RackMap,
  StockPanel,
  type PartState,
} from "@/components/inventory/stock-overview/panels"
import { MoversPanel } from "@/components/inventory/stock-overview/movers"
import { displayPlantScope } from "@/lib/plant-scope"
import { cn } from "@/lib/utils"

// Stock value and ageing live in the inventory report (Owner, Admin, Plant Manager, Planner, Store).
const VALUE_REPORT_ROLES = ["Owner", "Admin", "PlantManager", "Planner", "Store"]

const QUICK_ACTIONS = [
  { href: "/purchase/inward", label: "+ Receive goods" },
  { href: "/inventory/reels/issue", label: "Issue reels" },
  { href: "/inventory/production-issue", label: "Issue other materials" },
  { href: "/inventory/locations", label: "Move to a rack" },
  { href: "/inventory/stock-control?tab=counts", label: "Start a count" },
  { href: "/inventory/ledger", label: "Stock book" },
  { href: "/purchase/receipts", label: "Reprint labels" },
]

type TileProps = {
  label: string
  value: string
  unit?: string
  detail: ReactNode
  href?: string
  info: KpiInfoSpec
  bar?: Array<{ value: number; color: string }>
  tone?: "warn" | "alert"
  state: PartState
}

function Tile({ label, value, unit, detail, href, info, bar, tone, state }: TileProps) {
  const total = (bar || []).reduce((sum, part) => sum + Math.max(0, part.value), 0)
  return (
    <div
      className={cn(
        "relative min-w-0 rounded-xl border bg-card px-3.5 py-3 transition-colors",
        href && "hover:border-primary/40",
        tone === "warn" ? "border-signal-amber-line" : "border-border",
      )}
    >
      {href && !state.loading && !state.error ? <Link href={href} className="absolute inset-0 rounded-xl" aria-label={`Open the list behind ${label}`} /> : null}
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11.5px] font-semibold uppercase tracking-[.04em] text-muted-foreground">{label}</p>
        <KpiInfo label={label} spec={info} className="relative z-10" />
      </div>
      {state.loading ? (
        <p className="mt-1.5 text-[13px] text-muted-foreground" role="status">Loading…</p>
      ) : state.error ? (
        <div className="relative z-10 mt-1"><PartError compact reason={state.error} onRetry={state.retry} /></div>
      ) : (
        <>
          <p className={cn("mt-0.5 text-[22px] font-bold tabular-nums tracking-tight", tone === "alert" && "text-signal-rose-ink")}>
            {value}
            {unit ? <small className="ml-1 text-[13px] font-semibold text-muted-foreground">{unit}</small> : null}
          </p>
          <div className="text-[12px] leading-5 text-muted-foreground">{detail}</div>
          {bar && total > 0 ? (
            <div className="mt-1.5 flex h-[5px] overflow-hidden rounded-full bg-muted" aria-hidden="true">
              {bar.map((part, index) => <i key={index} className="block h-full" style={{ width: `${(Math.max(0, part.value) / total) * 100}%`, background: part.color }} />)}
            </div>
          ) : null}
        </>
      )}
    </div>
  )
}

export default function InventoryOverviewPage() {
  const { user, activeRole, activePlant } = useAuth()
  const myRoles = new Set([activeRole, user?.role, ...(user?.roles || [])].filter(Boolean) as string[])
  // 30 Nov Reports R4: Inventory intelligence is retired into this page (its movers are the panel below).
  const valueHref = VALUE_REPORT_ROLES.some((role) => myRoles.has(role)) ? "/inventory/balances" : undefined
  const summary = useStockSummary()
  const plants = usePlants()
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("ALL")
  const [search, setSearch] = useState("")

  const data = summary.data as StockSummary | undefined
  // /reports/inventory opens this page at #movers: scroll there once the figures above it have their height.
  const scrolledToMovers = useRef(false)
  useEffect(() => {
    if (scrolledToMovers.current || !data || typeof window === "undefined" || window.location.hash !== "#movers") return
    scrolledToMovers.current = true
    window.requestAnimationFrame(() => document.getElementById("movers")?.scrollIntoView({ block: "start" }))
  }, [data])
  const state: PartState = {
    loading: summary.isLoading,
    error: summary.isError ? partErrorReason(summary.error) : null,
    retry: () => void summary.refetch(),
  }
  const plantName = (id: string) =>
    (plants.data || []).find((plant: any) => String(plant.id).toLowerCase() === String(id).toLowerCase())?.name || displayPlantScope(id, "Plant")
  const allPlants = data ? data.plant_scope === "ALL" : String(activePlant || "").toUpperCase() === "ALL"
  const scopeName = allPlants ? "All plants" : activePlant ? plantName(activePlant) : ""

  const tiles = data?.tiles
  const at = data?.calculated_at
  const info = (how: string, rowsHref?: string, rowsLabel?: string): KpiInfoSpec => ({ how, period: "Right now", calculatedAt: at, rowsHref, rowsLabel })
  const value = inrShort(tiles?.value.total_inr || 0)
  const showPaper = typeFilter === "ALL" || typeFilter === "PAPER"

  const grades = useMemo(() => (data?.grades || []).filter((grade) => matches(search, grade.grade)), [data?.grades, search])
  const attention = useMemo(
    () => (data?.attention || []).filter((item: any) => (typeFilter === "ALL" || !item.type || item.type === typeFilter) && matches(search, item.title, item.detail)),
    [data?.attention, typeFilter, search],
  )
  const racks = useMemo(() => (data?.racks || []).filter((rack) => matches(search, rack.code, rack.name)), [data?.racks, search])
  const movements = useMemo(
    () => (data?.movements || []).filter((row) => (typeFilter === "ALL" || row.type === typeFilter) && matches(search, row.what, row.document, row.item)),
    [data?.movements, typeFilter, search],
  )
  const otherCards = useMemo(
    () => (data?.other_materials || []).filter((card) => (typeFilter === "ALL" || card.type === typeFilter) && (matches(search, card.label) || card.lines.some((line) => matches(search, line.name)))),
    [data?.other_materials, typeFilter, search],
  )
  const searching = search.trim().length > 0
  const nothingFound = searching && data && !grades.length && !attention.length && !racks.length && !movements.length && !otherCards.length

  // What is missing from these numbers (plan section 12: name it, never hide it).
  const gradesWithoutLevel = (data?.grades || []).filter((grade) => grade.reorder_level_kg === null).length
  const missing = data
    ? [
        data.value.no_cost.count ? { text: `${num(data.value.no_cost.count)} ${data.value.no_cost.count === 1 ? "item has" : "items have"} no cost`, href: "/inventory/rm-costing" } : null,
        gradesWithoutLevel ? { text: `${num(gradesWithoutLevel)} paper ${gradesWithoutLevel === 1 ? "grade has" : "grades have"} no reorder level`, href: "/inventory/stock-alert-policies" } : null,
        data.low_stock.no_reorder_level_count ? { text: `${num(data.low_stock.no_reorder_level_count)} items have no reorder level, so they are never shown as low`, href: "/inventory/stock-alert-policies" } : null,
        tiles && tiles.paper_cover.days === null && tiles.usable_now.kg > 0 ? "No paper was issued in the last 30 days, so cover can't be worked out" : null,
      ]
    : []
  const typeValue = data?.value.by_type.find((row) => row.type === typeFilter)
  const typeLow = (data?.low_stock.rows || []).filter((row) => row.type === typeFilter)

  return (
    <div className="space-y-3.5" data-testid="inventory-control-page">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0">
          <p className="text-[12px] text-muted-foreground">Stores › <b className="text-foreground">Stock</b>{scopeName ? ` · ${scopeName}` : ""}</p>
          <h1 className="text-[24px] font-semibold tracking-tight">Stock</h1>
          <p className="text-[13px] text-muted-foreground">What we have, what is usable, what is coming, and what needs attention. All figures are in kg unless marked pcs.</p>
        </div>
        <div className="ml-auto flex items-center gap-2 text-[12.5px] text-muted-foreground">
          {at ? <span>Updated {timeIst(at)}</span> : summary.isLoading ? <span>Loading…</span> : null}
          <button
            type="button"
            onClick={() => void summary.refetch()}
            disabled={summary.isFetching}
            aria-label="Refresh the stock figures"
            className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] max-sm:min-h-11"
          >
            <RotateCw className={cn("h-3.5 w-3.5", summary.isFetching && "animate-spin")} aria-hidden="true" />
            Refresh
          </button>
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Material type" className="inline-flex max-w-full overflow-x-auto rounded-lg border border-border bg-card">
          {TYPE_FILTERS.map((option) => (
            <button
              key={option.key}
              type="button"
              aria-pressed={typeFilter === option.key}
              onClick={() => setTypeFilter(option.key)}
              className={cn(
                "whitespace-nowrap border-r border-border px-3 py-1.5 text-[12.5px] font-semibold last:border-r-0 max-sm:min-h-11",
                typeFilter === option.key ? "bg-foreground text-background" : "text-foreground hover:bg-muted",
              )}
            >
              {option.label}
            </button>
          ))}
        </div>
        <label className="relative ml-auto flex min-w-[220px] flex-1 items-center sm:max-w-[320px]">
          <span className="sr-only">Find a reel, grade or rack</span>
          <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Find a reel, grade or rack…"
            className="h-9 w-full rounded-lg border border-border bg-card pl-8 pr-3 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40 max-sm:h-11"
          />
        </label>
      </div>
      {searching ? (
        <p className="text-[12.5px] text-muted-foreground" role="status">
          {nothingFound ? "Nothing on this page matches. " : `Showing what matches “${search.trim()}”. `}
          <Link href="/inventory/genealogy" className="font-semibold text-primary hover:underline">Look up a reel in Reel trace ›</Link>
        </p>
      ) : null}

      <nav aria-label="Quick actions" className="flex flex-wrap gap-2">
        {QUICK_ACTIONS.map((action) => (
          <Link key={action.href} href={action.href} className="inline-flex min-h-9 items-center rounded-lg border border-border bg-card px-3 text-[12.5px] font-semibold hover:border-primary/40 max-sm:min-h-11">
            {action.label}
          </Link>
        ))}
      </nav>

      <section aria-label="Stock figures" className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-6">
        <Tile
          label="Stock value"
          value={value.main}
          unit={value.unit}
          state={state}
          href={valueHref}
          info={info(
            "Everything in stock (paper, parchment, adhesive, packaging, finished goods) at its rate: a reel's or lot's own rate, else the material's rate. Stock with no rate is listed, not counted as ₹0.",
            data?.value.no_cost.count ? "/inventory/rm-costing" : valueHref || "/inventory/balances",
            data?.value.no_cost.count ? "See the items with no cost" : "See the rows",
          )}
          detail={tiles ? (
            <span title={inrExact(tiles.value.total_inr)}>
              {num(tiles.value.items_in_stock)} items
              {tiles.value.no_cost_count ? <> · <b className="text-signal-amber-ink">{num(tiles.value.no_cost_count)} {tiles.value.no_cost_count === 1 ? "has" : "have"} no cost</b></> : null}
            </span>
          ) : null}
          bar={(data?.value.by_type || []).map((row, index) => ({ value: row.value_inr, color: `hsl(var(--chart-${(index % 8) + 1}))` }))}
        />
        <Tile
          label="Paper on hand"
          value={num(tiles?.paper_on_hand.kg)}
          unit="kg"
          state={state}
          href="/inventory/balances"
          info={info("Paper reels and coils in stock (weight above 0, not scrapped or sent back), plus paper kept in bulk. Counted by the database with no cap.", "/inventory/balances")}
          detail={tiles ? <><b className="text-foreground">{num(tiles.paper_on_hand.reels)} reels</b> · {num(tiles.paper_on_hand.coils)} coils · {num(tiles.paper_on_hand.grades)} grades</> : null}
          bar={tiles ? [
            { value: tiles.usable_now.kg + tiles.usable_now.reserved_kg, color: STOCK_COLORS.usable },
            { value: tiles.qc_or_held.waiting_kg, color: STOCK_COLORS.qc },
            { value: tiles.qc_or_held.held_kg, color: STOCK_COLORS.hold },
          ] : undefined}
        />
        <Tile
          label="Usable now"
          value={num(tiles?.usable_now.kg)}
          unit="kg"
          state={state}
          href="/inventory/balances"
          info={info("Paper free to issue: unrestricted stock less what is reserved. Paper waiting for QC or on hold is left out.", "/inventory/balances")}
          detail={tiles ? <>after QC pending, holds and <b className="text-foreground">{kg(tiles.usable_now.reserved_kg)} reserved</b></> : null}
          bar={tiles ? [{ value: tiles.usable_now.kg, color: STOCK_COLORS.usable }, { value: tiles.paper_on_hand.kg - tiles.usable_now.kg, color: "hsl(var(--muted))" }] : undefined}
        />
        <Tile
          label="Waiting for QC / held"
          value={num(tiles?.qc_or_held.kg)}
          unit="kg"
          state={state}
          href="/quality/incoming"
          tone={tiles && tiles.qc_or_held.kg > 0 ? "warn" : undefined}
          info={info("Paper waiting for incoming QC, plus paper on hold (blocked, released only on a concession, or sent for rework). \"Over 2 days\" counts from when the reel was received.", "/quality/incoming", "Open incoming QC")}
          detail={tiles ? <>{num(tiles.qc_or_held.waiting_kg)} waiting · {num(tiles.qc_or_held.held_kg)} held · <b className="text-foreground">{num(tiles.qc_or_held.reels_waiting_over_2_days)} reels</b> waiting &gt; 2 days</> : null}
          bar={tiles ? [{ value: tiles.qc_or_held.waiting_kg, color: STOCK_COLORS.qc }, { value: tiles.qc_or_held.held_kg, color: STOCK_COLORS.hold }] : undefined}
        />
        <Tile
          label="Coming in · 7 days"
          value={num(tiles?.coming_in_7_days.kg)}
          unit="kg"
          state={state}
          href="/purchase/scheduler"
          info={info("Paper still open on approved or part-received POs, due in the next 7 days by its delivery schedule (else the PO's expected date). Overdue deliveries are included and named.", "/purchase/scheduler", "Open the RM inward calendar")}
          detail={tiles ? (
            <>
              {num(tiles.coming_in_7_days.dated_pos)} dated POs
              {tiles.coming_in_7_days.overdue_pos ? <> · <b className="text-signal-rose-ink">{num(tiles.coming_in_7_days.overdue_pos)} overdue</b></> : " · none overdue"}
            </>
          ) : null}
          bar={tiles ? [
            { value: tiles.coming_in_7_days.kg - tiles.coming_in_7_days.overdue_kg, color: STOCK_COLORS.received },
            { value: tiles.coming_in_7_days.overdue_kg, color: STOCK_COLORS.overdue },
          ] : undefined}
        />
        <Tile
          label="Paper cover"
          value={tiles?.paper_cover.days === null || tiles?.paper_cover.days === undefined ? "—" : num(tiles.paper_cover.days)}
          unit={tiles?.paper_cover.days === null ? undefined : "days"}
          state={state}
          href="#paper-by-grade"
          tone={tiles && tiles.paper_cover.days !== null && tiles.paper_cover.days < 10 ? "alert" : undefined}
          info={info("Usable paper ÷ the average paper issued per day over the last 30 days (reels and coils issued to the floor). Under 10 days is low.", "#paper-by-grade", "See each grade")}
          detail={tiles ? (
            tiles.paper_cover.days === null ? "no paper issued in the last 30 days" : (
              <>usable at 30-day use of <b className="text-foreground">{kg(tiles.paper_cover.use_per_day_kg)}/day</b>{tiles.paper_cover.grades_under_10_days ? <> · <b className="text-signal-rose-ink">{num(tiles.paper_cover.grades_under_10_days)} {tiles.paper_cover.grades_under_10_days === 1 ? "grade" : "grades"} under 10 days</b></> : null}</>
            )
          ) : null}
        />
      </section>
      <DataLine notes={missing} />

      {allPlants && data?.plants?.length ? (
        <StockPanel title="By plant" sub="The totals above are these plants added up." state={state}>
          <PlantTable plants={data.plants} plantName={plantName} />
        </StockPanel>
      ) : null}

      {typeFilter !== "ALL" && typeFilter !== "PAPER" ? (
        <StockPanel
          title={TYPE_FILTERS.find((option) => option.key === typeFilter)?.label || "Material"}
          sub={typeValue ? `Stock value ${inrShort(typeValue.value_inr).main}${inrShort(typeValue.value_inr).unit ? ` ${inrShort(typeValue.value_inr).unit}` : ""} · ${num(typeValue.items)} items${typeValue.no_cost_items ? ` · ${num(typeValue.no_cost_items)} with no cost` : ""}` : "Nothing of this type in stock."}
          more={{ href: "/inventory/balances", label: "All balances" }}
          state={state}
        >
          {typeLow.length ? (
            <ul className="mb-3 space-y-1 text-[12.5px]">
              {typeLow.map((row) => (
                <li key={row.item_id} className="flex flex-wrap justify-between gap-2 rounded-lg border border-signal-rose-line bg-signal-rose-soft px-3 py-1.5 text-signal-rose-ink">
                  <span className="font-semibold">{row.name} · {row.severity === "CRITICAL" ? "at or below safety stock" : "below reorder"}</span>
                  <span className="tabular-nums">{num(row.usable_qty)} of {num(row.reorder_level)} {row.unit} usable</span>
                </li>
              ))}
            </ul>
          ) : null}
          <OtherMaterials cards={otherCards} expanded />
        </StockPanel>
      ) : null}

      {showPaper ? (
        <div className="grid gap-3 xl:grid-cols-[minmax(0,1.65fr)_minmax(0,1fr)]">
          <StockPanel
            id="paper-by-grade"
            title="Paper by grade"
            sub="Each bar is one grade: usable, reserved, waiting for QC and on hold. The dark line is the reorder level; days of cover use the last 30 days of issues."
            more={{ href: "/inventory/balances", label: "All materials" }}
            state={state}
          >
            <GradeTable grades={grades} />
          </StockPanel>
          <StockPanel title="Needs attention" sub="Each line opens the list behind it." state={state}>
            <AttentionList items={attention} />
          </StockPanel>
        </div>
      ) : (
        <StockPanel title="Needs attention" sub="Each line opens the list behind it." state={state}>
          <AttentionList items={attention} />
        </StockPanel>
      )}

      {showPaper ? (
        <div className="grid gap-3 lg:grid-cols-3">
          <StockPanel title="In and out, paper" sub="Received vs issued per week, then what is due on POs this week and next." state={state}>
            {data ? <FlowChart weeks={data.flow_weeks} expected={data.expected} /> : null}
          </StockPanel>
          <StockPanel title="Stock health" sub="All paper reels and coils by state." state={state}>
            {data ? <HealthDonut health={data.health} /> : null}
          </StockPanel>
          <StockPanel title="Age of stock" sub="Days since the GRN, in kg and value." more={valueHref ? { href: valueHref, label: "Stock balances" } : undefined} state={state}>
            {data ? <AgeBars age={data.age} noCostNote={data.value.no_cost.items.some((item) => item.type === "PAPER") ? "Paper with no cost is left out of the ₹ figures." : null} /> : null}
          </StockPanel>
        </div>
      ) : null}

      {typeFilter === "ALL" ? (
        <StockPanel title="Other materials" sub="Each in its own unit; kg and pcs are never added together. Low items are marked." more={{ href: "/inventory/balances", label: "Open materials list" }} state={state}>
          <OtherMaterials cards={otherCards} />
        </StockPanel>
      ) : null}

      <StockPanel
        id="movers"
        title="Fast and slow movers"
        sub="What went out in the last 30 days against what we hold, each in its own unit: moving fast, moving slowly, not moving."
        more={{ href: "/inventory/balances", label: "Stock balances" }}
        state={state}
      >
        {data?.movers ? (
          <MoversPanel movers={data.movers} plantName={allPlants ? plantName : undefined} />
        ) : data ? (
          <p className="py-3 text-[13px] text-muted-foreground">The movers need the latest stock service; refresh after the update.</p>
        ) : null}
      </StockPanel>

      <div className="grid gap-3 xl:grid-cols-2">
        <StockPanel title="Racks" sub="How much is on each rack. Tap a rack to see what is on it." more={{ href: "/inventory/locations", label: "Locations" }} state={state}>
          <RackMap racks={racks} plantName={plantName} />
        </StockPanel>
        <StockPanel title="Latest movements" sub="The last postings in the stock book." more={{ href: "/inventory/ledger", label: "Stock book" }} state={state}>
          <MovementsTable rows={movements} today={data?.today} />
        </StockPanel>
      </div>
    </div>
  )
}
