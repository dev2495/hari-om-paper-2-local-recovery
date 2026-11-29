"use client"

/**
 * Masters › Transport (R3, 29 Nov 2026): Vehicles · Drivers · Transporters · Fuel stations.
 * Plant head and the Transport desk add and edit; a record is disabled, never deleted.
 */
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { Building2, Fuel, Pencil, Plus, Truck, UserRound } from "lucide-react"
import { Suspense, useMemo, useState } from "react"

import { MastersNav } from "@/components/master/masters-nav"
import { Chip } from "@/components/inventory/stock-ui"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { DriverFormSheet, StationFormSheet, TransporterFormSheet, VehicleFormSheet } from "@/components/transport/master-forms"
import { inputClass, primaryButton, useTransportAccess } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { Segmented } from "@/components/workspace/segmented"
import { useDrivers, useFuelStations, useTransporters, useVehicles } from "@/hooks/use-transport"
import type { Driver, FuelStation, Transporter, Vehicle } from "@/lib/api-transport"
import { apiError } from "@/components/transport/transport-ui"
import { FUEL_LABEL, VEHICLE_TYPE_LABEL, count, docState, day, fuelUnitFor, kg, km, money } from "@/lib/transport-format"

type Tab = "vehicles" | "drivers" | "transporters" | "stations"
type ActiveFilter = "active" | "disabled" | "all"
const TABS: Array<{ value: Tab; label: string; icon: any }> = [
  { value: "vehicles", label: "Vehicles", icon: Truck },
  { value: "drivers", label: "Drivers", icon: UserRound },
  { value: "transporters", label: "Transporters", icon: Building2 },
  { value: "stations", label: "Fuel stations", icon: Fuel },
]

const StatusChip = ({ active }: { active: boolean }) => <Chip tone={active ? "emerald" : "slate"}>{active ? "Active" : "Disabled"}</Chip>

function EditButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" aria-label={label} title={label} onClick={(event) => { event.stopPropagation(); onClick() }}
      className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-border px-2.5 text-[12.5px] font-semibold hover:bg-muted sm:min-h-8">
      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />Edit
    </button>
  )
}

/** The worst document state of a vehicle, in words. */
function documentsBadge(vehicle: Vehicle) {
  if (!vehicle.documents?.length) return <span className="text-muted-foreground">None entered</span>
  const states = vehicle.documents.map((doc) => ({ doc, state: docState(doc.valid_till) }))
  const expired = states.filter((row) => row.state.tone === "rose")
  const soon = states.filter((row) => row.state.tone === "amber")
  if (expired.length) return <Chip tone="rose">{expired.length} expired</Chip>
  if (soon.length) return <Chip tone="amber">{soon.length} due in 15 days</Chip>
  return <Chip tone="emerald">{vehicle.documents.length} valid</Chip>
}

function serviceText(vehicle: Vehicle) {
  const next = vehicle.next_service
  if (!next) return <span className="text-muted-foreground">No interval</span>
  const parts = [next.due_km != null ? `at ${km(next.due_km)}` : "", next.due_date ? `by ${day(next.due_date)}` : ""].filter(Boolean).join(" or ")
  return next.overdue ? <Chip tone="rose">Due now {parts}</Chip> : <span>{parts || "—"}</span>
}

function TransportMastersPage() {
  const router = useRouter()
  const pathname = usePathname() || "/masters/transport"
  const params = useSearchParams()
  const tab = (TABS.some((row) => row.value === params?.get("tab")) ? params?.get("tab") : "vehicles") as Tab
  const setTab = (next: Tab) => router.replace(`${pathname}?tab=${next}`, { scroll: false })
  const access = useTransportAccess()
  const canEdit = access.can("masters") && !access.allPlants
  const [active, setActive] = useState<ActiveFilter>("active")
  const [search, setSearch] = useState("")
  const [editing, setEditing] = useState<{ tab: Tab; row: any | null } | null>(null)

  const vehicles = useVehicles()
  const drivers = useDrivers()
  const transporters = useTransporters()
  const stations = useFuelStations()
  const query = tab === "vehicles" ? vehicles : tab === "drivers" ? drivers : tab === "transporters" ? transporters : stations
  const all: any[] = useMemo(() => query.data?.items || [], [query.data])
  const needle = search.trim().toLowerCase()
  const rows = useMemo(() => all.filter((row) => (active === "all" || (active === "active") === Boolean(row.active))
    && (!needle || JSON.stringify([row.vehicle_no, row.name, row.phone, row.make, row.model, row.licence_no, row.contact_person, row.gstin]).toLowerCase().includes(needle))), [all, active, needle])
  const counts = { active: all.filter((row) => row.active).length, disabled: all.filter((row) => !row.active).length }
  const driversById = useMemo(() => new Map((drivers.data?.items || []).map((row) => [row.id, row])), [drivers.data])

  const vehicleColumns: Array<TableColumn<Vehicle>> = [
    // Type and fuel ride under the number, capacity under make and size, so every column fits 1366 px.
    { key: "no", label: "Vehicle no.", value: (row) => `${row.vehicle_no} ${VEHICLE_TYPE_LABEL[row.vehicle_type] || ""} ${FUEL_LABEL[row.fuel_type] || ""}`, render: (row) => (
      <span className="block whitespace-nowrap">
        <Link href={`/masters/transport/vehicles/${row.id}`} onClick={(event) => event.stopPropagation()} className="inline-flex min-h-11 items-center font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-0">{row.vehicle_no}</Link>
        <span className="block text-[12px] text-muted-foreground">{VEHICLE_TYPE_LABEL[row.vehicle_type] || row.vehicle_type} · {FUEL_LABEL[row.fuel_type] || row.fuel_type}{fuelUnitFor(row.fuel_type) ? ` (${fuelUnitFor(row.fuel_type)})` : ""}</span>
      </span>
    ) },
    { key: "what", label: "Make · size", value: (row) => [row.make, row.model, row.body_size].filter(Boolean).join(" "), render: (row) => (
      <span>{[[row.make, row.model].filter(Boolean).join(" "), row.body_size].filter(Boolean).join(" · ") || "—"}{row.capacity_kg != null ? <span className="block text-[12px] text-muted-foreground">{kg(row.capacity_kg)} capacity</span> : null}</span>
    ) },
    { key: "driver", label: "Default driver", value: (row) => row.default_driver_name || driversById.get(row.default_driver_id || "")?.name || "", render: (row) => row.default_driver_name || driversById.get(row.default_driver_id || "")?.name || "—" },
    { key: "odo", label: "Last odometer", align: "right", value: (row) => row.last_odometer_km ?? row.opening_odometer_km, render: (row) => km(row.last_odometer_km ?? row.opening_odometer_km) },
    { key: "trip", label: "Open trip", value: (row) => row.open_trip?.trip_no || "", render: (row) => row.open_trip ? <Chip tone="amber">{row.open_trip.trip_no}</Chip> : <span className="text-muted-foreground">None</span> },
    { key: "svc", label: "Next service", value: (row) => row.next_service?.due_km ?? "", render: serviceText },
    { key: "docs", label: "Documents", value: (row) => (row.documents || []).map((doc) => docState(doc.valid_till).text).join(" "), render: documentsBadge },
    { key: "status", label: "Status", value: (row) => (row.active ? "Active" : "Disabled"), render: (row) => <StatusChip active={row.active} /> },
    ...(canEdit ? [{ key: "edit", label: "Edit", plain: true, render: (row: Vehicle) => <EditButton label={`Edit ${row.vehicle_no}`} onClick={() => setEditing({ tab: "vehicles", row })} /> }] : []),
  ]
  const driverColumns: Array<TableColumn<Driver>> = [
    { key: "name", label: "Name", value: (row) => row.name, render: (row) => <span className="font-semibold">{row.name}</span> },
    { key: "phone", label: "Phone", value: (row) => row.phone || "", render: (row) => row.phone ? <a href={`tel:${row.phone}`} onClick={(event) => event.stopPropagation()} className="underline underline-offset-2">{row.phone}</a> : "—" },
    { key: "licence", label: "Licence no.", value: (row) => row.licence_no || "", render: (row) => <span className="font-mono text-[12.5px]">{row.licence_no || "—"}</span> },
    { key: "till", label: "Licence valid till", value: (row) => row.licence_valid_till || "", render: (row) => { const state = docState(row.licence_valid_till); return <Chip tone={state.tone}>{state.text}</Chip> } },
    { key: "code", label: "Employee code", value: (row) => row.employee_code || "", render: (row) => row.employee_code || "—" },
    { key: "inc", label: "Default incentive", align: "right", value: (row) => row.default_incentive, render: (row) => money(row.default_incentive) },
    { key: "status", label: "Status", value: (row) => (row.active ? "Active" : "Disabled"), render: (row) => <StatusChip active={row.active} /> },
    ...(canEdit ? [{ key: "edit", label: "Edit", plain: true, render: (row: Driver) => <EditButton label={`Edit ${row.name}`} onClick={() => setEditing({ tab: "drivers", row })} /> }] : []),
  ]
  const transporterColumns: Array<TableColumn<Transporter>> = [
    { key: "name", label: "Name", value: (row) => row.name, render: (row) => <span className="font-semibold">{row.name}</span> },
    { key: "phone", label: "Phone", value: (row) => row.phone || "", render: (row) => row.phone || "—" },
    { key: "contact", label: "Contact person", value: (row) => row.contact_person || "", render: (row) => row.contact_person || "—" },
    { key: "gstin", label: "GSTIN", value: (row) => row.gstin || "", render: (row) => <span className="font-mono text-[12.5px]">{row.gstin || "—"}</span> },
    { key: "rate", label: "Usual rate", value: (row) => row.usual_rate_note || "", render: (row) => row.usual_rate_note || "—" },
    { key: "status", label: "Status", value: (row) => (row.active ? "Active" : "Disabled"), render: (row) => <StatusChip active={row.active} /> },
    ...(canEdit ? [{ key: "edit", label: "Edit", plain: true, render: (row: Transporter) => <EditButton label={`Edit ${row.name}`} onClick={() => setEditing({ tab: "transporters", row })} /> }] : []),
  ]
  const stationColumns: Array<TableColumn<FuelStation>> = [
    { key: "name", label: "Name", value: (row) => row.name, render: (row) => <span className="font-semibold">{row.name}</span> },
    { key: "acct", label: "Credit account", value: (row) => (row.has_account ? "Yes" : "No"), render: (row) => (row.has_account ? "Yes" : "No") },
    { key: "open", label: "Opening balance", align: "right", value: (row) => (row.has_account ? row.opening_balance : null), render: (row) => (row.has_account ? money(row.opening_balance) : "—") },
    { key: "bal", label: "We owe now", align: "right", value: (row) => (row.has_account ? row.balance : null), render: (row) => (row.has_account ? money(row.balance) : "—") },
    { key: "status", label: "Status", value: (row) => (row.active ? "Active" : "Disabled"), render: (row) => <StatusChip active={row.active} /> },
    ...(canEdit ? [{ key: "edit", label: "Edit", plain: true, render: (row: FuelStation) => <EditButton label={`Edit ${row.name}`} onClick={() => setEditing({ tab: "stations", row })} /> }] : []),
  ]
  const addLabel = tab === "vehicles" ? "Add vehicle" : tab === "drivers" ? "Add driver" : tab === "transporters" ? "Add transporter" : "Add fuel station"
  const what = TABS.find((row) => row.value === tab)?.label.toLowerCase() || ""

  return (
    <div className="space-y-4">
      {access.roles.some((role) => role === "Owner" || role === "Admin") ? <MastersNav /> : null}
      <PageHeader title="Transport masters" description="Vehicles, drivers, transporters and fuel stations used on the challan, in trips, fuel and maintenance."
        actions={canEdit ? <button type="button" className={primaryButton} onClick={() => setEditing({ tab, row: null })} data-testid="transport-master-add"><Plus className="h-4 w-4" aria-hidden="true" />{addLabel}</button> : null} />
      <Segmented<Tab> label="Transport masters" value={tab} onChange={(next) => { setTab(next); setSearch("") }} options={TABS.map((row) => ({ value: row.value, label: row.label, icon: row.icon }))} testId="transport-master-tabs" />
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
        <div className="min-w-[220px] flex-1 space-y-1">
          <label htmlFor="transport-master-search" className="text-[12.5px] font-semibold text-muted-foreground">Search</label>
          <input id="transport-master-search" type="search" className={inputClass} placeholder={tab === "vehicles" ? "Vehicle no., make, model" : "Name, phone"} value={search} onChange={(event) => setSearch(event.target.value)} autoComplete="off" />
        </div>
        <Segmented<ActiveFilter> kind="choice" label="Show" value={active} onChange={setActive}
          options={[{ value: "active", label: "Active", count: counts.active }, { value: "disabled", label: "Disabled", count: counts.disabled }, { value: "all", label: "All", count: all.length }]} />
      </div>
      {!canEdit && access.can("masters") && access.allPlants ? <p className="text-[12.5px] text-muted-foreground">All plants is view-only. Pick one plant at the top to add or edit.</p> : null}

      {query.isLoading ? <LoadingState label={`Loading ${what}…`} /> : query.isError ? <ErrorState title={`The ${what} did not load`} message={apiError(query.error)} onRetry={() => query.refetch()} /> : (
        <>
          <p className="text-[12.5px] text-muted-foreground" role="status">{count(rows.length)} of {count(all.length)} {what}</p>
          {tab === "vehicles" ? <DataTable rows={rows as Vehicle[]} columns={vehicleColumns} rowKey={(row) => row.id} onRowClick={(row) => router.push(`/masters/transport/vehicles/${row.id}`)} rowLabel={(row) => `Open ${row.vehicle_no}`} empty={all.length ? "No vehicle matches." : "No vehicle yet. Add the plant's tempos, trucks, 2/4-wheelers and the forklift."} testId="vehicles-table" caption="Vehicles" dense /> : null}
          {tab === "drivers" ? <DataTable rows={rows as Driver[]} columns={driverColumns} rowKey={(row) => row.id} empty={all.length ? "No driver matches." : "No driver yet."} testId="drivers-table" caption="Drivers" /> : null}
          {tab === "transporters" ? <DataTable rows={rows as Transporter[]} columns={transporterColumns} rowKey={(row) => row.id} empty={all.length ? "No transporter matches." : "No transporter yet. They can also be added from the challan."} testId="transporters-table" caption="Transporters" /> : null}
          {tab === "stations" ? <DataTable rows={rows as FuelStation[]} columns={stationColumns} rowKey={(row) => row.id} empty={all.length ? "No station matches." : "No fuel station yet."} testId="stations-table" caption="Fuel stations" /> : null}
        </>
      )}

      <VehicleFormSheet open={editing?.tab === "vehicles"} onOpenChange={(open) => !open && setEditing(null)} vehicle={editing?.tab === "vehicles" ? editing.row : null} existing={vehicles.data?.items || []} />
      <DriverFormSheet open={editing?.tab === "drivers"} onOpenChange={(open) => !open && setEditing(null)} driver={editing?.tab === "drivers" ? editing.row : null} />
      <TransporterFormSheet open={editing?.tab === "transporters"} onOpenChange={(open) => !open && setEditing(null)} transporter={editing?.tab === "transporters" ? editing.row : null} />
      <StationFormSheet open={editing?.tab === "stations"} onOpenChange={(open) => !open && setEditing(null)} station={editing?.tab === "stations" ? editing.row : null} />
    </div>
  )
}

export default function Page() {
  return <Suspense fallback={<LoadingState label="Loading transport masters…" />}><TransportMastersPage /></Suspense>
}
