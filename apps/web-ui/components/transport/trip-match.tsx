"use client"

/**
 * Gate goods-out: the open trip that matches the vehicle no. the watchman typed (R3, 29 Nov 2026).
 * "Trip TR/26/0412 · 2 challans" when it matches; an amber "No open trip for this vehicle" when it does not.
 * Never holds the truck. Saving goods-out for a number with no open trip is recorded (BFF → transport
 * gate-sightings): Transport and the plant head are told once a day and see it on the Trips desk. An inline hint as
 * the watchman types, so it is not repeated in the corner banner (data-no-mirror).
 */
import { AlertTriangle, LoaderCircle, Route } from "lucide-react"
import { useEffect, useState } from "react"

import { useTripMatch } from "@/hooks/use-transport"
import { kg } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

export function TripMatch({ vehicleNo, className, testId = "gate-trip-match" }: { vehicleNo: string | null | undefined; className?: string; testId?: string }) {
  const [typed, setTyped] = useState(String(vehicleNo || ""))
  // Wait for the watchman to stop typing before asking.
  useEffect(() => { const timer = window.setTimeout(() => setTyped(String(vehicleNo || "")), 450); return () => window.clearTimeout(timer) }, [vehicleNo])
  const key = typed.toUpperCase().replace(/[^A-Z0-9]/g, "")
  const query = useTripMatch(typed)
  if (key.length < 6) return null
  if (query.isLoading) return <p className={cn("flex items-center gap-1.5 text-[12.5px] text-muted-foreground", className)} role="status" data-testid={testId} data-no-mirror><LoaderCircle className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />Looking for this vehicle&apos;s trip…</p>
  // A failed lookup (no access, network) says nothing rather than a false "no trip".
  if (query.isError) return null
  const trips = query.data || []
  if (!trips.length) {
    return (
      <p className={cn("flex items-start gap-1.5 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[13px] font-semibold text-signal-amber-ink", className)} role="status" data-testid={testId} data-no-mirror>
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />No open trip for this vehicle. Let it go: on Gone out, Transport is told so they can check it.
      </p>
    )
  }
  return (
    <div className={cn("space-y-1 rounded-lg border border-signal-emerald-line bg-signal-emerald-soft px-3 py-2 text-[13px] text-signal-emerald-ink", className)} role="status" data-testid={testId} data-no-mirror>
      {trips.map((trip) => (
        <p key={trip.id} className="flex items-start gap-1.5">
          <Route className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span><span className="font-semibold">Trip {trip.trip_no} · {trip.challans?.length ?? 0} challan{(trip.challans?.length ?? 0) === 1 ? "" : "s"}</span>
            {trip.challans?.length ? <span className="text-foreground/80"> · {trip.challans.map((row) => `${row.dispatch_ref || "challan"}${row.customer_name ? ` ${row.customer_name}` : ""}`).join(", ")} · {kg(trip.total_kg)}</span> : null}
            {trip.driver_name ? <span className="text-foreground/80"> · {trip.driver_name}</span> : null}
          </span>
        </p>
      ))}
    </div>
  )
}
