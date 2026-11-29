"use client"

/**
 * The challan's Transport section (R3, 29 Nov 2026). It replaces the three free-text boxes (vehicle, LR,
 * transporter) in edit mode: Company vehicle | Transporter | 2/4-wheeler | Customer pickup, the fields
 * of each mode, and the vehicle's open trip the challan joins at sealing. It writes snapshot.transport and
 * keeps snapshot.transporter {vehicle_no, lr_no, name} filled, so print, seal and gate read the same.
 * Never blocks: an open trip from an earlier day is a note, not a stop.
 */
import Link from "next/link"
import { AlertTriangle, Bike, Building2, Car, LoaderCircle, RotateCcw, Truck, UserRound } from "lucide-react"
import { useEffect, useState } from "react"

import { Segmented } from "@/components/workspace/segmented"
import { Field, NumberInput, SearchSelect, inputClass, useTransportAccess, apiError, toNumber, toText, type PickOption } from "@/components/transport/transport-ui"
import { useDrivers, useMasterMutations, useTransporters, useTripMutations, useVehicleOpenTrip, useVehicles } from "@/hooks/use-transport"
import type { ChallanTransport, TransportLink, TransportMode, Vehicle } from "@/lib/api-transport"
import { challanTransport, transportFromLegacy, withTransport } from "@/lib/dispatch-challan"
import { FUEL_LABEL, LONG_TRIP_KM, MODE_LABEL, clock, day, istDay, kg, km, normaliseVehicleNo, todayIst, vehicleFitsMode, vehicleKey } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const MODES: Array<{ value: TransportMode; label: string; icon: any }> = [
  { value: "COMPANY", label: "Company vehicle", icon: Truck },
  { value: "TRANSPORTER", label: "Transporter", icon: Building2 },
  { value: "TWO_FOUR_WHEELER", label: "2/4-wheeler", icon: Bike },
  { value: "CUSTOMER_PICKUP", label: "Customer pickup", icon: UserRound },
]

export function vehicleOption(vehicle: Vehicle): PickOption {
  const what = [[vehicle.make, vehicle.model].filter(Boolean).join(" "), vehicle.body_size].filter(Boolean).join(" ")
  return {
    value: vehicle.id,
    label: vehicle.vehicle_no,
    sub: [what, vehicle.fuel_type && vehicle.fuel_type !== "NONE" ? FUEL_LABEL[vehicle.fuel_type] : ""].filter(Boolean).join(" · ") || undefined,
    keywords: vehicle.vehicle_no.replace(/[^A-Z0-9]/gi, ""),
  }
}

/** Edit mode: the section on the draft challan. */
export function ChallanTransportEditor({ snapshot, onChange }: { snapshot: any; onChange: (next: any) => void }) {
  const transport: ChallanTransport = challanTransport(snapshot) || transportFromLegacy(snapshot?.transporter)
  const access = useTransportAccess()
  const vehicles = useVehicles()
  const drivers = useDrivers()
  const transporters = useTransporters(transport.mode === "TRANSPORTER")
  const { saveTransporter } = useMasterMutations()
  const [addError, setAddError] = useState("")

  const set = (patch: Partial<ChallanTransport>) => onChange(withTransport(snapshot, { ...transport, ...patch }))
  const setMode = (mode: TransportMode) => {
    if (mode === transport.mode) return
    setAddError("")
    onChange(withTransport(snapshot, {
      mode, vehicle_id: null, vehicle_no: "", driver_id: null, driver_name: "", driver_phone: "",
      helpers: mode === "COMPANY" || mode === "TWO_FOUR_WHEELER" ? transport.helpers ?? null : null,
      transporter_id: null, transporter_name: null, transporter_phone: null, lr_no: "", freight_amount: null, trip_action: "JOIN",
    }))
  }

  const allVehicles = vehicles.data?.items || []
  const fleet = allVehicles.filter((vehicle) => vehicle.active && vehicleFitsMode(vehicle.vehicle_type, transport.mode))
  const driverList = (drivers.data?.items || []).filter((driver) => driver.active || driver.id === transport.driver_id)
  const driverOptions: PickOption[] = driverList.map((driver) => ({ value: driver.id, label: driver.name, sub: driver.phone || undefined }))
  const pickVehicle = (id: string | null) => {
    const vehicle = allVehicles.find((row) => row.id === id)
    if (!vehicle) { set({ vehicle_id: null, vehicle_no: "", trip_action: "JOIN", previous_closing_km: null, previous_confirm_long: null }); return }
    const patch: Partial<ChallanTransport> = { vehicle_id: vehicle.id, vehicle_no: vehicle.vehicle_no, trip_action: "JOIN", previous_closing_km: null, previous_confirm_long: null }
    // The vehicle's usual driver fills in when no driver is picked yet.
    if (!transport.driver_id && !transport.driver_name && vehicle.default_driver_id) {
      const driver = driverList.find((row) => row.id === vehicle.default_driver_id)
      patch.driver_id = vehicle.default_driver_id
      patch.driver_name = driver?.name || vehicle.default_driver_name || ""
      patch.driver_phone = driver?.phone || ""
    }
    set(patch)
  }
  const pickDriver = (id: string | null) => {
    const driver = driverList.find((row) => row.id === id)
    set(driver ? { driver_id: driver.id, driver_name: driver.name, driver_phone: driver.phone || "" } : { driver_id: null, driver_name: "", driver_phone: "" })
  }
  const transporterList = (transporters.data?.items || []).filter((row) => row.active || row.id === transport.transporter_id)
  const pickTransporter = (id: string | null) => {
    const row = transporterList.find((candidate) => candidate.id === id)
    set(row ? { transporter_id: row.id, transporter_name: row.name, transporter_phone: row.phone || "" } : { transporter_id: null, transporter_name: null, transporter_phone: null })
  }
  const addTransporter = (name: string) => {
    setAddError("")
    // Masters are PlantManager / Transport work; anyone else keeps the name on this challan only.
    if (!access.can("masters")) { set({ transporter_id: null, transporter_name: name, transporter_phone: "" }); return }
    saveTransporter.mutate({ body: { name, active: true } }, {
      onSuccess: (row) => set({ transporter_id: row.id, transporter_name: row.name, transporter_phone: row.phone || "" }),
      onError: (error) => { setAddError(`${apiError(error)} The name is kept on this challan only.`); set({ transporter_id: null, transporter_name: name, transporter_phone: "" }) },
    })
  }

  const pickerError = (query: { isError: boolean; refetch: () => unknown }, what: string) => query.isError ? (
    <p className="flex flex-wrap items-center gap-2 text-[12px] text-signal-rose-ink">The {what} list did not load.
      <button type="button" className="inline-flex min-h-8 items-center gap-1 font-semibold underline" onClick={() => query.refetch()}><RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />Retry</button></p>
  ) : null

  const companyLike = transport.mode === "COMPANY" || transport.mode === "TWO_FOUR_WHEELER"
  const typedNumber = companyLike && !transport.vehicle_id ? transport.vehicle_no : ""
  // A typed number (or an old "Own vehicle" draft) that is in the master picks that vehicle.
  const typedMatch = typedNumber ? fleet.find((row) => vehicleKey(row.vehicle_no) === vehicleKey(typedNumber)) : undefined
  useEffect(() => { if (typedMatch) pickVehicle(typedMatch.id) }, [typedMatch?.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const takeTypedNumber = (typed: string) => set({ vehicle_id: null, vehicle_no: normaliseVehicleNo(typed), trip_action: "JOIN", previous_closing_km: null, previous_confirm_long: null })
  const takeTypedDriver = (typed: string) => set({ driver_id: null, driver_name: typed.trim(), driver_phone: transport.driver_phone || "" })

  return (
    <section id="challan-transport" tabIndex={-1} className="mb-8 scroll-mt-24 rounded-xl border border-border bg-[hsl(var(--surface-2))] p-4 focus:outline-none sm:p-5" data-testid="challan-transport">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[14px] font-semibold text-foreground">Transport</h3>
        <p className="text-[12px] text-muted-foreground">How the goods leave. The challan joins the vehicle&apos;s trip when it is sealed.</p>
      </div>
      <Segmented<TransportMode> className="mt-3" kind="choice" label="How the goods leave" value={transport.mode} onChange={setMode}
        options={MODES.map((mode) => ({ value: mode.value, label: mode.label, icon: mode.icon, testId: `challan-mode-${mode.value}` }))} testId="challan-transport-mode" />

      {companyLike ? (
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label={transport.mode === "COMPANY" ? "Vehicle" : "2/4-wheeler"} htmlFor="challan-vehicle" required className="sm:col-span-2"
            hint={typedNumber && !typedMatch ? <span data-testid="challan-vehicle-typed">{typedNumber} is not in the vehicle master. The challan still seals; Transport links the vehicle on Transport › Trips.</span> : undefined}>
            <SearchSelect id="challan-vehicle" ariaLabel="Vehicle" value={transport.vehicle_id || null} onChange={pickVehicle}
              options={fleet.map(vehicleOption)} placeholder={vehicles.isLoading ? "Loading vehicles…" : "Search or type vehicle no."}
              emptyText="No vehicle matches. Type its number to use it." freeText={typedNumber || null}
              onClearFree={() => set({ vehicle_id: null, vehicle_no: "", trip_action: "JOIN" })}
              onAdd={takeTypedNumber} addLabel="Use number" testId="challan-vehicle-picker" />
            {pickerError(vehicles, "vehicle")}
          </Field>
          <Field label="Driver" htmlFor="challan-driver" required={transport.mode === "COMPANY"}
            hint={!transport.driver_id && transport.driver_name ? "Not in the driver master: kept on this challan and its trip." : undefined}>
            <SearchSelect id="challan-driver" ariaLabel="Driver" value={transport.driver_id || null} onChange={pickDriver} options={driverOptions}
              placeholder={drivers.isLoading ? "Loading drivers…" : "Pick or type name"} emptyText="No driver matches. Type the name to use it."
              freeText={!transport.driver_id ? transport.driver_name || null : null} onClearFree={() => set({ driver_id: null, driver_name: "" })}
              onAdd={takeTypedDriver} addLabel="Use name" testId="challan-driver-picker" />
            {pickerError(drivers, "driver")}
          </Field>
          <Field label="Driver phone" htmlFor="challan-driver-phone" hint={transport.driver_id ? "Filled from the driver master" : undefined}>
            <input id="challan-driver-phone" type="tel" inputMode="tel" className={inputClass} value={transport.driver_phone || ""} onChange={(event) => set({ driver_phone: event.target.value })} placeholder="Phone" autoComplete="off" />
          </Field>
          <Field label="Helpers" htmlFor="challan-helpers">
            <NumberInput id="challan-helpers" value={toText(transport.helpers)} onChange={(value) => set({ helpers: value === "" ? null : Math.max(0, Math.round(Number(value))) })} step="1" inputMode="numeric" placeholder="0" testId="challan-helpers" />
          </Field>
          {transport.vehicle_id ? (
            <div className="sm:col-span-2 lg:col-span-3">
              <OpenTripStrip vehicle={allVehicles.find((row) => row.id === transport.vehicle_id) || null} transport={transport} onChange={set} canOpenTrips={access.can("trips")} />
            </div>
          ) : null}
        </div>
      ) : null}

      {transport.mode === "TRANSPORTER" ? (
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Transporter" htmlFor="challan-transporter" required className="sm:col-span-2 lg:col-span-1"
            hint={transport.transporter_name && !transport.transporter_id ? "Not in the master: kept on this challan only." : undefined} error={addError || null}>
            <SearchSelect id="challan-transporter" ariaLabel="Transporter" value={transport.transporter_id || null} onChange={pickTransporter}
              options={transporterList.map((row) => ({ value: row.id, label: row.name, sub: row.phone || row.contact_person || undefined }))}
              placeholder={transport.transporter_name && !transport.transporter_id ? transport.transporter_name : transporters.isLoading ? "Loading transporters…" : "Search or add transporter"}
              onAdd={addTransporter} addLabel={access.can("masters") ? "Add transporter" : "Use name"} testId="challan-transporter-picker" />
            {saveTransporter.isPending ? <p className="flex items-center gap-1 text-[12px] text-muted-foreground"><LoaderCircle className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />Adding…</p> : null}
            {pickerError(transporters, "transporter")}
          </Field>
          <Field label="Vehicle no." htmlFor="challan-vehicle" required>
            <input id="challan-vehicle" className={cn(inputClass, "uppercase")} value={transport.vehicle_no || ""} autoCapitalize="characters" autoComplete="off" placeholder="GJ-15AB-1234"
              onChange={(event) => set({ vehicle_no: event.target.value.toUpperCase() })} onBlur={(event) => event.target.value && set({ vehicle_no: normaliseVehicleNo(event.target.value) })} data-testid="challan-vehicle-no" />
          </Field>
          <Field label="LR no." htmlFor="challan-lr">
            <input id="challan-lr" className={inputClass} value={transport.lr_no || ""} onChange={(event) => set({ lr_no: event.target.value })} placeholder="Lorry receipt no." autoComplete="off" data-testid="challan-lr" />
          </Field>
          <Field label="Driver name" htmlFor="challan-driver" required>
            <input id="challan-driver" className={inputClass} value={transport.driver_name || ""} onChange={(event) => set({ driver_name: event.target.value })} autoComplete="off" data-testid="challan-driver-name" />
          </Field>
          <Field label="Driver phone" htmlFor="challan-driver-phone">
            <input id="challan-driver-phone" type="tel" inputMode="tel" className={inputClass} value={transport.driver_phone || ""} onChange={(event) => set({ driver_phone: event.target.value })} autoComplete="off" />
          </Field>
          <Field label="Freight" htmlFor="challan-freight" hint="Can be filled later, when the trip is closed.">
            <NumberInput id="challan-freight" prefix="₹" value={toText(transport.freight_amount)} onChange={(value) => set({ freight_amount: toNumber(value) ?? null })} placeholder="0.00" step="0.01" testId="challan-freight" />
          </Field>
        </div>
      ) : null}

      {transport.mode === "CUSTOMER_PICKUP" ? (
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <Field label="Customer's vehicle no." htmlFor="challan-vehicle" required>
            <input id="challan-vehicle" className={cn(inputClass, "uppercase")} value={transport.vehicle_no || ""} autoCapitalize="characters" autoComplete="off" placeholder="GJ-05CD-6789"
              onChange={(event) => set({ vehicle_no: event.target.value.toUpperCase() })} onBlur={(event) => event.target.value && set({ vehicle_no: normaliseVehicleNo(event.target.value) })} data-testid="challan-vehicle-no" />
          </Field>
          <Field label="Driver name" htmlFor="challan-driver">
            <input id="challan-driver" className={inputClass} value={transport.driver_name || ""} onChange={(event) => set({ driver_name: event.target.value })} autoComplete="off" />
          </Field>
          <Field label="Driver phone" htmlFor="challan-driver-phone">
            <input id="challan-driver-phone" type="tel" inputMode="tel" className={inputClass} value={transport.driver_phone || ""} onChange={(event) => set({ driver_phone: event.target.value })} autoComplete="off" />
          </Field>
          <p className="text-[12px] text-muted-foreground sm:col-span-3">The customer collects the goods. No cost to us: the kg still count in the transport reports at ₹0.</p>
        </div>
      ) : null}
    </section>
  )
}

/**
 * "Joins open trip TR/26/0412 · left 09:40 · carries … · opening km …" with "Start a new trip instead".
 * A vehicle has one open trip: starting a new one closes the open trip with the closing km typed here (its expenses
 * are added afterwards on Transport › Trips). An open trip from an earlier day offers the same closing km inline.
 */
function OpenTripStrip({ vehicle, transport, onChange, canOpenTrips }: { vehicle: Vehicle | null; transport: ChallanTransport; onChange: (patch: Partial<ChallanTransport>) => void; canOpenTrips: boolean }) {
  const query = useVehicleOpenTrip(transport.vehicle_id)
  if (query.isLoading) return <p className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2.5 text-[13px] text-muted-foreground" role="status" data-no-mirror><LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />Checking this vehicle&apos;s open trip…</p>
  if (query.isError) return <p className="rounded-lg border border-border bg-card px-3 py-2.5 text-[13px] text-muted-foreground" data-testid="challan-trip-unknown" data-no-mirror>The open trip could not be checked. The challan still seals; the trip is worked out when it is sealed.</p>
  const trip = query.data
  const lastKm = vehicle?.last_odometer_km
  if (!trip) {
    return (
      <p className="rounded-lg border border-border bg-card px-3 py-2.5 text-[13px] text-foreground" data-testid="challan-trip-new" data-no-mirror>
        <span className="font-semibold">Starts a new trip</span>{lastKm != null ? <> · opening km <span className="tabular-nums">{km(lastKm)}</span> (last reading)</> : " · no odometer reading yet"}
      </p>
    )
  }
  const opened = trip.opened_at || trip.trip_date || null
  const earlierDay = Boolean(opened && istDay(opened) && istDay(opened) < todayIst())
  const challans = trip.challans || []
  const count = challans.length || trip.challan_count || 0
  const carries = challans.length
    ? `already carries ${challans.map((row) => `${row.dispatch_ref || "challan"}${row.customer_name ? ` ${row.customer_name}` : ""} (${kg(row.net_kg)})`).join(", ")}`
    : count ? `already carries ${count} challan${count === 1 ? "" : "s"}` : "no challan on it yet"
  const startNew = transport.trip_action === "NEW"
  const typedKm = transport.previous_closing_km
  const opening = trip.opening_km ?? null
  const runKm = typedKm != null && opening != null ? Math.round((Number(typedKm) - Number(opening)) * 10) / 10 : null
  const carriesChallan = count > 0
  // A trip that carries a challan may not close at its own opening km from a challan (review 29 Nov 2026, N-E).
  const kmError = runKm != null && runKm < 0 ? `The closing km is less than the trip's opening km (${km(opening)}). Check the odometer.`
    : runKm === 0 && carriesChallan ? `Type the km the vehicle shows now; ${trip.trip_no} started at ${km(opening)}.` : ""
  const longTrip = runKm != null && runKm > LONG_TRIP_KM
  const setKm = (value: string) => {
    const number = value === "" ? null : Number(value)
    onChange({ previous_closing_km: number != null && Number.isFinite(number) ? number : null, trip_action: number != null || startNew ? "NEW" : "JOIN",
      previous_trip_no: trip.trip_no, previous_opening_km: opening != null ? Number(opening) : null, previous_carries_challan: carriesChallan })
  }
  const closingField = (
    <div className="mt-2 grid gap-2 sm:grid-cols-[minmax(0,220px)_minmax(0,1fr)] sm:items-start">
      <Field label={`Closing km of ${trip.trip_no}`} htmlFor="challan-previous-km" required={startNew} error={kmError || null}
        hint={opening != null ? `It opened at ${km(opening)}.` : undefined}>
        <NumberInput id="challan-previous-km" value={toText(typedKm)} onChange={setKm} suffix="km" step="0.1" invalid={Boolean(kmError)} testId="challan-previous-km" />
      </Field>
      <div className="space-y-1.5 text-[12.5px] text-muted-foreground sm:pt-6">
        {runKm != null && !kmError ? <p className="font-semibold text-foreground" data-testid="challan-previous-run">{km(runKm)} on {trip.trip_no}</p> : null}
        {longTrip ? (
          <label className="flex min-h-11 items-center gap-2 font-semibold text-signal-amber-ink sm:min-h-8">
            <input type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={Boolean(transport.previous_confirm_long)} onChange={(event) => onChange({ previous_confirm_long: event.target.checked })} />
            Yes, {km(runKm)} is right for that trip.
          </label>
        ) : null}
        <p>{trip.trip_no} closes at this reading and this challan starts the next trip from it. Its expenses are added later on Transport › Trips.</p>
      </div>
    </div>
  )
  return (
    <div className={cn("rounded-lg border px-3 py-2.5 text-[13px]", startNew ? "border-border bg-card" : "border-signal-blue-line bg-signal-blue-soft")} data-testid="challan-open-trip" data-no-mirror>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <p className="min-w-0 text-foreground">
          {startNew ? <><span className="font-semibold">Starts a new trip.</span> {trip.trip_no} is closed first, with its closing km below.</> : (
            <>
              <span className="font-semibold">Joins open trip {trip.trip_no}</span>
              {opened ? ` · ${transport.vehicle_no || vehicle?.vehicle_no || ""} left ${earlierDay ? `${day(opened)} ` : ""}${clock(trip.opened_at) || ""}`.replace(/\s+$/, "") : ""}
              {` · ${carries}`}
              {trip.opening_km != null ? <> · opening km <span className="tabular-nums">{km(trip.opening_km)}</span></> : null}
            </>
          )}
        </p>
        <label className="inline-flex min-h-11 shrink-0 cursor-pointer items-center gap-2 font-semibold text-foreground sm:min-h-8">
          <input type="checkbox" role="switch" aria-checked={startNew} className="h-5 w-5 accent-[hsl(var(--primary))]" checked={startNew}
            onChange={(event) => onChange(event.target.checked ? { trip_action: "NEW" } : { trip_action: "JOIN", previous_closing_km: null, previous_confirm_long: null })} data-testid="challan-trip-new-toggle" />
          Start a new trip instead
        </label>
      </div>
      {earlierDay && !startNew ? (
        <p className="mt-2 flex items-start gap-2 rounded-md border border-signal-amber-line bg-signal-amber-soft px-2.5 py-2 text-[12.5px] text-signal-amber-ink" data-testid="challan-trip-previous-day">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>This trip opened on {day(opened)}. If the vehicle came back since, type its closing km below to close it and start a new trip. Joining it anyway is allowed; the trip is flagged{canOpenTrips ? <> (<Link className="font-semibold underline" href={`/transport/trips?trip=${encodeURIComponent(trip.id)}`} target="_blank" rel="noopener">open it on Transport › Trips</Link>)</> : ""}.</span>
        </p>
      ) : null}
      {startNew || earlierDay ? closingField : null}
    </div>
  )
}

/** Read-only and print: mode, vehicle, driver with phone, transporter, LR no., helpers. */
export function ChallanTransportRows({ snapshot }: { snapshot: any }) {
  const transport = challanTransport(snapshot)
  const legacy = snapshot?.transporter || {}
  const rows: Array<[string, string]> = transport ? [
    ["Mode", MODE_LABEL[transport.mode] || transport.mode],
    ["Vehicle No", transport.vehicle_no || legacy.vehicle_no || ""],
    ["Driver", [transport.driver_name, transport.driver_phone].filter(Boolean).join(" · ")],
    ...(transport.mode === "TRANSPORTER" ? [["Transporter", [transport.transporter_name, transport.transporter_phone].filter(Boolean).join(" · ")] as [string, string]] : []),
    ["LR No", transport.lr_no || ""],
    ...(Number(transport.helpers) > 0 ? [["Helpers", String(transport.helpers)] as [string, string]] : []),
  ].filter(([label, value]) => value || label === "Vehicle No") as Array<[string, string]> : [
    ["Vehicle No", legacy.vehicle_no || ""],
    ["LR No", legacy.lr_no || ""],
    ["Transporter", legacy.name || ""],
  ]
  return (
    <dl className="mt-3 space-y-1.5" data-testid="challan-transport-rows">
      {rows.map(([label, value]) => (
        <div key={label} className="grid grid-cols-[96px_minmax(0,1fr)] items-baseline gap-2 text-sm">
          <dt className="font-medium text-muted-foreground">{label}:</dt>
          <dd className="min-w-0 break-words font-semibold">{value || "—"}</dd>
        </div>
      ))}
    </dl>
  )
}

/** A sealed challan whose trip link failed at seal: "Transport not linked — Retry" (never shown on paper). */
export function TransportLinkRetry({ dispatchId, snapshot, className }: { dispatchId?: string | null; snapshot: any; className?: string }) {
  const link: TransportLink | undefined = snapshot?.transport_link
  const access = useTransportAccess()
  const { attachDispatch } = useTripMutations()
  const [done, setDone] = useState(false)
  if (!dispatchId || !link || (link.status !== "FAILED" && link.status !== "PENDING_VEHICLE") || done) {
    return done ? <p role="status" className={cn("text-[12.5px] font-semibold text-signal-emerald-ink print:hidden", className)} data-testid="transport-link-ok">Transport linked to the trip.</p> : null
  }
  const pending = link.status === "PENDING_VEHICLE"
  return (
    <div className={cn("flex flex-wrap items-center gap-2 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] text-signal-amber-ink print:hidden", className)} data-testid="transport-link-failed">
      <Car className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span className="font-semibold">{pending ? `${link.vehicle_no || "This vehicle"} is not in the vehicle master yet.` : "Transport not linked to a trip."}</span>
      {link.error && !pending ? <span className="text-foreground/80">{link.error}</span> : null}
      {pending ? <span className="text-foreground/80">The challan is sealed. Transport links it to a vehicle and a trip{access.can("trips") ? <> on <Link className="font-semibold underline" href="/transport/trips#unlinked">Transport › Trips</Link></> : " on Transport › Trips"}.</span> : null}
      {access.can("trips") ? (
        <button type="button" className="inline-flex min-h-9 items-center gap-1 rounded-md border border-signal-amber-line bg-card px-2.5 font-semibold text-foreground hover:bg-muted disabled:opacity-60" disabled={attachDispatch.isPending}
          onClick={() => attachDispatch.mutate(String(dispatchId), { onSuccess: () => setDone(true) })} data-testid="transport-link-retry">
          <RotateCcw className={cn("h-3.5 w-3.5", attachDispatch.isPending ? "animate-spin" : "")} aria-hidden="true" />{attachDispatch.isPending ? "Linking…" : "Retry"}
        </button>
      ) : <span>Transport or the plant head can retry it.</span>}
      {attachDispatch.isError ? <span role="alert" className="w-full text-signal-rose-ink">{apiError(attachDispatch.error)}</span> : null}
    </div>
  )
}
