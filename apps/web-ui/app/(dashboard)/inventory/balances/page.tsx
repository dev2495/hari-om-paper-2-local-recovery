"use client"

// Stores › Stock balances (30 Nov 2026): the per-material register where the store finds, filters and audits
// stock. One server call (GET /api/inventory/stock/balances-register) works out every row with the Stock
// overview's rules; kg and pcs are never added. Every filter lives in the URL so links, reloads and Back keep it.
// The stock book with its ?item_id= drill stays at /inventory/ledger.
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { ClipboardList, FileSpreadsheet, Lock, RotateCw, Search, X } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { useBalancesRegister, type RegisterRow } from "@/hooks/use-stock-register"
import { usePlants } from "@/hooks/use-system"
import { PartError, partErrorReason } from "@/components/reports/kpi-info"
import { StockPanel } from "@/components/inventory/stock-overview/panels"
import { num, timeIst } from "@/components/inventory/stock-overview/format"
import { exportBalances } from "@/components/inventory/balances/export"
import { ItemDrawer } from "@/components/inventory/balances/item-drawer"
import {
  SORTS,
  STATES,
  TYPE_CHIPS,
  activeFilterCount,
  readFilters,
  rowPasses,
  rowPassesExceptType,
  sortRows,
  writeFilters,
  type Filters,
  type SortKey,
} from "@/components/inventory/balances/model"
import { Segmented, SplitLegend, Toggle } from "@/components/inventory/balances/parts"
import { MovementsPanel, RackGrid } from "@/components/inventory/balances/racks-moves"
import { RegisterSkeleton, RegisterTable, SummaryStrip } from "@/components/inventory/balances/register"
import { displayPlantScope } from "@/lib/plant-scope"
import { cn } from "@/lib/utils"

export default function StockBalancesPage() {
  return (
    <Suspense fallback={<div className="skeleton h-80 rounded-xl" role="status" aria-label="Loading stock balances" />}>
      <StockBalances />
    </Suspense>
  )
}

function StockBalances() {
  const params = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const filters = useMemo(() => readFilters(params), [params])
  const { activePlant } = useAuth()
  const plants = usePlants()
  const register = useBalancesRegister({ from: filters.mfrom || undefined, to: filters.mto || undefined })
  const data = register.data
  const [exporting, setExporting] = useState(false)
  const registerRef = useRef<HTMLDivElement | null>(null)

  const setFilters = useCallback(
    (patch: Partial<Filters>, mode: "replace" | "push" = "replace") => {
      const next = writeFilters({ ...readFilters(new URLSearchParams(window.location.search)), ...patch })
      const href = next ? `${pathname}?${next}` : pathname
      if (mode === "push") router.push(href, { scroll: false })
      else router.replace(href, { scroll: false })
    },
    [pathname, router],
  )

  // Search box: typed locally, written to the URL after a short pause.
  const [search, setSearch] = useState(filters.q)
  useEffect(() => setSearch(filters.q), [filters.q])
  useEffect(() => {
    if (search === filters.q) return
    const timer = window.setTimeout(() => setFilters({ q: search }), 250)
    return () => window.clearTimeout(timer)
  }, [search, filters.q, setFilters])

  const plantName = useCallback(
    (id: string) => (plants.data || []).find((plant: any) => String(plant.id).toLowerCase() === String(id).toLowerCase())?.name || displayPlantScope(id, "Plant"),
    [plants.data],
  )
  const allPlants = data ? data.plant_scope === "ALL" : String(activePlant || "").toUpperCase() === "ALL"
  const scopeName = allPlants ? "All plants" : activePlant ? plantName(activePlant) : ""
  const today = data?.today || new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })

  const allRows = useMemo(() => data?.rows || [], [data?.rows])
  const rows = useMemo(() => sortRows(allRows.filter((row) => rowPasses(row, filters)), filters.sort, filters.dir), [allRows, filters])
  const typeCounts = useMemo(() => {
    const out: Record<string, number> = { ALL: 0 }
    for (const row of allRows) {
      if (!rowPassesExceptType(row, filters)) continue
      out.ALL += 1
      out[row.type] = (out[row.type] || 0) + 1
    }
    return out
  }, [allRows, filters])
  const hiddenZero = useMemo(() => (filters.hasStock ? allRows.filter((row) => rowPasses(row, { ...filters, hasStock: false, state: "zero" })).length : 0), [allRows, filters])
  const racks = useMemo(() => data?.racks || [], [data?.racks])
  const rackOptions = useMemo(() => [...racks].sort((a, b) => a.code.localeCompare(b.code)), [racks])
  const activeRack = racks.find((rack) => rack.location_id === filters.rack)
  const selected: RegisterRow | null = filters.item ? allRows.find((row) => row.item_id === filters.item) || null : null
  const lowCount = allRows.filter((row) => row.low).length

  const onSort = (key: SortKey) => {
    const numeric = SORTS.find((s) => s.key === key)?.numeric
    const dir = filters.sort === key ? (filters.dir === "asc" ? "desc" : "asc") : numeric ? "desc" : "asc"
    setFilters({ sort: key, dir })
  }
  const pickRack = (id: string) => {
    setFilters({ rack: id })
    if (id) registerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
  }
  const openItem = (itemId: string) => setFilters({ item: itemId }, "push")
  const clearAll = () => {
    setSearch("")
    setFilters({ q: "", type: "ALL", state: "all", rack: "", low: false, hasStock: true })
  }

  const filterWords = [
    filters.type !== "ALL" ? TYPE_CHIPS.find((c) => c.key === filters.type)?.label : null,
    filters.state !== "all" ? STATES.find((s) => s.key === filters.state)?.label : null,
    activeRack ? `rack ${activeRack.code}` : null,
    filters.low ? "low only" : null,
    filters.q.trim() ? `“${filters.q.trim()}”` : null,
    !filters.hasStock && filters.state !== "zero" ? "zero stock included" : null,
  ].filter(Boolean) as string[]

  const doExport = async () => {
    setExporting(true)
    try {
      const stamp = today.replace(/-/g, "")
      await exportBalances(rows, {
        title: `Stock balances · ${scopeName || "Plant"} · ${new Date().toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" })} IST`,
        filterLine: filterWords.length ? `Filters: ${filterWords.join(", ")}` : "All materials with stock",
        plantName,
        showPlant: allPlants,
        fileStem: `stock-balances-${(scopeName || "plant").toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${stamp}`,
      })
    } finally {
      setExporting(false)
    }
  }

  const stateOptions = STATES.map((s) => ({ key: s.key, label: s.label }))
  const nActive = activeFilterCount(filters)

  return (
    <div className="space-y-3.5" data-testid="stock-balances-page">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0">
          <p className="text-[12px] text-muted-foreground">
            Stores › <Link href="/inventory" className="hover:underline">Stock</Link> › <b className="text-foreground">Stock balances</b>
            {scopeName ? ` · ${scopeName}` : ""}
          </p>
          <h1 className="text-[24px] font-semibold tracking-tight">Stock balances</h1>
          <p className="max-w-3xl text-[13px] text-muted-foreground">Every material with what is usable, reserved, waiting for QC or on hold, each in its own unit. Tap a row for its reels, lots and movements.</p>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2 text-[12.5px] text-muted-foreground">
          {data?.calculated_at ? <span>Updated {timeIst(data.calculated_at)}</span> : register.isLoading ? <span>Loading…</span> : null}
          <button type="button" onClick={() => void register.refetch()} disabled={register.isFetching} aria-label="Refresh the stock balances" className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] max-sm:min-h-11">
            <RotateCw className={cn("h-3.5 w-3.5", register.isFetching && "animate-spin")} aria-hidden="true" />
            Refresh
          </button>
          <button type="button" onClick={() => void doExport()} disabled={!rows.length || exporting} className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] max-sm:min-h-11" title="Excel of the rows shown, with the filters applied">
            <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
            {exporting ? "Exporting…" : "Export Excel"}
          </button>
          <Link href="/inventory/stock-control?tab=counts" className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] max-sm:min-h-11">
            <ClipboardList className="h-3.5 w-3.5" aria-hidden="true" />
            Start a count
          </Link>
          <Link href="/inventory/stock-control?tab=book" className="erp-btn-primary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-3 text-[12.5px] max-sm:min-h-11">
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            Stock close
          </Link>
        </div>
      </header>

      {register.isError && !data ? (
        <div className="rounded-xl border border-signal-rose-line bg-signal-rose-soft px-4 py-3">
          <PartError reason={partErrorReason(register.error)} onRetry={() => void register.refetch()} />
        </div>
      ) : null}

      <SummaryStrip types={data?.types || []} active={filters.type} onPick={(type) => setFilters({ type })} loading={register.isLoading} />

      <section aria-label="Filters" className="z-20 sm:sticky sm:top-0 space-y-2 rounded-xl border border-border bg-card/95 p-2.5 shadow-sm backdrop-blur">
        <div className="flex flex-wrap items-center gap-2">
          <label className="relative flex min-w-[220px] flex-1 items-center sm:max-w-[360px]">
            <span className="sr-only">Find a material, grade, reel or lot</span>
            <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            <input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Code, name, grade, GSM, AIT reel or lot no…"
              className="h-9 w-full rounded-lg border border-border bg-card pl-8 pr-3 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40 max-sm:h-11"
            />
          </label>
          <Segmented
            label="Material type"
            value={filters.type}
            options={TYPE_CHIPS.filter((chip) => chip.key === "ALL" || typeCounts[chip.key] || filters.type === chip.key).map((chip) => ({ key: chip.key, label: chip.label, count: typeCounts[chip.key] || 0 }))}
            onChange={(type) => setFilters({ type })}
          />
          <Segmented label="Layout" value={filters.flat ? "flat" : "group"} options={[{ key: "group", label: "Group by type" }, { key: "flat", label: "Flat list" }]} onChange={(key) => setFilters({ flat: key === "flat" })} className="ml-auto max-sm:hidden" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
            <span className="sr-only sm:not-sr-only">State</span>
            <select
              aria-label="Stock state"
              value={filters.state}
              onChange={(event) => {
                const state = event.target.value as Filters["state"]
                setFilters({ state, hasStock: state === "zero" ? false : filters.hasStock || filters.state === "zero" })
              }}
              className="h-9 rounded-lg border border-border bg-card px-2 text-[13px] font-semibold text-foreground max-sm:h-11"
            >
              {stateOptions.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
            <span className="sr-only sm:not-sr-only">Rack</span>
            <select aria-label="Rack" value={filters.rack} onChange={(event) => setFilters({ rack: event.target.value })} className="h-9 max-w-[220px] rounded-lg border border-border bg-card px-2 text-[13px] font-semibold text-foreground max-sm:h-11">
              <option value="">All racks</option>
              {rackOptions.map((rack) => (
                <option key={rack.location_id} value={rack.location_id}>
                  {rack.code}{rack.name ? ` · ${rack.name}` : ""}{allPlants ? ` · ${plantName(rack.plant_id)}` : ""}
                </option>
              ))}
            </select>
          </label>
          <Toggle label={`Low only${lowCount ? ` (${num(lowCount)})` : ""}`} checked={filters.low} onChange={(low) => setFilters({ low })} hint="Usable below the reorder level from the stock-alert rules or the material master" />
          <Toggle label="Has stock" checked={filters.hasStock} onChange={(hasStock) => setFilters({ hasStock, state: hasStock && filters.state === "zero" ? "all" : filters.state })} hint="Hide materials with nothing in stock" />
          <label className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
            <span className="sr-only sm:not-sr-only">Sort</span>
            <select aria-label="Sort by" value={filters.sort} onChange={(event) => onSort(event.target.value as SortKey)} className="h-9 rounded-lg border border-border bg-card px-2 text-[13px] font-semibold text-foreground max-sm:h-11">
              {SORTS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
            </select>
          </label>
          <button
            type="button"
            onClick={() => setFilters({ dir: filters.dir === "asc" ? "desc" : "asc" })}
            className="inline-flex min-h-9 items-center rounded-lg border border-border bg-card px-2.5 text-[12.5px] font-semibold hover:bg-muted max-sm:min-h-11"
            aria-label={filters.dir === "asc" ? "Sorted low to high, switch to high to low" : "Sorted high to low, switch to low to high"}
          >
            {filters.dir === "asc" ? "Low → high" : "High → low"}
          </button>
          {nActive ? (
            <button type="button" onClick={clearAll} className="ml-auto inline-flex min-h-9 items-center gap-1 rounded-lg px-2.5 text-[12.5px] font-semibold text-primary hover:bg-primary/10 max-sm:min-h-11">
              <X className="h-3.5 w-3.5" aria-hidden="true" /> Clear all ({num(nActive)})
            </button>
          ) : null}
        </div>
      </section>

      <div ref={registerRef} className="scroll-mt-28">
        <StockPanel
          title="Register"
          sub={
            data
              ? `${num(rows.length)} of ${num(allRows.length)} materials${filterWords.length ? ` · ${filterWords.join(" · ")}` : ""}${hiddenZero && !filters.q ? ` · ${num(hiddenZero)} with no stock hidden` : ""}`
              : undefined
          }
          state={{ loading: false, error: null, retry: () => void register.refetch() }}
        >
          <SplitLegend className="mb-2.5" />
          {register.isLoading ? (
            <RegisterSkeleton />
          ) : register.isError && !data ? (
            <PartError reason={partErrorReason(register.error)} onRetry={() => void register.refetch()} />
          ) : !rows.length ? (
            <div className="rounded-xl border border-dashed border-border px-4 py-10 text-center">
              <p className="text-[14px] font-semibold">{allRows.length ? "No material matches these filters" : "No materials yet"}</p>
              <p className="mt-1 text-[13px] text-muted-foreground">
                {allRows.length
                  ? hiddenZero && filters.hasStock
                    ? `${num(hiddenZero)} matching ${hiddenZero === 1 ? "material has" : "materials have"} no stock. Turn off “Has stock” to see them.`
                    : "Try another type, state or rack, or clear the filters."
                  : "Add materials in Masters, then receive goods to see stock here."}
              </p>
              {nActive ? <button type="button" onClick={clearAll} className="erp-btn-secondary mt-3 inline-flex min-h-9 items-center rounded-lg px-3 text-[12.5px] max-sm:min-h-11">Clear all filters</button> : null}
            </div>
          ) : (
            <RegisterTable
              rows={rows}
              grouped={!filters.flat}
              sort={{ key: filters.sort, dir: filters.dir }}
              onSort={onSort}
              onOpen={(row) => openItem(row.item_id)}
              selectedId={filters.item}
              showPlant={allPlants}
              plantName={plantName}
              today={today}
            />
          )}
        </StockPanel>
      </div>

      <StockPanel
        title="Location-wise"
        sub="What is on each rack. Tap a rack to filter the register to it."
        more={{ href: "/inventory/locations", label: "Locations" }}
        state={{ loading: register.isLoading, error: register.isError && !data ? partErrorReason(register.error) : null, retry: () => void register.refetch() }}
      >
        <RackGrid racks={racks} active={filters.rack} onPick={pickRack} plantName={plantName} showPlant={allPlants} />
      </StockPanel>

      <StockPanel
        title="Recent transactions"
        sub="Receipts, issues, returns, moves, corrections and dispatch, signed in each material's unit."
        more={{ href: "/inventory/ledger", label: "Stock book" }}
        state={{ loading: register.isLoading, error: register.isError && !data ? partErrorReason(register.error) : null, retry: () => void register.refetch() }}
      >
        {data ? (
          <MovementsPanel
            moves={data.movements}
            window={data.movements_window}
            filters={filters}
            setFilters={(patch) => setFilters(patch)}
            today={today}
            showPlant={allPlants}
            plantName={plantName}
            onOpenItem={openItem}
            fetching={register.isFetching}
          />
        ) : null}
      </StockPanel>

      <ItemDrawer row={selected} open={Boolean(selected)} onClose={() => setFilters({ item: "" })} plantName={plantName} showPlant={allPlants} today={today} />
    </div>
  )
}
