"use client"

/** Transport hooks (R3, 29 Nov 2026): masters, trips, fuel, maintenance, driver pay and reports, per active plant. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { useAuth } from "@/context/AuthContext"
import {
  transportApi,
  type DriverInput, type DriverPaymentInput, type FuelFilters, type FuelInput, type FuelStationInput, type LinkChallanInput, type MaintenanceFilters,
  type MaintenanceInput, type ManualTripInput, type ReportKey, type ReportParams, type StationPaymentInput, type TransporterInput,
  type TripCloseInput, type TripFilters, type TripPatchInput, type TyreOpeningRow, type VehicleInput,
} from "@/lib/api-transport"

export const TRANSPORT_KEY = ["transport"] as const
const STALE = 30_000

function usePlant() {
  const { activePlant } = useAuth()
  return activePlant
}

/** Invalidate every transport query (and the dispatch pages that show trip links) after a change. */
function useRefresh() {
  const client = useQueryClient()
  return (...parts: string[]) => {
    if (!parts.length) return client.invalidateQueries({ queryKey: TRANSPORT_KEY })
    return Promise.all(parts.map((part) => client.invalidateQueries({ queryKey: [...TRANSPORT_KEY, part] })))
  }
}

// ── Masters ────────────────────────────────────────────────────────────────────────────────────
export function useVehicles(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "vehicles", plant], queryFn: () => transportApi.vehicles(), enabled: enabled && Boolean(plant), staleTime: STALE })
}
export function useVehicle(id: string | null | undefined) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "vehicles", plant, "one", id], queryFn: () => transportApi.vehicle(String(id)), enabled: Boolean(plant && id) })
}
export function useVehicleOpenTrip(vehicleId: string | null | undefined) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "trips", plant, "open-for", vehicleId], queryFn: () => transportApi.openTrip(String(vehicleId)), enabled: Boolean(plant && vehicleId), staleTime: 10_000 })
}
export function useVehicleTyres(vehicleId: string | null | undefined) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "tyres", plant, vehicleId], queryFn: () => transportApi.tyres(String(vehicleId)), enabled: Boolean(plant && vehicleId) })
}
export function useDrivers(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "drivers", plant], queryFn: () => transportApi.drivers(), enabled: enabled && Boolean(plant), staleTime: STALE })
}
export function useTransporters(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "transporters", plant], queryFn: () => transportApi.transporters(), enabled: enabled && Boolean(plant), staleTime: STALE })
}
export function useFuelStations(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "stations", plant], queryFn: () => transportApi.stations(), enabled: enabled && Boolean(plant), staleTime: STALE })
}
export function useStationLedger(stationId: string | null | undefined, range: { from?: string; to?: string }) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "stations", plant, "ledger", stationId, range], queryFn: () => transportApi.stationLedger(String(stationId), range), enabled: Boolean(plant && stationId), placeholderData: keepPreviousData })
}

export function useMasterMutations() {
  const refresh = useRefresh()
  const saveVehicle = useMutation({
    mutationFn: ({ id, body }: { id?: string; body: VehicleInput }) => (id ? transportApi.updateVehicle(id, body) : transportApi.createVehicle(body)),
    onSuccess: () => refresh("vehicles"),
  })
  const saveDriver = useMutation({
    mutationFn: ({ id, body }: { id?: string; body: DriverInput }) => (id ? transportApi.updateDriver(id, body) : transportApi.createDriver(body)),
    onSuccess: () => refresh("drivers", "vehicles"),
  })
  const saveTransporter = useMutation({
    mutationFn: ({ id, body }: { id?: string; body: TransporterInput }) => (id ? transportApi.updateTransporter(id, body) : transportApi.createTransporter(body)),
    onSuccess: () => refresh("transporters"),
  })
  const saveStation = useMutation({
    mutationFn: ({ id, body }: { id?: string; body: FuelStationInput }) => (id ? transportApi.updateStation(id, body) : transportApi.createStation(body)),
    onSuccess: () => refresh("stations"),
  })
  const stationPayment = useMutation({
    mutationFn: ({ id, body }: { id: string; body: StationPaymentInput }) => transportApi.stationPayment(id, body),
    onSuccess: () => refresh("stations"),
  })
  const tyresOpening = useMutation({
    mutationFn: ({ id, rows }: { id: string; rows: TyreOpeningRow[] }) => transportApi.tyresOpening(id, rows),
    onSuccess: () => refresh("tyres", "vehicles"),
  })
  return { saveVehicle, saveDriver, saveTransporter, saveStation, stationPayment, tyresOpening }
}

// ── Trips ──────────────────────────────────────────────────────────────────────────────────────
export function useTrips(filters: TripFilters, enabled = true) {
  const plant = usePlant()
  return useQuery({
    queryKey: [...TRANSPORT_KEY, "trips", plant, "list", filters],
    queryFn: () => transportApi.trips(filters),
    enabled: enabled && Boolean(plant),
    placeholderData: keepPreviousData,
    refetchInterval: filters.status === "OPEN" ? 60_000 : false,
  })
}
export function useTrip(id: string | null | undefined) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "trips", plant, "one", id], queryFn: () => transportApi.trip(String(id)), enabled: Boolean(plant && id) })
}
/** Open trip(s) for a vehicle number typed at the gate. */
export function useTripMatch(vehicleNo: string) {
  const plant = usePlant()
  const key = vehicleNo.toUpperCase().replace(/[^A-Z0-9]/g, "")
  return useQuery({ queryKey: [...TRANSPORT_KEY, "trips", plant, "match", key], queryFn: () => transportApi.matchTrips(key), enabled: Boolean(plant && plant !== "ALL" && key.length >= 6), staleTime: 15_000, retry: false })
}

/** Sealed challans whose trip link failed or waits for a vehicle not in the master (Trips desk). */
export function useUnlinkedChallans(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "trips", plant, "unlinked"], queryFn: () => transportApi.unlinked(), enabled: enabled && Boolean(plant), staleTime: STALE, refetchInterval: 120_000 })
}
/** Vehicles the gate saw go out today or yesterday with no open trip (Trips desk). */
export function useGateSightings(enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "trips", plant, "sightings"], queryFn: () => transportApi.gateSightings(), enabled: enabled && Boolean(plant), staleTime: STALE, refetchInterval: 120_000 })
}

export function useTripMutations() {
  const refresh = useRefresh()
  const client = useQueryClient()
  const after = () => Promise.all([refresh("trips", "vehicles", "reports", "pay"), client.invalidateQueries({ queryKey: ["dispatch"] })])
  const create = useMutation({ mutationFn: (body: ManualTripInput) => transportApi.createTrip(body), onSuccess: after })
  const close = useMutation({ mutationFn: ({ id, body }: { id: string; body: TripCloseInput }) => transportApi.closeTrip(id, body), onSuccess: after })
  const update = useMutation({ mutationFn: ({ id, body }: { id: string; body: TripPatchInput }) => transportApi.updateTrip(id, body), onSuccess: after })
  const voidTrip = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => transportApi.voidTrip(id, reason), onSuccess: after })
  // Retry as it is (a string), or link with a picked vehicle / trip action / closing km (Unlinked challans).
  const attachDispatch = useMutation({
    mutationFn: (arg: string | { dispatchId: string; body: LinkChallanInput }) =>
      typeof arg === "string" ? transportApi.attachDispatch(arg) : transportApi.attachDispatch(arg.dispatchId, arg.body),
    onSuccess: () => Promise.all([after(), client.invalidateQueries({ queryKey: ["dispatch-by-job"] })]),
  })
  return { create, close, update, voidTrip, attachDispatch }
}

// ── Fuel ───────────────────────────────────────────────────────────────────────────────────────
export function useFuel(filters: FuelFilters) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "fuel", plant, filters], queryFn: () => transportApi.fuel(filters), enabled: Boolean(plant), placeholderData: keepPreviousData })
}
export function useFuelMutations() {
  const refresh = useRefresh()
  const after = () => refresh("fuel", "stations", "vehicles", "reports")
  const create = useMutation({ mutationFn: (body: FuelInput) => transportApi.createFuel(body), onSuccess: after })
  const update = useMutation({ mutationFn: ({ id, body }: { id: string; body: Partial<FuelInput> }) => transportApi.updateFuel(id, body), onSuccess: after })
  const voidEntry = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => transportApi.voidFuel(id, reason), onSuccess: after })
  return { create, update, voidEntry }
}

// ── Maintenance ────────────────────────────────────────────────────────────────────────────────
export function useMaintenance(filters: MaintenanceFilters, enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "maintenance", plant, filters], queryFn: () => transportApi.maintenance(filters), enabled: enabled && Boolean(plant), placeholderData: keepPreviousData })
}
export function useMaintenanceMutations() {
  const refresh = useRefresh()
  const after = () => refresh("maintenance", "tyres", "vehicles", "reports")
  const create = useMutation({ mutationFn: (body: MaintenanceInput) => transportApi.createMaintenance(body), onSuccess: after })
  const update = useMutation({ mutationFn: ({ id, body }: { id: string; body: Partial<MaintenanceInput> }) => transportApi.updateMaintenance(id, body), onSuccess: after })
  const voidEvent = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => transportApi.voidMaintenance(id, reason), onSuccess: after })
  return { create, update, voidEvent }
}

// ── Driver pay ─────────────────────────────────────────────────────────────────────────────────
export function useDriverPay(month: string) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "pay", plant, month], queryFn: () => transportApi.driverPay(month), enabled: Boolean(plant && month), placeholderData: keepPreviousData })
}
export function useDriverPayments(params: { driver_id?: string; month?: string }, enabled = true) {
  const plant = usePlant()
  return useQuery({ queryKey: [...TRANSPORT_KEY, "pay", plant, "payments", params], queryFn: () => transportApi.driverPayments(params), enabled: enabled && Boolean(plant) })
}
export function useDriverPayMutations() {
  const refresh = useRefresh()
  const create = useMutation({ mutationFn: (body: DriverPaymentInput) => transportApi.createDriverPayment(body), onSuccess: () => refresh("pay", "reports") })
  const voidPayment = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => transportApi.voidDriverPayment(id, reason), onSuccess: () => refresh("pay", "reports") })
  return { create, voidPayment }
}

// ── Reports ────────────────────────────────────────────────────────────────────────────────────
export function useTransportReport<Row>(key: ReportKey, params: ReportParams, enabled = true) {
  const plant = usePlant()
  return useQuery({
    queryKey: [...TRANSPORT_KEY, "reports", plant, key, params],
    queryFn: () => transportApi.report<Row>(key, params),
    enabled: enabled && Boolean(plant),
    placeholderData: keepPreviousData,
  })
}
