"use client"

/**
 * Transport › Trips (R3, 29 Nov 2026), the transport desk. Open trips are cards, each with its close form
 * (closing km and expenses); closed trips are a table with cost, ₹/kg and flags, and a drawer with history.
 * A challan sealed on a company vehicle joins its open trip; New trip covers runs without a challan.
 */
import { useRouter, useSearchParams } from "next/navigation"
import { Plus } from "lucide-react"
import { Suspense, useEffect, useMemo, useState } from "react"

import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { NewTripSheet, OpenTripCard, TripDrawer } from "@/components/transport/trip-parts"
import { ExpensesToAddPanel, GateSightingsPanel, UnlinkedChallansPanel } from "@/components/transport/unlinked-challans"
import { CountTile, FlagChips, ModeChip, Notice, TripStatusChip, apiError, inputClass, primaryButton, secondaryButton, useTransportAccess } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { Segmented } from "@/components/workspace/segmented"
import { useDrivers, useTrips, useVehicles } from "@/hooks/use-transport"
import type { TransportMode, Trip, TripFilters, TripPurpose } from "@/lib/api-transport"
import { MODE_LABEL, PURPOSE_LABEL, TRANSPORT_ROLES, age, count, day, kg, km, money, monthStart, perKg, thisMonth, todayIst } from "@/lib/transport-format"

type Status = "OPEN" | "CLOSED" | "ALL"
type Quick = "" | "awaiting" | "over24"

function useDebounced<T>(value: T, ms = 300) {
  const [current, setCurrent] = useState(value)
  useEffect(() => { const timer = window.setTimeout(() => setCurrent(value), ms); return () => window.clearTimeout(timer) }, [value, ms])
  return current
}

function TripsDesk() {
  const router = useRouter()
  const params = useSearchParams()
  const access = useTransportAccess()
  const [status, setStatus] = useState<Status>((["OPEN", "CLOSED", "ALL"].includes(params?.get("status") || "") ? params?.get("status") : "OPEN") as Status)
  const [quick, setQuick] = useState<Quick>("")
  const [search, setSearch] = useState("")
  const [vehicleId, setVehicleId] = useState(params?.get("vehicle") || "")
  const [mode, setMode] = useState<TransportMode | "">("")
  const [purpose, setPurpose] = useState<TripPurpose | "">("")
  const [from, setFrom] = useState("")
  const [to, setTo] = useState("")
  const [openTrip, setOpenTrip] = useState<string | null>(params?.get("trip") || null)
  const [creating, setCreating] = useState(false)
  const [closedNotice, setClosedNotice] = useState<Trip | null>(null)
  const q = useDebounced(search.trim())

  const filters: TripFilters = { status, vehicle_id: vehicleId || undefined, mode: mode || undefined, purpose: purpose || undefined, from: from || undefined, to: to || undefined, q: q || undefined, awaiting_km: quick === "awaiting" ? true : undefined }
  const trips = useTrips(filters)
  const month = thisMonth()
  const openAll = useTrips({ status: "OPEN" })
  const awaiting = useTrips({ status: "OPEN", awaiting_km: true })
  const closedMonth = useTrips({ status: "CLOSED", from: monthStart(month), to: todayIst() })
  const vehicles = useVehicles()
  const drivers = useDrivers()
  const driverMap = useMemo(() => new Map((drivers.data?.items || []).map((row) => [row.id, row])), [drivers.data])
  const isOver24 = (trip: Trip) => trip.status === "OPEN" && (trip.flags.includes("AWAITING_KM_24H") || age(trip.opened_at).hours >= 24)
  const over24 = (openAll.data?.items || []).filter(isOver24).length

  const items = useMemo(() => (trips.data?.items || []).filter((trip) => quick !== "over24" || isOver24(trip)), [trips.data, quick]) // eslint-disable-line react-hooks/exhaustive-deps
  const openItems = items.filter((trip) => trip.status === "OPEN")
  const doneItems = items.filter((trip) => trip.status !== "OPEN")
  const setTrip = (id: string | null) => {
    setOpenTrip(id)
    const next = new URLSearchParams(params?.toString() || "")
    if (id) next.set("trip", id); else next.delete("trip")
    router.replace(`/transport/trips${next.toString() ? `?${next}` : ""}`, { scroll: false })
  }
  const clearAll = () => { setSearch(""); setVehicleId(""); setMode(""); setPurpose(""); setFrom(""); setTo(""); setQuick("") }
  const canClose = access.can("trips") && !access.allPlants

  const columns: Array<TableColumn<Trip>> = [
    // The date rides under the trip no. and the mode under the vehicle, so cost, ₹/kg and flags fit 1366 px.
    { key: "no", label: "Trip", value: (row) => `${row.trip_date} ${row.trip_no}`, render: (row) => <span className="whitespace-nowrap font-semibold text-foreground">{row.trip_no}<span className="block text-[12px] font-normal text-muted-foreground">{day(row.trip_date)}</span></span> },
    { key: "vehicle", label: "Vehicle", value: (row) => `${row.vehicle_no || ""} ${MODE_LABEL[row.mode]}`, render: (row) => <span className="inline-flex flex-col items-start gap-1 whitespace-nowrap"><span className="font-medium">{row.vehicle_no || "—"}</span><ModeChip mode={row.mode} />{row.purpose !== "DELIVERY" ? <span className="text-[12px] text-muted-foreground">{PURPOSE_LABEL[row.purpose]}</span> : null}</span> },
    { key: "who", label: "Driver / Transporter", value: (row) => (row.mode === "TRANSPORTER" ? row.transporter_name : row.driver_name) || "", render: (row) => (row.mode === "TRANSPORTER" ? row.transporter_name : row.driver_name) || "—" },
    { key: "customers", label: "Customers", value: (row) => row.challans.map((c) => c.customer_name).join(", "), render: (row) => row.challans.length ? <span>{row.challans.map((c) => c.customer_name || c.dispatch_ref).join(", ")}<span className="block text-[12px] text-muted-foreground">{row.challans.length} challan{row.challans.length === 1 ? "" : "s"}</span></span> : <span className="text-muted-foreground">No challan</span> },
    { key: "kg", label: "Kg", align: "right", value: (row) => row.total_kg, render: (row) => kg(row.total_kg) },
    { key: "km", label: "Km", align: "right", value: (row) => row.actual_km, render: (row) => <span className="whitespace-nowrap">{km(row.actual_km)}{row.route_km != null ? <span className="block text-[12px] text-muted-foreground">route {km(row.route_km)}</span> : null}</span> },
    { key: "cost", label: "Cost", align: "right", value: (row) => row.cost?.running ?? (row.mode === "TRANSPORTER" ? row.freight_amount : null), render: (row) => <span className="whitespace-nowrap">{money(row.cost?.running)}</span> },
    { key: "perkg", label: "₹/kg", align: "right", value: (row) => row.cost?.per_kg_running, render: (row) => <span className="whitespace-nowrap">{perKg(row.cost?.per_kg_running)}</span> },
    { key: "flags", label: "Flags", className: "min-w-[96px] max-w-[150px]", value: (row) => [row.status === "VOID" ? "Void" : "", ...row.flags].join(" "), render: (row) => <span className="inline-flex flex-wrap gap-1">{row.status !== "CLOSED" ? <TripStatusChip status={row.status} /> : null}<FlagChips flags={row.flags} /></span> },
  ]
  const live = doneItems.filter((row) => row.status === "CLOSED")
  const totals = {
    kg: kg(live.reduce((sum, row) => sum + Number(row.total_kg || 0), 0)),
    km: km(live.reduce((sum, row) => sum + Number(row.actual_km || 0), 0)),
    cost: money(live.reduce((sum, row) => sum + Number(row.cost?.running || 0), 0)),
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Trips" description="A challan sealed on a company vehicle joins its open trip. When the vehicle is back, type the closing km and the expenses to close the trip."
        actions={canClose ? <button type="button" className={primaryButton} onClick={() => setCreating(true)} data-testid="trip-new"><Plus className="h-4 w-4" aria-hidden="true" />New trip</button> : null} />

      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4" role="group" aria-label="Trip counts">
        <CountTile title="Open" value={openAll.data ? count(openAll.data.total) : "…"} note="vehicles out" active={status === "OPEN" && !quick} onClick={() => { setStatus("OPEN"); setQuick("") }} testId="trips-count-open" />
        <CountTile title="Awaiting km" value={awaiting.data ? count(awaiting.data.total) : "…"} note="company trips with no closing km yet" active={quick === "awaiting"} onClick={() => { setStatus("OPEN"); setQuick(quick === "awaiting" ? "" : "awaiting") }} testId="trips-count-awaiting" />
        <CountTile title="Over 24 h" value={openAll.data ? count(over24) : "…"} note="open more than a day" alert active={quick === "over24"} onClick={() => { setStatus("OPEN"); setQuick(quick === "over24" ? "" : "over24") }} testId="trips-count-over24" />
        <CountTile title="Closed this month" value={closedMonth.data ? count(closedMonth.data.total) : "…"} note={`from 1 ${day(monthStart(month)).split(" ").slice(1).join(" ")}`} active={status === "CLOSED" && from === monthStart(month)} onClick={() => { setStatus("CLOSED"); setQuick(""); setFrom(monthStart(month)); setTo("") }} testId="trips-count-closed" />
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
        <div className="min-w-[200px] flex-[2] space-y-1">
          <label htmlFor="trips-search" className="text-[12.5px] font-semibold text-muted-foreground">Search</label>
          <input id="trips-search" type="search" className={inputClass} placeholder="Trip no., vehicle, driver, customer, challan" value={search} onChange={(event) => setSearch(event.target.value)} autoComplete="off" />
        </div>
        <div className="space-y-1">
          <span className="block text-[12.5px] font-semibold text-muted-foreground">Status</span>
          <Segmented<Status> kind="choice" label="Trip status" value={status} onChange={(value) => { setStatus(value); setQuick("") }} options={[{ value: "OPEN", label: "Open" }, { value: "CLOSED", label: "Closed" }, { value: "ALL", label: "All" }]} />
        </div>
        <div className="min-w-[150px] flex-1 space-y-1">
          <label htmlFor="trips-vehicle" className="text-[12.5px] font-semibold text-muted-foreground">Vehicle</label>
          <select id="trips-vehicle" className={inputClass} value={vehicleId} onChange={(event) => setVehicleId(event.target.value)}>
            <option value="">All vehicles</option>
            {(vehicles.data?.items || []).filter((row) => row.vehicle_type !== "FORKLIFT").map((row) => <option key={row.id} value={row.id}>{row.vehicle_no}</option>)}
          </select>
        </div>
        <div className="min-w-[140px] flex-1 space-y-1">
          <label htmlFor="trips-mode" className="text-[12.5px] font-semibold text-muted-foreground">Mode</label>
          <select id="trips-mode" className={inputClass} value={mode} onChange={(event) => setMode(event.target.value as TransportMode | "")}>
            <option value="">Any mode</option>
            {(Object.keys(MODE_LABEL) as TransportMode[]).map((value) => <option key={value} value={value}>{MODE_LABEL[value]}</option>)}
          </select>
        </div>
        <div className="min-w-[130px] flex-1 space-y-1">
          <label htmlFor="trips-purpose" className="text-[12.5px] font-semibold text-muted-foreground">Purpose</label>
          <select id="trips-purpose" className={inputClass} value={purpose} onChange={(event) => setPurpose(event.target.value as TripPurpose | "")}>
            <option value="">Any purpose</option>
            {(Object.keys(PURPOSE_LABEL) as TripPurpose[]).map((value) => <option key={value} value={value}>{PURPOSE_LABEL[value]}</option>)}
          </select>
        </div>
        <div className="w-[calc(50%-0.375rem)] space-y-1 sm:w-[150px] sm:flex-none">
          <label htmlFor="trips-from" className="text-[12.5px] font-semibold text-muted-foreground">From</label>
          <input id="trips-from" type="date" className={inputClass} value={from} max={to || undefined} onChange={(event) => setFrom(event.target.value)} />
        </div>
        <div className="w-[calc(50%-0.375rem)] space-y-1 sm:w-[150px] sm:flex-none">
          <label htmlFor="trips-to" className="text-[12.5px] font-semibold text-muted-foreground">To</label>
          <input id="trips-to" type="date" className={inputClass} value={to} min={from || undefined} onChange={(event) => setTo(event.target.value)} />
        </div>
        <button type="button" className={secondaryButton} onClick={clearAll}>Clear</button>
        <p role="status" aria-live="polite" className="w-full text-[12.5px] text-muted-foreground" data-testid="trips-count">
          {trips.data ? `${count(items.length)} trip${items.length === 1 ? "" : "s"}${trips.isFetching ? " · refreshing…" : ""}` : ""}
          {access.allPlants ? " · All plants is view-only: pick one plant to close trips." : ""}
        </p>
      </div>

      <UnlinkedChallansPanel canLink={canClose} />
      <GateSightingsPanel />
      <ExpensesToAddPanel canEdit={canClose} onOpen={setTrip} />

      {closedNotice ? (
        <Notice tone="ok" onClose={() => setClosedNotice(null)} testId="trip-closed">
          <span className="font-semibold">{closedNotice.trip_no} closed</span> · {closedNotice.vehicle_no} · {km(closedNotice.actual_km)}{closedNotice.cost ? ` · ${money(closedNotice.cost.running)} · ${perKg(closedNotice.cost.per_kg_running)}` : ""}.{" "}
          <button type="button" className="font-semibold underline" onClick={() => setTrip(closedNotice.id)}>Open it</button>
        </Notice>
      ) : null}
      {trips.isLoading ? <LoadingState label="Loading trips…" /> : trips.isError ? <ErrorState title="The trips did not load" message={apiError(trips.error)} onRetry={() => trips.refetch()} /> : !items.length ? (
        <EmptyQueryState title={status === "OPEN" ? "No open trip" : "No trip matches"} message={status === "OPEN" ? "Every vehicle is back and closed. A challan sealed on a company vehicle opens the next trip." : "Change the filters or the dates."} />
      ) : (
        <>
          {openItems.length ? (
            <section className="space-y-3" aria-label="Open trips">
              {status === "ALL" ? <h2 className="text-[14px] font-semibold">Open ({openItems.length})</h2> : null}
              {openItems.map((trip) => <OpenTripCard key={trip.id} trip={trip} drivers={driverMap} canClose={canClose} onOpen={() => setTrip(trip.id)} onClosed={setClosedNotice} />)}
            </section>
          ) : null}
          {doneItems.length ? (
            <section className="space-y-2" aria-label="Closed trips">
              {status === "ALL" ? <h2 className="text-[14px] font-semibold">Closed and void ({doneItems.length})</h2> : null}
              <DataTable rows={doneItems} columns={columns} rowKey={(row) => row.id} onRowClick={(row) => setTrip(row.id)} rowLabel={(row) => `Open trip ${row.trip_no}`}
                totals={totals} testId="closed-trips" caption="Closed trips" dense
                cardTitle={(row) => <span className="flex items-center justify-between gap-2"><span>{row.trip_no} · {row.vehicle_no}</span><span className="text-[13px] tabular-nums">{money(row.cost?.running)}</span></span>} />
            </section>
          ) : null}
        </>
      )}

      <TripDrawer tripId={openTrip} onClose={() => setTrip(null)} drivers={driverMap} />
      <NewTripSheet open={creating} onOpenChange={setCreating} onCreated={(trip) => { setStatus("OPEN"); setTrip(trip.id) }} />
    </div>
  )
}

export default function TripsPage() {
  return (
    <RoleGate allow={[...TRANSPORT_ROLES.trips]}>
      <Suspense fallback={<LoadingState label="Loading trips…" />}><TripsDesk /></Suspense>
    </RoleGate>
  )
}
