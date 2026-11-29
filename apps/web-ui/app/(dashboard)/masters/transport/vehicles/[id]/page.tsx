"use client"

/**
 * One vehicle (R3, 29 Nov 2026): last odometer, open trip, km and mileage this month, next service;
 * documents with expiry, the tyre and battery register, maintenance history and the last trips.
 */
import Link from "next/link"
import { useParams } from "next/navigation"
import { ArrowLeft, CalendarClock, Fuel, Gauge, Pencil, Route, Wrench } from "lucide-react"
import { useState } from "react"

import { DocumentsPanel } from "@/components/documents/DocumentsPanel"
import { Chip, Panel, Stat } from "@/components/inventory/stock-ui"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { VehicleFormSheet } from "@/components/transport/master-forms"
import { TyreRegisterView } from "@/components/transport/tyre-register"
import { FlagChips, ModeChip, TripStatusChip, apiError, secondaryButton, useTransportAccess } from "@/components/transport/transport-ui"
import { useBreadcrumbLabel } from "@/components/workspace/breadcrumb-label"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { useMaintenance, useTransportReport, useTrips, useVehicle, useVehicleTyres, useVehicles } from "@/hooks/use-transport"
import type { MaintenanceEvent, Trip, VehicleMonthlyRow } from "@/lib/api-transport"
import {
  DOC_LABEL, EXPENSE_LABEL, FUEL_LABEL, MAINT_TYPE_LABEL, PURPOSE_LABEL, VEHICLE_TYPE_LABEL, canTrip, day, docState, fuelUnitFor, kg, km, mileage,
  money, perKg, thisMonth, vehicleKey,
} from "@/lib/transport-format"

export default function VehicleDetailPage() {
  const params = useParams()
  const id = String(params?.id || "")
  const vehicle = useVehicle(id)
  const vehicles = useVehicles()
  const tyres = useVehicleTyres(id)
  const maintenance = useMaintenance({ vehicle_id: id })
  const trips = useTrips({ vehicle_id: id, status: "ALL" }, Boolean(vehicle.data && canTrip(vehicle.data.vehicle_type)))
  const month = thisMonth()
  const access = useTransportAccess()
  const monthly = useTransportReport<VehicleMonthlyRow>("vehicle-monthly", { month }, access.can("reports"))
  const [editing, setEditing] = useState(false)
  useBreadcrumbLabel(vehicle.data?.vehicle_no || "Vehicle")

  if (vehicle.isLoading) return <LoadingState label="Loading the vehicle…" />
  if (vehicle.isError || !vehicle.data) return <ErrorState title="This vehicle did not load" message={vehicle.isError ? apiError(vehicle.error) : "It is not in this plant's vehicle master."} onRetry={() => vehicle.refetch()} />
  const v = vehicle.data
  const unit = v.fuel_unit ?? fuelUnitFor(v.fuel_type)
  const monthRow = (monthly.data?.rows || []).find((row) => (row.vehicle_id && row.vehicle_id === v.id) || vehicleKey(row.vehicle_no) === vehicleKey(v.vehicle_no))
  const canEdit = access.can("masters") && !access.allPlants
  const tripRows = (trips.data?.items || []).slice(0, 15)

  const tripColumns: Array<TableColumn<Trip>> = [
    { key: "no", label: "Trip", value: (row) => row.trip_no, render: (row) => <Link className="inline-flex min-h-11 items-center whitespace-nowrap font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-0" href={`/transport/trips?trip=${row.id}`}>{row.trip_no}</Link> },
    { key: "date", label: "Date", value: (row) => row.trip_date, render: (row) => day(row.trip_date) },
    { key: "status", label: "Status", value: (row) => row.status, render: (row) => <TripStatusChip status={row.status} /> },
    { key: "mode", label: "Mode", value: (row) => row.mode, render: (row) => <ModeChip mode={row.mode} /> },
    { key: "party", label: "Customers", value: (row) => row.challans.map((c) => c.customer_name).join(", "), render: (row) => row.challans.length ? row.challans.map((c) => c.customer_name || c.dispatch_ref).join(", ") : PURPOSE_LABEL[row.purpose] },
    { key: "kg", label: "Kg", align: "right", value: (row) => row.total_kg, render: (row) => kg(row.total_kg) },
    { key: "km", label: "Km", align: "right", value: (row) => row.actual_km, render: (row) => km(row.actual_km) },
    { key: "cost", label: "Cost", align: "right", value: (row) => row.cost?.running, render: (row) => money(row.cost?.running) },
    { key: "flags", label: "Flags", value: (row) => row.flags.join(" "), render: (row) => <FlagChips flags={row.flags} /> },
  ]
  const maintColumns: Array<TableColumn<MaintenanceEvent>> = [
    { key: "date", label: "Date", value: (row) => row.date, render: (row) => day(row.date) },
    { key: "type", label: "Type", value: (row) => MAINT_TYPE_LABEL[row.type], render: (row) => <>{MAINT_TYPE_LABEL[row.type]}{row.expense_category ? <span className="text-muted-foreground"> · {EXPENSE_LABEL[row.expense_category]}</span> : null}{row.status === "VOID" ? <Chip tone="rose" className="ml-1">Void</Chip> : null}</> },
    { key: "what", label: "Work", value: (row) => [row.description, ...row.parts.map((p) => p.serial_no)].join(" "), render: (row) => <span>{row.description || "—"}{row.parts.length ? <span className="block text-[12px] text-muted-foreground">{row.parts.map((part) => `${part.spare_type === "TYRE" && part.position ? `${part.position} ` : ""}${part.serial_no}`).join(", ")}</span> : null}</span> },
    { key: "garage", label: "Garage", value: (row) => row.garage || "", render: (row) => row.garage || "—" },
    { key: "odo", label: "Odometer", align: "right", value: (row) => row.odometer_km, render: (row) => km(row.odometer_km) },
    { key: "cost", label: "Cost", align: "right", value: (row) => row.total_cost, render: (row) => money(row.total_cost) },
  ]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link href="/masters/transport?tab=vehicles" className="inline-flex min-h-11 items-center gap-1 text-[13px] font-semibold text-muted-foreground hover:text-foreground sm:min-h-8"><ArrowLeft className="h-4 w-4" aria-hidden="true" />All vehicles</Link>
          <h1 className="text-[22px] font-semibold tracking-tight text-foreground">{v.vehicle_no}</h1>
          <p className="text-[13.5px] text-muted-foreground">
            {[VEHICLE_TYPE_LABEL[v.vehicle_type], [v.make, v.model].filter(Boolean).join(" "), v.body_size, v.capacity_kg ? kg(v.capacity_kg) : "", `${FUEL_LABEL[v.fuel_type]}${unit ? ` (${unit})` : ""}`, v.default_driver_name ? `Driver ${v.default_driver_name}` : ""].filter(Boolean).join(" · ")}
          </p>
          <div className="mt-1 flex flex-wrap gap-1.5">{v.active ? <Chip tone="emerald">Active</Chip> : <Chip tone="slate">Disabled</Chip>}{!canTrip(v.vehicle_type) ? <Chip tone="slate">Fuel and maintenance only</Chip> : null}</div>
        </div>
        {canEdit ? <button type="button" className={secondaryButton} onClick={() => setEditing(true)}><Pencil className="h-4 w-4" aria-hidden="true" />Edit vehicle</button> : null}
      </div>

      <div className="grid grid-cols-2 gap-2 lg:grid-cols-5" data-testid="vehicle-tiles">
        <Stat label="Last odometer" icon={Gauge} value={km(v.last_odometer_km ?? v.opening_odometer_km)} detail={v.opening_odometer_date ? `Go-live ${km(v.opening_odometer_km)} on ${day(v.opening_odometer_date)}` : undefined} />
        <Stat label="Open trip" icon={Route} tone={v.open_trip ? "amber" : "slate"} value={v.open_trip ? v.open_trip.trip_no : "None"} detail={v.open_trip ? `${v.open_trip.challan_count} challan${v.open_trip.challan_count === 1 ? "" : "s"}` : canTrip(v.vehicle_type) ? "Next challan opens one" : "No trips"} />
        <Stat label="Km this month" icon={Route} value={monthRow ? km(monthRow.km) : monthly.isLoading ? "…" : "—"} detail={monthRow ? `${kg(monthRow.kg)} carried` : !access.can("reports") ? "Reports not open to your role" : undefined} />
        <Stat label="Mileage this month" icon={Fuel} value={monthRow ? mileage(monthRow.mileage, monthRow.unit || unit) : monthly.isLoading ? "…" : "—"} detail={monthRow ? `${money(monthRow.total)} total · ${perKg(monthRow.cost_per_kg)}` : undefined} />
        <Stat label="Next service" icon={Wrench} tone={v.next_service?.overdue ? "rose" : "slate"} value={v.next_service ? (v.next_service.due_km != null ? km(v.next_service.due_km) : day(v.next_service.due_date)) : "No interval"}
          detail={v.next_service ? `${v.next_service.overdue ? "Due now" : "Due"}${v.next_service.due_km != null && v.next_service.due_date ? ` or by ${day(v.next_service.due_date)}` : ""}` : undefined} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Panel title="Documents" icon={CalendarClock} description="A reminder goes to Transport and the plant head 15 days before expiry." testId="vehicle-documents">
          {v.documents?.length ? (
            <ul className="divide-y divide-border">
              {v.documents.map((doc) => { const state = docState(doc.valid_till); return (
                <li key={doc.doc_type} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span><span className="font-semibold">{DOC_LABEL[doc.doc_type]}</span>{doc.number ? <span className="ml-1 font-mono text-[12.5px] text-muted-foreground">{doc.number}</span> : null}</span>
                  <Chip tone={state.tone}>{state.text}</Chip>
                </li>
              ) })}
            </ul>
          ) : <p className="text-[13px] text-muted-foreground">No document dates entered.{canEdit ? " Add them in Edit vehicle." : ""}</p>}
        </Panel>
        <DocumentsPanel entityType="VEHICLE" entityId={v.id} kinds={["OTHER", "EXPENSE_BILL"]} allowUpload={canEdit} title="Scans of the papers" description="RC, insurance and PUC copies, kept in the Doc Vault against this vehicle." />
      </div>

      <TyreRegisterView vehicleId={v.id} positions={v.tyre_positions || []} register={tyres.data} canEdit={canEdit} />
      {tyres.isError ? <p className="text-[12.5px] text-signal-rose-ink">The tyre register did not load: {apiError(tyres.error)}</p> : null}

      <Panel title="Maintenance history" icon={Wrench} action={access.can("costs") ? <Link className={secondaryButton} href={`/transport/maintenance?vehicle=${v.id}`}>Add maintenance</Link> : null} bodyClassName="p-3 sm:p-4">
        {maintenance.isLoading ? <LoadingState label="Loading maintenance…" /> : maintenance.isError ? <ErrorState message={apiError(maintenance.error)} onRetry={() => maintenance.refetch()} /> :
          <DataTable rows={maintenance.data?.items || []} columns={maintColumns} rowKey={(row) => row.id} empty="No maintenance recorded for this vehicle." testId="vehicle-maintenance" caption="Maintenance history"
            totals={{ cost: money((maintenance.data?.items || []).filter((row) => row.status !== "VOID").reduce((sum, row) => sum + Number(row.total_cost || 0), 0)) }} />}
      </Panel>

      {canTrip(v.vehicle_type) ? (
        <Panel title="Last trips" icon={Route} action={access.can("trips") ? <Link className={secondaryButton} href={`/transport/trips?vehicle=${v.id}&status=CLOSED`}>All trips</Link> : null} bodyClassName="p-3 sm:p-4">
          {trips.isLoading ? <LoadingState label="Loading trips…" /> : trips.isError ? <ErrorState message={apiError(trips.error)} onRetry={() => trips.refetch()} /> :
            <DataTable rows={tripRows} columns={tripColumns} rowKey={(row) => row.id} empty="No trip on this vehicle yet." testId="vehicle-trips" caption="Last trips" />}
        </Panel>
      ) : null}

      <VehicleFormSheet open={editing} onOpenChange={setEditing} vehicle={v} existing={vehicles.data?.items || []} />
    </div>
  )
}
