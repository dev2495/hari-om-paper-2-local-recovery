"use client"

/**
 * Trips desk panels (review 29 Nov 2026):
 * - Unlinked challans: sealed challans whose trip link FAILED, or that wait for a company vehicle typed by number
 *   that is not in the vehicle master (PENDING_VEHICLE). Transport picks or adds the vehicle, joins its open trip or
 *   closes it (closing km) and starts a new one, or retries as it is. Dispatch was never held for this.
 * - Gate sightings: the gate saw a vehicle go out with no open trip (told once a day; the truck was not held).
 * - Expenses to add: trips a challan closed with "Start a new trip"; their expenses are added here once.
 */
import { AlertTriangle, CarFront, Link2, Plus, Receipt, RotateCcw, ShieldAlert } from "lucide-react"
import { useMemo, useState } from "react"

import { Chip } from "@/components/inventory/stock-ui"
import { vehicleOption } from "@/components/transport/challan-transport"
import { VehicleFormSheet } from "@/components/transport/master-forms"
import { TripCloseForm } from "@/components/transport/trip-close-form"
import { Field, Notice, NumberInput, SearchSelect, apiError, primaryButton, secondaryButton, toNumber, useTransportAccess } from "@/components/transport/transport-ui"
import { useGateSightings, useTrips, useTripMutations, useUnlinkedChallans, useVehicles } from "@/hooks/use-transport"
import type { Trip, UnlinkedChallan, Vehicle } from "@/lib/api-transport"
import { LONG_TRIP_KM, MODE_LABEL, canTrip, day, dayTime, kg, km, vehicleKey } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const panel = "rounded-2xl border bg-card shadow-[var(--shadow-premium)]"

export function UnlinkedChallansPanel({ canLink }: { canLink: boolean }) {
  const query = useUnlinkedChallans()
  const vehicles = useVehicles()
  const items = query.data?.items || []
  if (query.isLoading || (!items.length && !query.isError)) return null
  return (
    <section id="unlinked" className={cn(panel, "scroll-mt-24 border-signal-amber-line")} aria-labelledby="unlinked-title" data-testid="unlinked-challans">
      <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border px-4 py-3">
        <h2 id="unlinked-title" className="flex items-center gap-2 text-[15px] font-semibold text-foreground">
          <Link2 className="h-4 w-4 text-signal-amber-ink" aria-hidden="true" />Unlinked challans ({items.length})
        </h2>
        <p className="text-[12.5px] text-muted-foreground">Sealed and gone, but not on a trip yet. Link each one so its kg and cost count.</p>
      </header>
      {query.isError ? <p className="px-4 py-3 text-[13px] text-signal-rose-ink">The unlinked challans did not load. {apiError(query.error)}</p> : (
        <ul className="divide-y divide-border">
          {items.map((row) => <UnlinkedRow key={row.dispatch_id} row={row} vehicles={vehicles.data?.items || []} canLink={canLink} />)}
        </ul>
      )}
    </section>
  )
}

function UnlinkedRow({ row, vehicles, canLink }: { row: UnlinkedChallan; vehicles: Vehicle[]; canLink: boolean }) {
  const access = useTransportAccess()
  const { attachDispatch } = useTripMutations()
  const companyLike = row.mode === "COMPANY" || row.mode === "TWO_FOUR_WHEELER"
  const fleet = useMemo(() => vehicles.filter((vehicle) => vehicle.active && canTrip(vehicle.vehicle_type)), [vehicles])
  const typedMatch = row.vehicle_no ? fleet.find((vehicle) => vehicleKey(vehicle.vehicle_no) === vehicleKey(row.vehicle_no)) : undefined
  const [open, setOpen] = useState(false)
  const [vehicleId, setVehicleId] = useState<string | null>(row.vehicle_id || typedMatch?.id || null)
  const [startNew, setStartNew] = useState(false)
  const [closingKm, setClosingKm] = useState("")
  const [confirmLong, setConfirmLong] = useState(false)
  const [adding, setAdding] = useState(false)
  const [done, setDone] = useState("")
  const vehicle = fleet.find((candidate) => candidate.id === vehicleId) || null
  const openTrip = vehicle?.open_trip || null
  const pending = row.status === "PENDING_VEHICLE"
  const typedKm = toNumber(closingKm)
  const needsKm = Boolean(openTrip && startNew)
  const errors: string[] = []
  if (!vehicleId) errors.push("Pick the vehicle, or add it to the master.")
  if (needsKm && !(typedKm != null && typedKm > 0)) errors.push(`Type the closing km of ${openTrip?.trip_no}.`)
  const link = () => {
    if (errors.length) return
    attachDispatch.mutate({ dispatchId: row.dispatch_id, body: {
      vehicle_id: vehicleId || undefined, trip_action: needsKm ? "NEW" : "JOIN",
      ...(needsKm && typedKm != null ? { previous_closing_km: typedKm, previous_confirm_long: confirmLong || undefined } : {}),
    } }, { onSuccess: (result: any) => setDone(result?.transport_link?.trip_no ? `Linked to ${result.transport_link.trip_no}.` : "Linked.") })
  }
  if (done) return <li className="px-4 py-3 text-[13px] font-semibold text-signal-emerald-ink" role="status" data-testid="unlinked-done">{row.dispatch_ref || "Challan"}: {done}</li>
  return (
    <li className="space-y-2 px-4 py-3 text-[13px]" data-testid="unlinked-row">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold text-foreground">{row.dispatch_ref || "Challan"} · {row.customer_name || "Customer"} · <span className="tabular-nums">{kg(row.net_kg)}</span></p>
          <p className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1 text-[12.5px] text-muted-foreground">
            <span>{row.mode ? MODE_LABEL[row.mode] : "—"}</span>
            {row.vehicle_no ? <span className="inline-flex items-center gap-1"><CarFront className="h-3.5 w-3.5" aria-hidden="true" />{row.vehicle_no}</span> : null}
            {row.driver_name ? <span>{row.driver_name}{row.driver_phone ? ` · ${row.driver_phone}` : ""}</span> : null}
            <span>sealed {dayTime(row.sealed_at)}</span>
          </p>
        </div>
        <Chip tone={pending ? "amber" : "rose"} icon={AlertTriangle}>{pending ? "Vehicle not in the master" : "Link failed"}</Chip>
      </div>
      {!pending && row.error ? <p className="text-[12.5px] text-signal-rose-ink">{row.error}</p> : null}
      {canLink ? (
        <div className="flex flex-wrap gap-2">
          {companyLike ? (
            <button type="button" className={secondaryButton} aria-expanded={open} onClick={() => setOpen((value) => !value)} data-testid="unlinked-open">
              <Link2 className="h-4 w-4" aria-hidden="true" />{open ? "Hide" : "Link to a vehicle"}
            </button>
          ) : null}
          {!pending ? (
            <button type="button" className={secondaryButton} disabled={attachDispatch.isPending} onClick={() => attachDispatch.mutate(row.dispatch_id, { onSuccess: () => setDone("Linked.") })} data-testid="unlinked-retry">
              <RotateCcw className={cn("h-4 w-4", attachDispatch.isPending ? "animate-spin" : "")} aria-hidden="true" />Retry as it is
            </button>
          ) : null}
        </div>
      ) : <p className="text-[12.5px] text-muted-foreground">Transport, Dispatch or the plant head link it.</p>}
      {open && canLink ? (
        <div className="space-y-3 rounded-xl border border-border bg-[hsl(var(--surface-2))] p-3" data-testid="unlinked-form">
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
            <Field label="Vehicle" htmlFor={`link-${row.dispatch_id}-vehicle`} required hint={pending && row.vehicle_no && !typedMatch ? `${row.vehicle_no} was typed on the challan.` : undefined}>
              <SearchSelect id={`link-${row.dispatch_id}-vehicle`} ariaLabel="Vehicle" value={vehicleId} onChange={(id) => { setVehicleId(id); setStartNew(false); setClosingKm("") }}
                options={fleet.map(vehicleOption)} placeholder="Search vehicle no." emptyText="Not in the master. Add it with Add vehicle." testId="unlinked-vehicle" />
            </Field>
            {access.can("masters") ? (
              <button type="button" className={secondaryButton} onClick={() => setAdding(true)} data-testid="unlinked-add-vehicle"><Plus className="h-4 w-4" aria-hidden="true" />Add vehicle</button>
            ) : null}
          </div>
          {vehicle ? (
            openTrip ? (
              <fieldset className="space-y-2">
                <legend className="text-[12.5px] font-semibold text-muted-foreground">{vehicle.vehicle_no} has open trip {openTrip.trip_no} (left {dayTime(openTrip.opened_at)})</legend>
                <label className="flex min-h-11 items-center gap-2 sm:min-h-8"><input type="radio" name={`link-${row.dispatch_id}-trip`} className="h-5 w-5 accent-[hsl(var(--primary))]" checked={!startNew} onChange={() => setStartNew(false)} />Join {openTrip.trip_no}</label>
                <label className="flex min-h-11 items-center gap-2 sm:min-h-8"><input type="radio" name={`link-${row.dispatch_id}-trip`} className="h-5 w-5 accent-[hsl(var(--primary))]" checked={startNew} onChange={() => setStartNew(true)} />It came back: close {openTrip.trip_no} and start a new trip</label>
                {startNew ? (
                  <div className="grid gap-2 sm:grid-cols-[minmax(0,220px)_minmax(0,1fr)] sm:items-end">
                    <Field label={`Closing km of ${openTrip.trip_no}`} htmlFor={`link-${row.dispatch_id}-km`} required>
                      <NumberInput id={`link-${row.dispatch_id}-km`} value={closingKm} onChange={setClosingKm} suffix="km" step="0.1" />
                    </Field>
                    {typedKm != null && vehicle.last_odometer_km != null && typedKm - vehicle.last_odometer_km > LONG_TRIP_KM ? (
                      <label className="flex min-h-11 items-center gap-2 text-[12.5px] font-semibold text-signal-amber-ink"><input type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={confirmLong} onChange={(event) => setConfirmLong(event.target.checked)} />Yes, that long trip is right.</label>
                    ) : null}
                  </div>
                ) : null}
              </fieldset>
            ) : <p className="text-[12.5px] text-foreground">Starts a new trip on {vehicle.vehicle_no}{vehicle.last_odometer_km != null ? ` from ${km(vehicle.last_odometer_km)} (last reading)` : ""}.</p>
          ) : null}
          {errors.length && (vehicleId || startNew) ? <p className="text-[12.5px] text-signal-rose-ink">{errors.join(" ")}</p> : null}
          {attachDispatch.isError ? <Notice tone="error">{apiError(attachDispatch.error)}</Notice> : null}
          <div className="flex justify-end">
            <button type="button" className={primaryButton} disabled={attachDispatch.isPending || Boolean(errors.length)} onClick={link} data-testid="unlinked-link">
              <Link2 className="h-4 w-4" aria-hidden="true" />{attachDispatch.isPending ? "Linking…" : "Link challan"}
            </button>
          </div>
        </div>
      ) : null}
      <VehicleFormSheet open={adding} onOpenChange={setAdding} existing={vehicles} initialNumber={row.vehicle_no || ""}
        onSaved={(saved) => { setVehicleId(saved.id); setAdding(false) }} />
    </li>
  )
}

export function GateSightingsPanel() {
  const query = useGateSightings()
  const items = query.data?.items || []
  if (!items.length) return null
  return (
    <section id="gate-sightings" className={cn(panel, "scroll-mt-24 border-signal-amber-line")} aria-labelledby="gate-sightings-title" data-testid="gate-sightings">
      <header className="border-b border-border px-4 py-3">
        <h2 id="gate-sightings-title" className="flex items-center gap-2 text-[15px] font-semibold text-foreground"><ShieldAlert className="h-4 w-4 text-signal-amber-ink" aria-hidden="true" />Gate: out with no open trip ({items.length})</h2>
        <p className="mt-0.5 text-[12.5px] text-muted-foreground">The truck was not held. If it carried our goods, link its challan or open its trip; the note clears once the vehicle has a trip that day.</p>
      </header>
      <ul className="divide-y divide-border">
        {items.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-[13px]" data-testid="gate-sighting">
            <span><span className="font-semibold">Gate saw {row.vehicle_no} go out with no open trip</span></span>
            <span className="text-[12.5px] text-muted-foreground">{day(row.day)} · {dayTime(row.seen_at)}{row.seen_by ? ` · ${row.seen_by}` : ""}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function ExpensesToAddPanel({ canEdit, onOpen }: { canEdit: boolean; onOpen: (id: string) => void }) {
  const query = useTrips({ status: "CLOSED", expenses_pending: true })
  const items: Trip[] = query.data?.items || []
  const [saved, setSaved] = useState<Record<string, boolean>>({})
  if (!items.length) return null
  return (
    <section className={panel} aria-labelledby="expenses-pending-title" data-testid="expenses-pending">
      <header className="border-b border-border px-4 py-3">
        <h2 id="expenses-pending-title" className="flex items-center gap-2 text-[15px] font-semibold text-foreground"><Receipt className="h-4 w-4 text-muted-foreground" aria-hidden="true" />Expenses to add ({items.length})</h2>
        <p className="mt-0.5 text-[12.5px] text-muted-foreground">These trips were closed from a challan (&ldquo;Start a new trip&rdquo;) with their closing km. Add the toll, unloading, food and incentive once.</p>
      </header>
      <ul className="divide-y divide-border">
        {items.map((trip) => (
          <li key={trip.id} className="space-y-2 px-4 py-3" data-testid="expenses-pending-trip">
            <p className="text-[13px]">
              <button type="button" className="inline-flex min-h-11 items-center font-semibold underline-offset-2 hover:underline sm:min-h-8" onClick={() => onOpen(trip.id)}>{trip.trip_no}</button>
              {" "}· {trip.vehicle_no} · {trip.driver_name || "No driver"} · {km(trip.actual_km)} · {trip.challans.length} challan{trip.challans.length === 1 ? "" : "s"}
            </p>
            {saved[trip.id] ? <p className="text-[12.5px] font-semibold text-signal-emerald-ink" role="status">Expenses saved.</p>
              : canEdit ? <TripCloseForm trip={trip} expensesOnly idPrefix={`exp-${trip.id}`} defaultIncentive={null}
                onDone={() => setSaved((current) => ({ ...current, [trip.id]: true }))} /> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
