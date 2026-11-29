/**
 * Transport module API (R3, 29 Nov 2026), typed from orchestration/TRANSPORT_CONTRACT.md.
 * Every call goes to the BFF at /api/transport/... (proxied to production-service /transport/...).
 * The plant header (X-Plant-ID) is added by the shared axios instance in lib/api.ts.
 * Money is a number with 2 decimals, km up to 1 decimal, dates are YYYY-MM-DD, timestamps ISO UTC.
 */
import { api } from "@/lib/api"

// ── Shared words ───────────────────────────────────────────────────────────────────────────────
export type VehicleType = "TEMPO" | "TRUCK" | "TWO_WHEELER" | "FOUR_WHEELER" | "FORKLIFT" | "OTHER"
export type FuelType = "DIESEL" | "CNG" | "PETROL" | "ELECTRIC" | "NONE"
export type FuelUnit = "L" | "kg" | "kWh" | null
export type DocType = "INSURANCE" | "PUC" | "FITNESS" | "PERMIT" | "ROAD_TAX" | "RC"
export type TransportMode = "COMPANY" | "TRANSPORTER" | "TWO_FOUR_WHEELER" | "CUSTOMER_PICKUP"
export type TripPurpose = "DELIVERY" | "PICKUP" | "RETURN" | "SERVICE" | "OTHER"
export type TripStatus = "OPEN" | "CLOSED" | "VOID"
export type TripFlag = "PREVIOUS_DAY_OPEN" | "KM_OVER_ROUTE" | "AWAITING_KM_24H" | "OPENING_GAP" | "EXPENSES_PENDING"
export type PaidBy = "CASH" | "ACCOUNT" | "OTHER"
export type MaintenanceType = "REGULAR_SERVICE" | "SPARE_CHANGE" | "BREAKDOWN" | "OTHER" | "EXPENSE"
export type ExpenseCategory = "FASTAG" | "INSURANCE" | "ROAD_TAX" | "PERMIT" | "PUC" | "FINE" | "WASHING" | "OTHER"
export type SpareType = "TYRE" | "BATTERY" | "OTHER"
export type DriverPaymentKind = "ADVANCE" | "ALLOWANCE" | "FIXED_PAY" | "OTHER"
export type RecordStatus = "ACTIVE" | "VOID" | string

export type ListResponse<T> = { items: T[]; total: number }

// ── Masters ────────────────────────────────────────────────────────────────────────────────────
export type VehicleDocument = { doc_type: DocType; number: string | null; valid_till: string | null }
export type OpenTripRef = { id: string; trip_no: string; opened_at: string | null; challan_count: number }
export type NextService = { due_km: number | null; due_date: string | null; overdue: boolean }
export type ExpiringDocument = { doc_type: DocType; valid_till: string; days_left: number }

export type Vehicle = {
  id: string
  plant_id: string
  /** Stored normalised: "GJ-15AV-7527". */
  vehicle_no: string
  vehicle_type: VehicleType
  make: string | null
  model: string | null
  body_size: string | null
  capacity_kg: number | null
  fuel_type: FuelType
  /** Derived by the server from fuel_type. */
  fuel_unit: FuelUnit
  default_driver_id: string | null
  default_driver_name: string | null
  opening_odometer_km: number | null
  opening_odometer_date: string | null
  service_interval_km: number | null
  service_interval_months: number | null
  tyre_positions: string[]
  documents: VehicleDocument[]
  notes: string | null
  active: boolean
  // computed (read only)
  last_odometer_km: number | null
  open_trip: OpenTripRef | null
  next_service: NextService | null
  expiring_documents: ExpiringDocument[]
}
export type VehicleInput = Partial<Pick<Vehicle,
  "vehicle_no" | "vehicle_type" | "make" | "model" | "body_size" | "capacity_kg" | "fuel_type" | "default_driver_id" |
  "opening_odometer_km" | "opening_odometer_date" | "service_interval_km" | "service_interval_months" | "tyre_positions" | "documents" | "notes" | "active">>

export type Driver = {
  id: string; name: string; phone: string | null; licence_no: string | null; licence_valid_till: string | null
  employee_code: string | null; default_incentive: number | null; active: boolean
}
export type DriverInput = Partial<Omit<Driver, "id">>

export type Transporter = {
  id: string; name: string; phone: string | null; contact_person: string | null; gstin: string | null; usual_rate_note: string | null; active: boolean
}
export type TransporterInput = Partial<Omit<Transporter, "id">>

export type FuelStation = {
  id: string; name: string; has_account: boolean; opening_balance: number | null; active: boolean
  /** Computed when has_account. */
  balance?: number | null
}
export type FuelStationInput = Partial<Omit<FuelStation, "id" | "balance">>

export type StationLedgerRow = { date: string; kind: "FILL" | "PAYMENT"; ref: string | null; qty: number | null; amount: number; balance: number }
export type StationPaymentInput = { date: string; amount: number; ref?: string; note?: string }

// ── Challan transport block (dispatch snapshot) ────────────────────────────────────────────────
export type ChallanTransport = {
  mode: TransportMode
  vehicle_id?: string | null
  vehicle_no: string
  driver_id?: string | null
  driver_name?: string | null
  driver_phone?: string | null
  helpers?: number | null
  transporter_id?: string | null
  transporter_name?: string | null
  transporter_phone?: string | null
  lr_no?: string | null
  freight_amount?: number | null
  /** Default JOIN the vehicle's open trip. NEW closes the open trip with previous_closing_km first. */
  trip_action?: "JOIN" | "NEW"
  /** "Start a new trip": the closing km of the vehicle's open trip, typed on the challan. */
  previous_closing_km?: number | null
  previous_confirm_long?: boolean | null
  /** The open trip's no., opening km and whether it carries a challan, kept beside the typed km so the seal check
   * can refuse the same km again (a trip carrying a challan may not close at 0 km from a challan). */
  previous_trip_no?: string | null
  previous_opening_km?: number | null
  previous_carries_challan?: boolean | null
}
/**
 * Written by the server at seal (the seal itself never fails): LINKED with its trip, FAILED with the reason, or
 * PENDING_VEHICLE when a company vehicle typed by number is not in the vehicle master yet.
 */
export type TransportLink = {
  status: "LINKED" | "FAILED" | "PENDING_VEHICLE" | string
  error?: string | null; trip_id?: string | null; trip_no?: string | null; vehicle_no?: string | null; closed_trip_no?: string | null
}
/** GET /trips/unlinked: a sealed challan whose trip link failed or waits for a vehicle. */
export type UnlinkedChallan = {
  dispatch_id: string; dispatch_ref: string | null; job_card_no: string | null; date: string | null; sealed_at: string | null
  customer_name: string | null; net_kg: number | null; mode: TransportMode | null; vehicle_id: string | null; vehicle_no: string | null
  driver_name: string | null; driver_phone: string | null; transporter_name: string | null; status: "FAILED" | "PENDING_VEHICLE"; error: string | null
}
export type LinkChallanInput = { vehicle_id?: string; trip_action?: "JOIN" | "NEW"; previous_closing_km?: number; previous_confirm_long?: boolean }
/** GET /gate-sightings: the gate saw this vehicle go out with no open trip. */
export type GateSighting = { id: string; vehicle_no: string; day: string; seen_at: string; seen_by: string | null; gate_entry_id: string | null }

// ── Trips ──────────────────────────────────────────────────────────────────────────────────────
export type TripChallan = { dispatch_id: string; dispatch_ref: string | null; customer_id: string | null; customer_name: string | null; net_kg: number; lr_no?: string | null; freight_amount?: number | null }
export type TripCost = { running: number; full: number; per_kg_running: number | null; per_kg_full: number | null }
export type TripHistory = { at: string; by: string; by_name?: string | null; action: string; note: string | null }

export type Trip = {
  id: string
  /** "TR/26/0412": per plant, FY from 1 April, 4-digit serial. */
  trip_no: string
  plant_id: string
  mode: TransportMode
  purpose: TripPurpose
  status: TripStatus
  vehicle_id: string | null
  vehicle_no: string | null
  vehicle_type: VehicleType | null
  fuel_type: FuelType | null
  driver_id: string | null
  driver_name: string | null
  driver_phone: string | null
  helpers: number | null
  transporter_id: string | null
  transporter_name: string | null
  transporter_phone: string | null
  lr_no: string | null
  trip_date: string
  opened_at: string | null
  closed_at: string | null
  closed_by: string | null
  opening_km: number | null
  closing_km: number | null
  actual_km: number | null
  /** 2 × max(route_km of its customers); null if unknown. */
  route_km: number | null
  /** opening_km − previous trip's closing_km, if > 0. */
  unlogged_km_before: number | null
  toll: number | null
  road_tax: number | null
  unloading: number | null
  food: number | null
  misc: number | null
  incentive: number | null
  helper_pay: number | null
  freight_amount: number | null
  transporter_bill_no: string | null
  /** toll + road_tax + unloading + food + misc + incentive + helper_pay */
  expenses_total: number | null
  challans: TripChallan[]
  /** Every LR on a hired truck (one per challan). */
  lr_nos?: string[]
  total_kg: number
  flags: TripFlag[]
  cost: TripCost | null
  notes: string | null
  history: TripHistory[]
}
/** GET /vehicles/{id}/open-trip: the trip summary, or null. Typed loosely: the challan reads only these. */
export type OpenTripSummary = Pick<Trip, "id" | "trip_no"> & Partial<Pick<Trip, "opened_at" | "trip_date" | "opening_km" | "driver_name" | "challans" | "total_kg" | "flags" | "vehicle_no">> & { challan_count?: number }

export type TripFilters = {
  status?: "OPEN" | "CLOSED" | "ALL"
  vehicle_id?: string
  mode?: TransportMode
  purpose?: TripPurpose
  from?: string
  to?: string
  q?: string
  awaiting_km?: boolean
  expenses_pending?: boolean
}
export type ManualTripInput = {
  purpose: TripPurpose
  mode: TransportMode
  vehicle_id?: string
  vehicle_no?: string
  driver_id?: string
  driver_name?: string
  helpers?: number
  trip_date: string
  opening_km?: number
  notes?: string
}
export type TripCloseInput = {
  opening_km?: number | null
  closing_km?: number | null
  toll?: number
  road_tax?: number
  unloading?: number
  food?: number
  misc?: number
  incentive?: number
  helper_pay?: number
  helpers?: number
  freight_amount?: number
  transporter_bill_no?: string
  notes?: string
  /** Needed when actual km is over 1,500. */
  confirm_long?: boolean
  /** Needed when a trip that carries a challan closes at its opening km ("The vehicle did not move"). */
  confirm_no_move?: boolean
  /** Hired truck: each challan's LR no. and freight; the trip freight is their sum. */
  challans?: Array<{ dispatch_id: string; lr_no?: string | null; freight_amount?: number | null }>
}
export type TripPatchInput = Partial<TripCloseInput & Pick<ManualTripInput, "driver_id" | "driver_name" | "purpose" | "trip_date">> & {
  driver_phone?: string
  lr_no?: string
  /** Required to change a CLOSED trip (PlantManager). */
  reason?: string
}

// ── Fuel ───────────────────────────────────────────────────────────────────────────────────────
export type FuelEntry = {
  id: string; date: string; vehicle_id: string; vehicle_no: string; fuel_type: FuelType; unit: FuelUnit
  qty: number; rate: number; amount: number; station_id: string | null; station_name: string | null
  bill_no: string | null; odometer_km: number | null; paid_by: PaidBy; notes: string | null; status: RecordStatus
  flags?: string[]
}
export type FuelInput = {
  date: string; vehicle_id: string; qty: number; rate: number; amount?: number; station_id?: string | null
  bill_no?: string; odometer_km?: number | null; paid_by: PaidBy; notes?: string
}
export type FuelFilters = { vehicle_id?: string; from?: string; to?: string; station_id?: string }

// ── Maintenance ────────────────────────────────────────────────────────────────────────────────
export type MaintenancePart = {
  id?: string; spare_type: SpareType; position?: string | null
  /** Kept exactly as typed, e.g. "00B17". */
  serial_no: string
  make?: string | null; qty: number; rate: number; removed_serial_no?: string | null
}
export type MaintenanceEvent = {
  id: string; date: string; vehicle_id: string; vehicle_no: string; driver_id: string | null; driver_name: string | null
  type: MaintenanceType; expense_category: ExpenseCategory | null; garage: string | null; bill_no: string | null
  odometer_km: number | null; description: string | null; total_cost: number; downtime_days: number | null
  parts: MaintenancePart[]; document_ids: string[]; status: RecordStatus
}
export type MaintenanceInput = Omit<MaintenanceEvent, "id" | "vehicle_no" | "driver_name" | "status" | "document_ids"> & { document_ids?: string[] }
export type MaintenanceFilters = { vehicle_id?: string; type?: MaintenanceType; from?: string; to?: string }

export type TyreSlot = { position: string; serial_no: string | null; make: string | null; fitted_on: string | null; fitted_km: number | null; km_run: number | null; days_fitted?: number | null; rate: number | null }
export type TyreRegister = {
  /** false for a forklift: tyres are shown by days fitted. */
  trip_capable?: boolean
  last_odometer_km?: number | null
  positions: TyreSlot[]
  battery: ({ serial_no: string | null; fitted_on: string | null; make?: string | null; fitted_km?: number | null; km_run?: number | null; rate?: number | null }) | null
  history: Array<{ id?: string; position: string; serial_no: string | null; fitted_on: string | null; removed_on: string | null; km_run: number | null; days_fitted?: number | null }>
}
export type TyreOpeningRow = { position: string; serial_no: string; make?: string; fitted_on?: string; rate?: number }

// ── Driver pay ─────────────────────────────────────────────────────────────────────────────────
export type DriverPayRow = {
  driver_id: string; driver_name: string; trips: number; km: number; incentive: number; helper_pay: number; food: number
  payments: Record<DriverPaymentKind, number>; total: number
  /** total − advances (the server's driver_pay). */
  net_payable?: number
}
export type DriverPayment = { id: string; driver_id: string; driver_name?: string | null; date: string; kind: DriverPaymentKind; amount: number; note: string | null; status?: RecordStatus }
export type DriverPaymentInput = { driver_id: string; date: string; kind: DriverPaymentKind; amount: number; note?: string }

// ── Reports ────────────────────────────────────────────────────────────────────────────────────
export type ReportResponse<Row, Totals = Record<string, number | null>> = { rows: Row[]; totals: Totals; notes: string[] }
export type ReportParams = { from?: string; to?: string; month?: string; vehicle_id?: string; basis?: "running" | "full" }

export type CustomerCostRow = {
  customer_id: string | null; customer_name: string; trips: number; kg: number; cost: number; cost_per_kg: number | null
  /** By-mode split (the contract names company / transporter / pickup). */
  by_mode?: Partial<Record<"COMPANY" | "TRANSPORTER" | "CUSTOMER_PICKUP" | "TWO_FOUR_WHEELER", { cost?: number; kg?: number } | number>>
  company?: number; transporter?: number; pickup?: number
}
export type VehicleMonthlyRow = {
  vehicle_id?: string; vehicle_no: string; type: VehicleType; fuel_type: FuelType; km: number; fuel_qty: number; unit: FuelUnit
  mileage: number | null; fuel_cost: number; maintenance: number; spares: number; expenses: number; trip_expenses: number
  incentives: number; total: number; cost_per_km: number | null; kg: number; cost_per_kg: number | null
}
export type MileageRow = { vehicle_id?: string; vehicle_no: string; month: string; km: number; fuel_qty: number; unit: FuelUnit; mileage: number | null }
export type KmRow = { vehicle_id?: string; vehicle_no?: string; vehicle?: string; trips: number; trip_km: number; unlogged_km: number; route_km_total: number | null; over_route_trips: number }
export type DriverBenefitRow = { vehicle_no?: string; vehicle?: string; driver_name?: string; driver?: string; trips: number; incentive: number; helper_pay: number; food: number; total: number }
export type MaintenanceHistoryRow = MaintenanceEvent
export type TyreLifeRow = { id?: string; days_fitted?: number | null; vehicle_no?: string; vehicle?: string; position: string; serial?: string; serial_no?: string; fitted_on: string | null; removed_on: string | null; km_run: number | null; rate: number | null; cost_per_1000km: number | null }
export type TransporterPayableRow = { transporter_id?: string; transporter_name?: string; transporter?: string; trips: number; kg: number; freight: number; bills: Array<{ trip_no: string; lr_no: string | null; bill_no: string | null }> }

export type ReportKey = "customer-cost" | "vehicle-monthly" | "mileage" | "km" | "driver-benefit" | "maintenance-history" | "tyre-life" | "transporter-payable"

// ── Client ─────────────────────────────────────────────────────────────────────────────────────
const BASE = "/api/transport"
const clean = (params: Record<string, unknown>) =>
  Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== ""))
const data = <T,>(promise: Promise<{ data: T }>) => promise.then((response) => response.data)
/** Lists are {items, total}; an older or bare-array reply is accepted too. */
const list = <T,>(promise: Promise<{ data: ListResponse<T> | T[] }>) =>
  promise.then(({ data: body }) => (Array.isArray(body) ? { items: body, total: body.length } : { items: body?.items || [], total: Number(body?.total ?? body?.items?.length ?? 0) }))

export const transportApi = {
  // Vehicles
  vehicles: (params: { active?: boolean; type?: VehicleType; q?: string } = {}) => list<Vehicle>(api.get(`${BASE}/vehicles`, { params: clean(params) })),
  vehicle: (id: string) => data<Vehicle>(api.get(`${BASE}/vehicles/${encodeURIComponent(id)}`)),
  createVehicle: (body: VehicleInput) => data<Vehicle>(api.post(`${BASE}/vehicles`, body)),
  updateVehicle: (id: string, body: VehicleInput) => data<Vehicle>(api.patch(`${BASE}/vehicles/${encodeURIComponent(id)}`, body)),
  openTrip: (vehicleId: string) => data<OpenTripSummary | null>(api.get(`${BASE}/vehicles/${encodeURIComponent(vehicleId)}/open-trip`)),
  tyres: (vehicleId: string) => data<TyreRegister>(api.get(`${BASE}/vehicles/${encodeURIComponent(vehicleId)}/tyres`)),
  tyresOpening: (vehicleId: string, rows: TyreOpeningRow[]) => data<TyreRegister>(api.post(`${BASE}/vehicles/${encodeURIComponent(vehicleId)}/tyres/opening`, rows)),

  // Drivers, transporters, fuel stations
  drivers: () => list<Driver>(api.get(`${BASE}/drivers`)),
  createDriver: (body: DriverInput) => data<Driver>(api.post(`${BASE}/drivers`, body)),
  updateDriver: (id: string, body: DriverInput) => data<Driver>(api.patch(`${BASE}/drivers/${encodeURIComponent(id)}`, body)),
  transporters: () => list<Transporter>(api.get(`${BASE}/transporters`)),
  createTransporter: (body: TransporterInput) => data<Transporter>(api.post(`${BASE}/transporters`, body)),
  updateTransporter: (id: string, body: TransporterInput) => data<Transporter>(api.patch(`${BASE}/transporters/${encodeURIComponent(id)}`, body)),
  stations: () => list<FuelStation>(api.get(`${BASE}/fuel-stations`)),
  createStation: (body: FuelStationInput) => data<FuelStation>(api.post(`${BASE}/fuel-stations`, body)),
  updateStation: (id: string, body: FuelStationInput) => data<FuelStation>(api.patch(`${BASE}/fuel-stations/${encodeURIComponent(id)}`, body)),
  stationLedger: (id: string, params: { from?: string; to?: string } = {}) =>
    api.get<{ rows?: StationLedgerRow[]; items?: StationLedgerRow[] } | StationLedgerRow[]>(`${BASE}/fuel-stations/${encodeURIComponent(id)}/ledger`, { params: clean(params) })
      .then(({ data: body }) => (Array.isArray(body) ? body : body?.rows || body?.items || [])),
  stationPayment: (id: string, body: StationPaymentInput) => data<unknown>(api.post(`${BASE}/fuel-stations/${encodeURIComponent(id)}/payments`, body)),

  // Trips
  trips: (filters: TripFilters = {}) => list<Trip>(api.get(`${BASE}/trips`, { params: clean(filters as Record<string, unknown>) })),
  trip: (id: string) => data<Trip>(api.get(`${BASE}/trips/${encodeURIComponent(id)}`)),
  createTrip: (body: ManualTripInput) => data<Trip>(api.post(`${BASE}/trips`, body)),
  updateTrip: (id: string, body: TripPatchInput) => data<Trip>(api.patch(`${BASE}/trips/${encodeURIComponent(id)}`, body)),
  closeTrip: (id: string, body: TripCloseInput) => data<Trip>(api.post(`${BASE}/trips/${encodeURIComponent(id)}/close`, body)),
  voidTrip: (id: string, reason: string) => data<Trip>(api.post(`${BASE}/trips/${encodeURIComponent(id)}/void`, { reason })),
  /** Open trip(s) for a vehicle number (the gate goods-out panel). */
  matchTrips: (vehicleNo: string) =>
    api.get<ListResponse<Trip> | Trip[] | Trip | null>(`${BASE}/trips/match`, { params: { vehicle_no: vehicleNo } })
      .then(({ data: body }) => (Array.isArray(body) ? body : body && "items" in body ? body.items || [] : body ? [body as Trip] : [])),
  /** Retry the transport link of a sealed challan whose attach failed at seal. */
  attachDispatch: (dispatchId: string, body: LinkChallanInput = {}) => data<unknown>(api.post(`${BASE}/trips/attach-dispatch/${encodeURIComponent(dispatchId)}`, body)),
  unlinked: () => list<UnlinkedChallan>(api.get(`${BASE}/trips/unlinked`)),
  gateSightings: () => list<GateSighting>(api.get(`${BASE}/gate-sightings`)),

  // Fuel
  fuel: (filters: FuelFilters = {}) => list<FuelEntry>(api.get(`${BASE}/fuel`, { params: clean(filters) })),
  createFuel: (body: FuelInput) => data<FuelEntry>(api.post(`${BASE}/fuel`, body)),
  updateFuel: (id: string, body: Partial<FuelInput>) => data<FuelEntry>(api.patch(`${BASE}/fuel/${encodeURIComponent(id)}`, body)),
  voidFuel: (id: string, reason: string) => data<FuelEntry>(api.post(`${BASE}/fuel/${encodeURIComponent(id)}/void`, { reason })),

  // Maintenance
  maintenance: (filters: MaintenanceFilters = {}) => list<MaintenanceEvent>(api.get(`${BASE}/maintenance`, { params: clean(filters) })),
  createMaintenance: (body: MaintenanceInput) => data<MaintenanceEvent>(api.post(`${BASE}/maintenance`, body)),
  updateMaintenance: (id: string, body: Partial<MaintenanceInput>) => data<MaintenanceEvent>(api.patch(`${BASE}/maintenance/${encodeURIComponent(id)}`, body)),
  voidMaintenance: (id: string, reason: string) => data<MaintenanceEvent>(api.post(`${BASE}/maintenance/${encodeURIComponent(id)}/void`, { reason })),

  // Driver pay
  driverPay: (month: string) =>
    api.get<{ rows?: DriverPayRow[]; items?: DriverPayRow[] } | DriverPayRow[]>(`${BASE}/driver-pay`, { params: { month } })
      .then(({ data: body }) => (Array.isArray(body) ? body : body?.rows || body?.items || [])),
  driverPayments: (params: { driver_id?: string; month?: string }) => list<DriverPayment>(api.get(`${BASE}/driver-payments`, { params: clean(params) })),
  createDriverPayment: (body: DriverPaymentInput) => data<DriverPayment>(api.post(`${BASE}/driver-payments`, body)),
  voidDriverPayment: (id: string, reason: string) => data<DriverPayment>(api.post(`${BASE}/driver-payments/${encodeURIComponent(id)}/void`, { reason })),

  // Reports (all: {rows, totals, notes})
  report: <Row,>(key: ReportKey, params: ReportParams) =>
    api.get<ReportResponse<Row>>(`${BASE}/reports/${key}`, { params: clean(params) })
      .then(({ data: body }) => ({ rows: body?.rows || [], totals: body?.totals || {}, notes: body?.notes || [] }) as ReportResponse<Row>),
}

/** Every endpoint this UI calls (kept here so the orchestrator can diff it against the backend). */
export const TRANSPORT_ENDPOINTS = [
  "GET /vehicles", "POST /vehicles", "GET /vehicles/{id}", "PATCH /vehicles/{id}", "GET /vehicles/{id}/open-trip",
  "GET /vehicles/{id}/tyres", "POST /vehicles/{id}/tyres/opening",
  "GET /drivers", "POST /drivers", "PATCH /drivers/{id}",
  "GET /transporters", "POST /transporters", "PATCH /transporters/{id}",
  "GET /fuel-stations", "POST /fuel-stations", "PATCH /fuel-stations/{id}", "GET /fuel-stations/{id}/ledger", "POST /fuel-stations/{id}/payments",
  "GET /trips", "POST /trips", "GET /trips/{id}", "PATCH /trips/{id}", "POST /trips/{id}/close", "POST /trips/{id}/void",
  "GET /trips/match", "POST /trips/attach-dispatch/{dispatch_id}", "GET /trips/unlinked", "GET /gate-sightings",
  "GET /fuel", "POST /fuel", "PATCH /fuel/{id}", "POST /fuel/{id}/void",
  "GET /maintenance", "POST /maintenance", "PATCH /maintenance/{id}", "POST /maintenance/{id}/void",
  "GET /driver-pay", "GET /driver-payments", "POST /driver-payments", "POST /driver-payments/{id}/void",
  "GET /reports/customer-cost", "GET /reports/vehicle-monthly", "GET /reports/mileage", "GET /reports/km", "GET /reports/driver-benefit",
  "GET /reports/maintenance-history", "GET /reports/tyre-life", "GET /reports/transporter-payable",
] as const
