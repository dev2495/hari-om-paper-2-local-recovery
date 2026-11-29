"use client"

/** Trips desk parts (R3, 29 Nov 2026): the open-trip card, the trip drawer, New trip and Edit open trip. */
import Link from "next/link"
import { Clock3, History, Pencil, Phone, Trash2, Truck, Users } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import { Chip } from "@/components/inventory/stock-ui"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { vehicleOption } from "@/components/transport/challan-transport"
import { TripCloseForm } from "@/components/transport/trip-close-form"
import {
  Fact, Field, FlagChips, ModeChip, Notice, NumberInput, ReasonSheet, SearchSelect, TripStatusChip, apiError, inputClass, primaryButton, secondaryButton,
  toNumber, toText, useTransportAccess,
} from "@/components/transport/transport-ui"
import { Segmented } from "@/components/workspace/segmented"
import { LoadingState, ErrorState } from "@/components/workspace/query-state"
import { usePeopleVersion } from "@/hooks/use-people"
import { useDrivers, useTrip, useTripMutations, useVehicles } from "@/hooks/use-transport"
import type { Driver, TransportMode, Trip, TripPurpose } from "@/lib/api-transport"
import {
  FLAG_LABEL, PURPOSE_LABEL, age, canTrip, day, dayTime, kg, km, money, normaliseVehicleNo, perKg, shareByKg, todayIst, vehicleFitsMode,
} from "@/lib/transport-format"
import { personLabel } from "@/lib/people"
import { cn } from "@/lib/utils"

// The person's name from the directory (not the login), as the rest of the app shows people.
const who = (value: string | null | undefined) => personLabel(value)

/** An open trip as a card with its inline close form. */
export function OpenTripCard({ trip, drivers, canClose, onOpen, onClosed }: { trip: Trip; drivers: Map<string, Driver>; canClose: boolean; onOpen: () => void; onClosed?: (trip: Trip) => void }) {
  const since = age(trip.opened_at || `${trip.trip_date}T00:00:00+05:30`)
  const over24 = since.hours >= 24 || trip.flags.includes("AWAITING_KM_24H")
  const [closed, setClosed] = useState<Trip | null>(null)
  const driver = trip.driver_id ? drivers.get(trip.driver_id) : undefined
  if (closed) {
    return (
      <article className="rounded-2xl border border-signal-emerald-line bg-signal-emerald-soft p-4 text-signal-emerald-ink" data-testid="trip-closed-notice">
        <p className="font-semibold">{closed.trip_no} closed · {km(closed.actual_km)}{closed.cost ? ` · ${money(closed.cost.running)} · ${perKg(closed.cost.per_kg_running)}` : ""}</p>
        <button type="button" className="mt-1 inline-flex min-h-11 items-center font-semibold underline sm:min-h-8" onClick={onOpen}>Open the trip</button>
      </article>
    )
  }
  return (
    <article className="rounded-2xl border border-border bg-card shadow-[var(--shadow-premium)]" data-testid="open-trip-card" aria-labelledby={`trip-${trip.id}-title`}>
      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-border px-4 py-3">
        <div className="min-w-0">
          <h3 id={`trip-${trip.id}-title`} className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-foreground">
            <button type="button" className="inline-flex min-h-11 items-center underline-offset-2 hover:underline sm:min-h-0" onClick={onOpen}>{trip.trip_no}</button>
            <span className="text-muted-foreground">·</span>
            <span className="inline-flex items-center gap-1"><Truck className="h-4 w-4 text-muted-foreground" aria-hidden="true" />{trip.vehicle_no || "No vehicle no."}</span>
            <ModeChip mode={trip.mode} />
            {trip.purpose !== "DELIVERY" ? <Chip tone="slate">{PURPOSE_LABEL[trip.purpose]}</Chip> : null}
          </h3>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12.5px] text-muted-foreground">
            <span>{trip.mode === "TRANSPORTER" ? trip.transporter_name || "Transporter" : trip.driver_name || "No driver"}</span>
            {trip.driver_phone ? <a href={`tel:${trip.driver_phone}`} className="inline-flex min-h-11 items-center gap-1 underline underline-offset-2 sm:min-h-8"><Phone className="h-3.5 w-3.5" aria-hidden="true" />{trip.driver_phone}</a> : null}
            {trip.helpers ? <span className="inline-flex items-center gap-1"><Users className="h-3.5 w-3.5" aria-hidden="true" />{trip.helpers} helper{trip.helpers === 1 ? "" : "s"}</span> : null}
            <span>Opening km {km(trip.opening_km)}</span>
            {trip.route_km != null ? <span>Route km {km(trip.route_km)}</span> : null}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone={over24 ? "rose" : "slate"} icon={Clock3}>{over24 ? `Open ${since.text}` : `Left ${since.text} ago`}</Chip>
          <FlagChips flags={trip.flags.filter((flag) => flag !== "AWAITING_KM_24H")} />
        </div>
      </header>
      <div className="px-4 py-3">
        {trip.challans.length ? (
          <ul className="flex flex-wrap gap-1.5" aria-label="Challans on this trip">
            {trip.challans.map((row) => (
              <li key={row.dispatch_id} className="rounded-lg border border-border bg-[hsl(var(--surface-2))] px-2.5 py-1 text-[12.5px]">
                <span className="font-semibold">{row.dispatch_ref || "Challan"}</span> · {row.customer_name || "Customer"} · <span className="tabular-nums">{kg(row.net_kg)}</span>
              </li>
            ))}
            <li className="self-center text-[12.5px] font-semibold text-foreground">{trip.challans.length} challan{trip.challans.length === 1 ? "" : "s"} · {kg(trip.total_kg)}</li>
          </ul>
        ) : <p className="text-[12.5px] text-muted-foreground">No challan: {PURPOSE_LABEL[trip.purpose].toLowerCase()} trip. Its cost stays on the vehicle.</p>}
      </div>
      {canClose ? (
        <div className="border-t border-border bg-[hsl(var(--surface-2))] px-4 py-3">
          <TripCloseForm trip={trip} defaultIncentive={driver?.default_incentive ?? null} onDone={(saved) => { setClosed(saved); onClosed?.(saved) }} />
        </div>
      ) : <p className="border-t border-border px-4 py-2.5 text-[12.5px] text-muted-foreground">Transport, Dispatch or the plant head close trips.</p>}
    </article>
  )
}

/** Everything about one trip, its cost per challan and its history. */
export function TripDrawer({ tripId, onClose, drivers }: { tripId: string | null; onClose: () => void; drivers: Map<string, Driver> }) {
  const query = useTrip(tripId)
  usePeopleVersion() // names appear once the people directory loads
  const access = useTransportAccess()
  const { voidTrip } = useTripMutations()
  const [mode, setMode] = useState<"view" | "edit-closed" | "edit-open" | "void">("view")
  useEffect(() => { setMode("view"); voidTrip.reset() }, [tripId]) // eslint-disable-line react-hooks/exhaustive-deps
  const trip = query.data
  const canEditClosed = access.can("editClosed") && !access.allPlants
  const canEditOpen = access.can("trips") && !access.allPlants
  const shares = trip?.cost ? shareByKg(trip.cost.running, trip.challans) : []
  return (
    <>
      <Sheet open={Boolean(tripId)} onOpenChange={(open) => !open && onClose()} wide testId="trip-drawer"
        eyebrow={trip ? <span className="inline-flex items-center gap-1.5"><TripStatusChip status={trip.status} /><ModeChip mode={trip.mode} /></span> : "Trip"}
        title={trip ? `${trip.trip_no} · ${trip.vehicle_no || "—"}` : "Trip"}
        description={trip ? `${day(trip.trip_date)} · ${PURPOSE_LABEL[trip.purpose]}${trip.closed_at ? ` · closed ${dayTime(trip.closed_at)}` : ""}` : undefined}
        footer={trip && mode === "view" ? (
          <div className="flex flex-wrap justify-end gap-2">
            {trip.status === "OPEN" && !trip.challans.length && canEditOpen ? <button type="button" className={secondaryButton} onClick={() => setMode("void")}><Trash2 className="h-4 w-4" aria-hidden="true" />Void trip</button> : null}
            {trip.status === "OPEN" && canEditOpen ? <button type="button" className={secondaryButton} onClick={() => setMode("edit-open")}><Pencil className="h-4 w-4" aria-hidden="true" />Edit trip</button> : null}
            {trip.status === "CLOSED" && canEditClosed ? <button type="button" className={secondaryButton} onClick={() => setMode("edit-closed")} data-testid="trip-edit-closed"><Pencil className="h-4 w-4" aria-hidden="true" />Change closed trip</button> : null}
          </div>
        ) : undefined}>
        {query.isLoading ? <LoadingState label="Loading the trip…" /> : query.isError ? <ErrorState message={apiError(query.error)} onRetry={() => query.refetch()} /> : !trip ? null : mode === "edit-closed" ? (
          <div className="space-y-3">
            <Notice tone="warn">Changing a closed trip changes its cost and the reports. The reason is kept in the trip history.</Notice>
            <TripCloseForm trip={trip} editReason defaultIncentive={null} idPrefix={`edit-${trip.id}`} onCancel={() => setMode("view")} onDone={() => setMode("view")} />
          </div>
        ) : mode === "edit-open" ? (
          <EditOpenTrip trip={trip} drivers={drivers} onDone={() => setMode("view")} />
        ) : (
          <div className="space-y-5">
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <Fact label={trip.mode === "TRANSPORTER" ? "Transporter" : "Driver"}>{trip.mode === "TRANSPORTER" ? [trip.transporter_name, trip.transporter_phone].filter(Boolean).join(" · ") || "—" : [trip.driver_name, trip.driver_phone].filter(Boolean).join(" · ") || "—"}</Fact>
              {trip.mode === "TRANSPORTER" ? <Fact label="Driver">{[trip.driver_name, trip.driver_phone].filter(Boolean).join(" · ") || "—"}</Fact> : <Fact label="Helpers">{trip.helpers ?? 0}</Fact>}
              {trip.lr_no || trip.mode === "TRANSPORTER" ? <Fact label="LR no.">{trip.lr_no || "—"}</Fact> : null}
              <Fact label="Opening km">{km(trip.opening_km)}</Fact>
              <Fact label="Closing km">{km(trip.closing_km)}</Fact>
              <Fact label="Actual km">{km(trip.actual_km)}{trip.route_km != null ? <span className="block text-[12px] text-muted-foreground">route {km(trip.route_km)}</span> : null}</Fact>
              {trip.unlogged_km_before ? <Fact label="Not logged before">{km(trip.unlogged_km_before)}</Fact> : null}
              <Fact label="Opened">{dayTime(trip.opened_at)}</Fact>
              {trip.closed_at ? <Fact label="Closed by">{who(trip.closed_by)}</Fact> : null}
            </dl>
            {trip.flags.length ? <div><p className="mb-1 text-[11.5px] font-semibold uppercase tracking-[.05em] text-muted-foreground">Flags</p><ul className="space-y-1 text-[13px]">{trip.flags.map((flag) => <li key={flag}><Chip tone={flag === "AWAITING_KM_24H" ? "rose" : "amber"}>{FLAG_LABEL[flag]}</Chip></li>)}</ul></div> : null}

            <section>
              <h3 className="mb-1.5 text-[13.5px] font-semibold">Challans ({trip.challans.length}) · {kg(trip.total_kg)}</h3>
              {trip.challans.length ? (
                <ul className="divide-y divide-border rounded-lg border border-border">
                  {trip.challans.map((row, index) => (
                    <li key={row.dispatch_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[13px]">
                      <span><span className="font-semibold">{row.dispatch_ref || "Challan"}</span> · {row.customer_name || "—"}</span>
                      <span className="tabular-nums text-muted-foreground">{kg(row.net_kg)}{trip.cost ? <> · <span className="font-semibold text-foreground">{money(shares[index])}</span></> : null}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="text-[13px] text-muted-foreground">No challan. The cost stays on the vehicle and is not charged to a customer.</p>}
            </section>

            <section>
              <h3 className="mb-1.5 text-[13.5px] font-semibold">Expenses</h3>
              <dl className="grid grid-cols-2 gap-2 text-[13px] sm:grid-cols-4">
                {([["Toll / Fastag", trip.toll], ["Road tax", trip.road_tax], ["Unloading", trip.unloading], ["Lunch / dinner", trip.food], ["Misc", trip.misc], ["Incentive", trip.incentive], ["Helper pay", trip.helper_pay]] as Array<[string, number | null]>).map(([label, value]) => (
                  <Fact key={label} label={label}>{money(value, "₹0.00")}</Fact>
                ))}
                <Fact label="Total">{money(trip.expenses_total, "₹0.00")}</Fact>
                {trip.mode === "TRANSPORTER" ? <><Fact label="Freight">{money(trip.freight_amount)}</Fact><Fact label="Bill no.">{trip.transporter_bill_no || "—"}</Fact></> : null}
              </dl>
            </section>

            {trip.cost ? (
              <section className="grid grid-cols-2 gap-2" data-testid="trip-cost">
                <div className="rounded-xl border border-border bg-card p-3"><p className="text-[12px] font-semibold text-muted-foreground">Running cost</p><p className="text-[18px] font-bold tabular-nums">{money(trip.cost.running)}</p><p className="text-[12.5px] text-muted-foreground">{perKg(trip.cost.per_kg_running)}</p></div>
                <div className="rounded-xl border border-border bg-card p-3"><p className="text-[12px] font-semibold text-muted-foreground">Full cost (with maintenance)</p><p className="text-[18px] font-bold tabular-nums">{money(trip.cost.full)}</p><p className="text-[12.5px] text-muted-foreground">{perKg(trip.cost.per_kg_full)}</p></div>
                <p className="col-span-2 text-[12px] text-muted-foreground">{trip.mode === "TRANSPORTER" ? "Transporter trip: the cost is the freight." : trip.mode === "CUSTOMER_PICKUP" ? "Customer pickup: ₹0." : "Running cost = actual km × the vehicle's fuel ₹/km for the month + expenses. Shared across the challans by kg."}</p>
              </section>
            ) : null}
            {trip.notes ? <Fact label="Notes">{trip.notes}</Fact> : null}

            <section>
              <h3 className="mb-1.5 flex items-center gap-1.5 text-[13.5px] font-semibold"><History className="h-4 w-4" aria-hidden="true" />History</h3>
              {trip.history?.length ? (
                <ol className="space-y-2 border-l border-border pl-3">
                  {trip.history.map((row, index) => (
                    <li key={`${row.at}-${index}`} className="text-[12.5px]"><p className="font-semibold text-foreground">{row.action.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase())}</p><p className="text-muted-foreground">{dayTime(row.at)} · {row.by_name || who(row.by)}{row.note ? ` · ${row.note}` : ""}</p></li>
                  ))}
                </ol>
              ) : <p className="text-[12.5px] text-muted-foreground">No history yet.</p>}
            </section>
            {access.can("masters") && trip.vehicle_id ? <Link href={`/masters/transport/vehicles/${trip.vehicle_id}`} className="inline-flex min-h-11 items-center text-[13px] font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-8">Open the vehicle</Link> : null}
          </div>
        )}
      </Sheet>
      <ReasonSheet open={mode === "void" && Boolean(trip)} onOpenChange={(open) => !open && setMode("view")} title={`Void ${trip?.trip_no || "trip"}?`}
        description="Only a trip with no challan can be voided. It stays in the list as Void." confirmLabel="Void trip" busy={voidTrip.isPending}
        error={voidTrip.isError ? apiError(voidTrip.error) : undefined}
        onConfirm={(reason) => trip && voidTrip.mutate({ id: trip.id, reason }, { onSuccess: () => setMode("view") })} />
    </>
  )
}

function EditOpenTrip({ trip, drivers, onDone }: { trip: Trip; drivers: Map<string, Driver>; onDone: () => void }) {
  const [driverId, setDriverId] = useState(trip.driver_id || "")
  const [driverName, setDriverName] = useState(trip.driver_name || "")
  const [phone, setPhone] = useState(trip.driver_phone || "")
  const [helpers, setHelpers] = useState(toText(trip.helpers))
  const [opening, setOpening] = useState(toText(trip.opening_km))
  const [notes, setNotes] = useState(trip.notes || "")
  const { update } = useTripMutations()
  const company = trip.mode !== "TRANSPORTER" && trip.mode !== "CUSTOMER_PICKUP"
  const options = Array.from(drivers.values()).filter((row) => row.active || row.id === driverId).map((row) => ({ value: row.id, label: row.name, sub: row.phone || undefined }))
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        {company ? (
          <Field label="Driver" htmlFor="edit-trip-driver"><SearchSelect id="edit-trip-driver" ariaLabel="Driver" value={driverId || null} options={options} onChange={(id) => { const row = id ? drivers.get(id) : undefined; setDriverId(id || ""); setDriverName(row?.name || ""); setPhone(row?.phone || "") }} /></Field>
        ) : <Field label="Driver name" htmlFor="edit-trip-driver"><input id="edit-trip-driver" className={inputClass} value={driverName} onChange={(event) => setDriverName(event.target.value)} /></Field>}
        <Field label="Driver phone" htmlFor="edit-trip-phone"><input id="edit-trip-phone" type="tel" className={inputClass} value={phone} onChange={(event) => setPhone(event.target.value)} /></Field>
        <Field label="Helpers" htmlFor="edit-trip-helpers"><NumberInput id="edit-trip-helpers" value={helpers} onChange={setHelpers} step="1" inputMode="numeric" /></Field>
        <Field label="Opening km" htmlFor="edit-trip-open"><NumberInput id="edit-trip-open" value={opening} onChange={setOpening} suffix="km" step="0.1" /></Field>
        <Field label="Notes" htmlFor="edit-trip-notes" className="sm:col-span-2"><input id="edit-trip-notes" className={inputClass} value={notes} onChange={(event) => setNotes(event.target.value)} /></Field>
      </div>
      {update.isError ? <Notice tone="error">{apiError(update.error)}</Notice> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onDone}>Cancel</button>
        <button type="button" className={primaryButton} disabled={update.isPending}
          onClick={() => update.mutate({ id: trip.id, body: { ...(company ? { driver_id: driverId || undefined } : {}), driver_name: driverName.trim() || undefined, driver_phone: phone.trim() || undefined, helpers: toNumber(helpers), opening_km: toNumber(opening) ?? null, notes: notes.trim() || undefined } }, { onSuccess: onDone })}>
          {update.isPending ? "Saving…" : "Save trip"}
        </button>
      </div>
    </div>
  )
}

const PURPOSES: TripPurpose[] = ["DELIVERY", "PICKUP", "RETURN", "SERVICE", "OTHER"]
const MANUAL_MODES: Array<{ value: TransportMode; label: string }> = [{ value: "COMPANY", label: "Company vehicle" }, { value: "TWO_FOUR_WHEELER", label: "2/4-wheeler" }, { value: "TRANSPORTER", label: "Transporter" }]

/** A trip without a challan (pickup, return load, service run), so the odometer chain has no gaps. */
export function NewTripSheet({ open, onOpenChange, onCreated }: { open: boolean; onOpenChange: (open: boolean) => void; onCreated: (trip: Trip) => void }) {
  const vehicles = useVehicles(open)
  const drivers = useDrivers(open)
  const { create } = useTripMutations()
  const [purpose, setPurpose] = useState<TripPurpose>("PICKUP")
  const [mode, setMode] = useState<TransportMode>("COMPANY")
  const [vehicleId, setVehicleId] = useState<string | null>(null)
  const [vehicleNo, setVehicleNo] = useState("")
  const [driverId, setDriverId] = useState<string | null>(null)
  const [driverName, setDriverName] = useState("")
  const [helpers, setHelpers] = useState("")
  const [date, setDate] = useState(todayIst())
  const [opening, setOpening] = useState("")
  const [notes, setNotes] = useState("")
  const [touched, setTouched] = useState(false)
  useEffect(() => {
    if (!open) return
    setPurpose("PICKUP"); setMode("COMPANY"); setVehicleId(null); setVehicleNo(""); setDriverId(null); setDriverName(""); setHelpers(""); setDate(todayIst()); setOpening(""); setNotes(""); setTouched(false); create.reset()
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  const fleet = useMemo(() => (vehicles.data?.items || []).filter((row) => row.active && canTrip(row.vehicle_type) && vehicleFitsMode(row.vehicle_type, mode)), [vehicles.data, mode])
  const vehicle = (vehicles.data?.items || []).find((row) => row.id === vehicleId) || null
  const driverOptions = (drivers.data?.items || []).filter((row) => row.active).map((row) => ({ value: row.id, label: row.name, sub: row.phone || undefined }))
  const transporter = mode === "TRANSPORTER"
  const errors: string[] = []
  if (transporter ? !vehicleNo.trim() : !vehicleId) errors.push(transporter ? "Type the vehicle number." : "Pick the vehicle.")
  if (transporter ? !driverName.trim() : mode === "COMPANY" && !driverId) errors.push(transporter ? "Type the driver's name." : "Pick the driver.")
  if (!date) errors.push("Pick the trip date.")
  if (opening && vehicle?.last_odometer_km != null && Number(opening) < vehicle.last_odometer_km) errors.push(`Opening km is below the last reading (${km(vehicle.last_odometer_km)}).`)
  // One open trip per vehicle: the server refuses a second one (409), so say it here first.
  if (!transporter && vehicle?.open_trip) errors.push(`${vehicle.vehicle_no} already has open trip ${vehicle.open_trip.trip_no}. Close it with its closing km first.`)
  const pickVehicle = (id: string | null) => {
    setVehicleId(id)
    const row = (vehicles.data?.items || []).find((candidate) => candidate.id === id)
    setOpening(row?.last_odometer_km != null ? String(row.last_odometer_km) : "")
    if (row?.default_driver_id && !driverId) setDriverId(row.default_driver_id)
  }
  const save = () => {
    setTouched(true)
    if (errors.length) return
    create.mutate({
      purpose, mode, trip_date: date, helpers: toNumber(helpers), notes: notes.trim() || undefined, opening_km: toNumber(opening),
      ...(transporter ? { vehicle_no: normaliseVehicleNo(vehicleNo), driver_name: driverName.trim() } : { vehicle_id: vehicleId || undefined, driver_id: driverId || undefined }),
    }, { onSuccess: (trip) => { onOpenChange(false); onCreated(trip) } })
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title="New trip without a challan" description="Pickups, return loads and service runs, so the odometer has no gaps. The cost stays on the vehicle." testId="new-trip"
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button><button type="button" className={primaryButton} disabled={create.isPending} onClick={save} data-testid="new-trip-save">{create.isPending ? "Saving…" : "Open trip"}</button></div>}>
      <div className="space-y-4">
        <div className="space-y-1"><p className="text-[12.5px] font-semibold text-muted-foreground">Purpose</p>
          <Segmented<TripPurpose> kind="choice" label="Purpose" value={purpose} onChange={setPurpose} options={PURPOSES.map((value) => ({ value, label: PURPOSE_LABEL[value] }))} /></div>
        <div className="space-y-1"><p className="text-[12.5px] font-semibold text-muted-foreground">Vehicle</p>
          <Segmented<TransportMode> kind="choice" label="Vehicle kind" value={mode} onChange={(value) => { setMode(value); setVehicleId(null); setVehicleNo(""); setDriverId(null); setDriverName("") }} options={MANUAL_MODES} /></div>
        <div className="grid gap-3 sm:grid-cols-2">
          {transporter ? (
            <>
              <Field label="Vehicle no." htmlFor="new-trip-vehicle-no" required><input id="new-trip-vehicle-no" className={cn(inputClass, "uppercase")} value={vehicleNo} onChange={(event) => setVehicleNo(event.target.value.toUpperCase())} onBlur={(event) => event.target.value && setVehicleNo(normaliseVehicleNo(event.target.value))} /></Field>
              <Field label="Driver name" htmlFor="new-trip-driver-name" required><input id="new-trip-driver-name" className={inputClass} value={driverName} onChange={(event) => setDriverName(event.target.value)} /></Field>
            </>
          ) : (
            <>
              <Field label="Vehicle" htmlFor="new-trip-vehicle" required error={vehicle?.open_trip ? `Has open trip ${vehicle.open_trip.trip_no}. A vehicle has one open trip at a time.` : null}>
                <SearchSelect id="new-trip-vehicle" ariaLabel="Vehicle" value={vehicleId} onChange={pickVehicle} options={fleet.map(vehicleOption)} placeholder="Search vehicle no." emptyText="No vehicle of this kind in the master." />
              </Field>
              <Field label="Driver" htmlFor="new-trip-driver" required={mode === "COMPANY"}>
                <SearchSelect id="new-trip-driver" ariaLabel="Driver" value={driverId} onChange={setDriverId} options={driverOptions} placeholder="Search driver" />
              </Field>
            </>
          )}
          <Field label="Trip date" htmlFor="new-trip-date" required><input id="new-trip-date" type="date" max={todayIst()} className={inputClass} value={date} onChange={(event) => setDate(event.target.value)} /></Field>
          <Field label="Opening km" htmlFor="new-trip-open" hint={vehicle?.last_odometer_km != null ? `Last reading ${km(vehicle.last_odometer_km)}` : undefined}><NumberInput id="new-trip-open" value={opening} onChange={setOpening} suffix="km" step="0.1" /></Field>
          <Field label="Helpers" htmlFor="new-trip-helpers"><NumberInput id="new-trip-helpers" value={helpers} onChange={setHelpers} step="1" inputMode="numeric" placeholder="0" /></Field>
          <Field label="Notes" htmlFor="new-trip-notes"><input id="new-trip-notes" className={inputClass} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="e.g. Pick up reels from Vapi" /></Field>
        </div>
        {touched && errors.length ? <Notice tone="error">{errors.join(" ")}</Notice> : null}
        {create.isError ? <Notice tone="error">{apiError(create.error)}</Notice> : null}
      </div>
    </Sheet>
  )
}
