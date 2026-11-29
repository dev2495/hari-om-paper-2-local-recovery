/**
 * Transport words, numbers and rules (R3, 29 Nov 2026). Pure: no app imports, so unit tests load it directly.
 * en-IN numbers, ₹ with 2 decimals for money, km / L / kg with units, dates like "28 Nov 2026" in IST.
 */
import type {
  ChallanTransport, DocType, ExpenseCategory, FuelType, FuelUnit, MaintenanceType, PaidBy, SpareType, TransportMode,
  TripFlag, TripPurpose, VehicleType, DriverPaymentKind,
} from "./api-transport"

// ── Labels ─────────────────────────────────────────────────────────────────────────────────────
export const VEHICLE_TYPE_LABEL: Record<VehicleType, string> = {
  TEMPO: "Tempo", TRUCK: "Truck", TWO_WHEELER: "2-wheeler", FOUR_WHEELER: "4-wheeler", FORKLIFT: "Forklift", OTHER: "Other",
}
export const FUEL_LABEL: Record<FuelType, string> = { DIESEL: "Diesel", CNG: "CNG", PETROL: "Petrol", ELECTRIC: "Electric", NONE: "No fuel" }
export const MODE_LABEL: Record<TransportMode, string> = {
  COMPANY: "Company vehicle", TRANSPORTER: "Transporter", TWO_FOUR_WHEELER: "2/4-wheeler", CUSTOMER_PICKUP: "Customer pickup",
}
export const PURPOSE_LABEL: Record<TripPurpose, string> = { DELIVERY: "Delivery", PICKUP: "Pickup", RETURN: "Return", SERVICE: "Service", OTHER: "Other" }
export const FLAG_LABEL: Record<TripFlag, string> = {
  PREVIOUS_DAY_OPEN: "Joined after its day", KM_OVER_ROUTE: "Km over route", AWAITING_KM_24H: "No km for 24 h", OPENING_GAP: "Km gap before",
  EXPENSES_PENDING: "Expenses to add",
}
export const DOC_LABEL: Record<DocType, string> = { INSURANCE: "Insurance", PUC: "PUC", FITNESS: "Fitness", PERMIT: "Permit", ROAD_TAX: "Road tax", RC: "RC" }
export const DOC_TYPES: DocType[] = ["INSURANCE", "PUC", "FITNESS", "PERMIT", "ROAD_TAX", "RC"]
export const MAINT_TYPE_LABEL: Record<MaintenanceType, string> = {
  REGULAR_SERVICE: "Regular service", SPARE_CHANGE: "Spare change", BREAKDOWN: "Breakdown", OTHER: "Other repair", EXPENSE: "Other cost",
}
export const EXPENSE_LABEL: Record<ExpenseCategory, string> = {
  FASTAG: "Fastag recharge", INSURANCE: "Insurance premium", ROAD_TAX: "Road tax", PERMIT: "Permit", PUC: "PUC", FINE: "Fine", WASHING: "Washing", OTHER: "Other",
}
export const SPARE_LABEL: Record<SpareType, string> = { TYRE: "Tyre", BATTERY: "Battery", OTHER: "Other spare" }
export const PAID_BY_LABEL: Record<PaidBy, string> = { CASH: "Cash", ACCOUNT: "Station account", OTHER: "Other" }
export const PAYMENT_KIND_LABEL: Record<DriverPaymentKind, string> = { ADVANCE: "Advance", ALLOWANCE: "Allowance", FIXED_PAY: "Fixed pay", OTHER: "Other" }

export const POSITION_LABEL: Record<string, string> = {
  FL: "Front left", FR: "Front right", RL: "Rear left", RR: "Rear right",
  RLO: "Rear left outer", RLI: "Rear left inner", RRO: "Rear right outer", RRI: "Rear right inner",
  STEPNEY: "Stepney", ML: "Middle left", MR: "Middle right", FRONT: "Front", REAR: "Rear",
}
export const positionLabel = (code: string) => POSITION_LABEL[code] || code

/** Tyre layouts the vehicle form offers (editable per vehicle afterwards). */
// The same layouts the server gives a vehicle saved with no positions (production-service DEFAULT_POSITIONS,
// contract: tempos and trucks run dual rear tyres), so a vehicle made on screen and one loaded by script agree.
export const TYRE_PRESETS: Array<{ key: string; label: string; positions: string[] }> = [
  { key: "tempo", label: "Tempo / truck (6 + stepney)", positions: ["FL", "FR", "RLO", "RLI", "RRO", "RRI", "STEPNEY"] },
  { key: "four", label: "4-wheeler / single rear (4 + stepney)", positions: ["FL", "FR", "RL", "RR", "STEPNEY"] },
  { key: "forklift", label: "Forklift (4)", positions: ["FL", "FR", "RL", "RR"] },
  { key: "two", label: "2-wheeler", positions: ["FRONT", "REAR"] },
]
export function defaultTyrePositions(type: VehicleType): string[] {
  if (type === "FOUR_WHEELER") return TYRE_PRESETS[1].positions
  if (type === "FORKLIFT") return TYRE_PRESETS[2].positions
  if (type === "TWO_WHEELER") return TYRE_PRESETS[3].positions
  return TYRE_PRESETS[0].positions
}

/** The unit fuel is bought in. The server derives the same (fuel_unit). */
export function fuelUnitFor(fuel: FuelType | null | undefined): FuelUnit {
  if (fuel === "DIESEL" || fuel === "PETROL") return "L"
  if (fuel === "CNG") return "kg"
  if (fuel === "ELECTRIC") return "kWh"
  return null
}
/** "km/L", "km/kg", "km/kWh". */
export const mileageUnit = (unit: FuelUnit | string | null | undefined) => (unit ? `km/${unit}` : "km")

/** Trip-capable: everything except a forklift (it gets fuel and maintenance only). */
export const canTrip = (type: VehicleType | null | undefined) => type !== "FORKLIFT"
/** Which company vehicles a challan mode picks from. */
export function vehicleFitsMode(type: VehicleType, mode: TransportMode) {
  if (mode === "TWO_FOUR_WHEELER") return type === "TWO_WHEELER" || type === "FOUR_WHEELER"
  if (mode === "COMPANY") return type !== "FORKLIFT" && type !== "TWO_WHEELER" && type !== "FOUR_WHEELER"
  return false
}

// ── Numbers ────────────────────────────────────────────────────────────────────────────────────
const n = (value: unknown) => {
  if (value === null || value === undefined || value === "") return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}
export const num = n

/** ₹1,50,000.00 (money: always 2 decimals). "—" for nothing. */
export function money(value: unknown, blank = "—"): string {
  const v = n(value)
  if (v === null) return blank
  const text = Math.abs(v).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  return `${v < 0 ? "−" : ""}₹${text}`
}
/** ₹2.17/kg */
export const perKg = (value: unknown) => (n(value) === null ? "—" : `${money(value)}/kg`)
/** ₹13.78/km */
export const perKm = (value: unknown) => (n(value) === null ? "—" : `${money(value)}/km`)
/** 67,971 km (up to 1 decimal). */
export function km(value: unknown, blank = "—"): string {
  const v = n(value)
  if (v === null) return blank
  return `${v.toLocaleString("en-IN", { maximumFractionDigits: 1 })} km`
}
export function kg(value: unknown, blank = "—"): string {
  const v = n(value)
  if (v === null) return blank
  return `${v.toLocaleString("en-IN", { maximumFractionDigits: 3 })} kg`
}
/** 12.5 L, 707.87 kg, 10 kWh. */
export function fuelQty(value: unknown, unit: FuelUnit | string | null | undefined, blank = "—"): string {
  const v = n(value)
  if (v === null) return blank
  return `${v.toLocaleString("en-IN", { maximumFractionDigits: 2 })}${unit ? ` ${unit}` : ""}`
}
/** 10 km/L; "—" when there is no fuel to divide by. */
export function mileage(value: unknown, unit: FuelUnit | string | null | undefined): string {
  const v = n(value)
  if (v === null) return "—"
  return `${v.toLocaleString("en-IN", { maximumFractionDigits: 2 })} ${mileageUnit(unit)}`
}
export const count = (value: unknown) => (n(value) ?? 0).toLocaleString("en-IN")
/** Round money to 2 decimals (only at the end, as the reports do). */
export const round2 = (value: number) => Math.round((value + Number.EPSILON) * 100) / 100

// ── Dates (IST) ────────────────────────────────────────────────────────────────────────────────
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
const LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
const asUtc = (value: string) => new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`)

/** Today in IST, YYYY-MM-DD. */
export function todayIst(now = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(now)
  const part = (type: string) => parts.find((entry) => entry.type === type)?.value || ""
  return `${part("year")}-${part("month")}-${part("day")}`
}
export const thisMonth = (now = new Date()) => todayIst(now).slice(0, 7)
export const monthStart = (month: string) => `${month}-01`
export function monthEnd(month: string): string {
  const [y, m] = month.split("-").map(Number)
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate()
  return `${month}-${String(last).padStart(2, "0")}`
}
export function shiftMonth(month: string, by: number): string {
  const [y, m] = month.split("-").map(Number)
  const index = y * 12 + (m - 1) + by
  return `${Math.floor(index / 12)}-${String((index % 12) + 1).padStart(2, "0")}`
}
export function monthLabel(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month || "")
  return match ? `${LONG_MONTHS[Number(match[2]) - 1]} ${match[1]}` : month
}
/** "28 Nov 2026" for a date or a UTC timestamp (shown in IST). */
export function day(value: string | null | undefined): string {
  if (!value) return "—"
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [y, m, d] = value.split("-").map(Number)
    return `${d} ${MONTHS[m - 1]} ${y}`
  }
  const date = asUtc(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
}
/** "9:40 am" in IST. */
export function clock(value: string | null | undefined): string {
  if (!value) return ""
  const date = asUtc(value)
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" })
}
/** "28 Nov, 9:40 am" in IST. */
export function dayTime(value: string | null | undefined): string {
  if (!value) return "—"
  const date = asUtc(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" })
}
/** The IST day of a UTC timestamp. */
export function istDay(value: string | null | undefined): string {
  if (!value) return ""
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value
  const date = asUtc(value)
  return Number.isNaN(date.getTime()) ? "" : todayIst(date)
}
/** "3 h 20 m" / "1 day 4 h" since a timestamp. */
export function age(value: string | null | undefined, now = new Date()): { text: string; hours: number } {
  if (!value) return { text: "", hours: 0 }
  const minutes = Math.max(0, Math.round((now.getTime() - asUtc(value).getTime()) / 60000))
  const hours = minutes / 60
  if (minutes < 60) return { text: `${minutes} min`, hours }
  if (hours < 24) return { text: `${Math.floor(hours)} h ${minutes % 60} m`, hours }
  const days = Math.floor(hours / 24)
  return { text: `${days} day${days === 1 ? "" : "s"} ${Math.floor(hours % 24)} h`, hours }
}
/** Days from today (IST) to a date: negative = past. */
export function daysUntil(isoDay: string, today = todayIst()): number {
  return Math.round((Date.parse(`${isoDay}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 864e5)
}

/** A document's state for its badge: expired / due within 15 days / valid / no date. */
export function docState(validTill: string | null | undefined, today = todayIst()): { tone: "rose" | "amber" | "emerald" | "slate"; text: string; days: number | null } {
  if (!validTill) return { tone: "slate", text: "No date", days: null }
  const days = daysUntil(validTill, today)
  if (days < 0) return { tone: "rose", text: `Expired ${day(validTill)}`, days }
  if (days === 0) return { tone: "rose", text: "Expires today", days }
  if (days <= 15) return { tone: "amber", text: `${days} day${days === 1 ? "" : "s"} left`, days }
  return { tone: "emerald", text: `Valid till ${day(validTill)}`, days }
}

/**
 * "GJ-15AV-7527" from "gj15av7527" / "GJ 15 AV 7527", exactly as the server stores it (production-service
 * normalise_vehicle_no): district 2 digits, number 4 digits ("gj5ab42" → "GJ-05AB-0042"). Anything else (a forklift
 * code, a BH number) stays in capitals with single dashes.
 */
export function normaliseVehicleNo(raw: string): string {
  const text = String(raw || "").toUpperCase().trim()
  const compact = text.replace(/[^A-Z0-9]/g, "")
  const match = /^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{1,4})$/.exec(compact)
  if (!match) return text.replace(/[^A-Z0-9]+/g, "-").replace(/^-+|-+$/g, "")
  return `${match[1]}-${match[2].padStart(2, "0")}${match[3]}-${match[4].padStart(4, "0")}`
}
export const vehicleKey = (raw: string | null | undefined) => String(raw || "").toUpperCase().replace(/[^A-Z0-9]/g, "")

// ── Trip close maths and checks (the server checks the same) ───────────────────────────────────
export const LONG_TRIP_KM = 1500
export const OVER_ROUTE_FACTOR = 1.25

export type CloseCheck = {
  actualKm: number | null
  /** % over (+) or under (−) the route km; null when either is unknown. */
  routePct: number | null
  errors: string[]
  warnings: string[]
  needsLongConfirm: boolean
}

/**
 * Live checks for the trip close form: closing < opening refuses; over 1,500 km needs a confirm;
 * over the route by more than 25 % warns (the trip is flagged, never refused).
 */
export function checkTripClose(input: { opening: unknown; closing: unknown; routeKm: unknown; kmRequired: boolean; confirmLong?: boolean }): CloseCheck {
  const opening = n(input.opening)
  const closing = n(input.closing)
  const route = n(input.routeKm)
  const errors: string[] = []
  const warnings: string[] = []
  if (input.kmRequired) {
    if (opening === null) errors.push("Type the opening km.")
    if (closing === null) errors.push("Type the closing km.")
  }
  if (opening !== null && opening < 0) errors.push("Opening km cannot be below 0.")
  let actualKm: number | null = null
  if (opening !== null && closing !== null) {
    if (closing < opening) errors.push(`Closing km (${km(closing)}) is less than opening km (${km(opening)}). Check the odometer.`)
    else actualKm = Math.round((closing - opening) * 10) / 10
  }
  const needsLongConfirm = actualKm !== null && actualKm > LONG_TRIP_KM
  if (needsLongConfirm && !input.confirmLong) errors.push(`${km(actualKm)} is over ${km(LONG_TRIP_KM)} for one trip. Tick the box if that is right.`)
  let routePct: number | null = null
  if (actualKm !== null && route !== null && route > 0) {
    routePct = Math.round(((actualKm - route) / route) * 100)
    if (actualKm > route * OVER_ROUTE_FACTOR) warnings.push(`${km(actualKm)} is ${routePct}% more than the route (${km(route)}). The trip is flagged; you can still close it.`)
  }
  return { actualKm, routePct, errors, warnings, needsLongConfirm }
}

/** Sum of the trip expenses as the server adds them (toll + road tax + unloading + food + misc + incentive + helper pay). */
export function expensesTotal(values: Partial<Record<"toll" | "road_tax" | "unloading" | "food" | "misc" | "incentive" | "helper_pay", unknown>>): number {
  return round2(["toll", "road_tax", "unloading", "food", "misc", "incentive", "helper_pay"].reduce((sum, key) => sum + (n((values as any)[key]) ?? 0), 0))
}

/** Share a trip cost across its challans by kg (rounded at the end only). */
export function shareByKg(cost: number, challans: Array<{ net_kg: number }>): number[] {
  const total = challans.reduce((sum, row) => sum + (Number(row.net_kg) || 0), 0)
  if (!(total > 0)) return challans.map(() => 0)
  return challans.map((row) => round2((cost * (Number(row.net_kg) || 0)) / total))
}

// ── Challan transport block ────────────────────────────────────────────────────────────────────
/** What snapshot.transporter.name says for a mode (print and the old seal rule read it). */
export function legacyTransporterName(transport: Pick<ChallanTransport, "mode" | "transporter_name">): string {
  if (transport.mode === "TRANSPORTER") return String(transport.transporter_name || "").trim()
  if (transport.mode === "CUSTOMER_PICKUP") return "Customer pickup"
  return "Own vehicle"
}

// ── Who may do what (the contract's role table; Owner and Admin always pass) ───────────────────
export const TRANSPORT_ROLES = {
  /** Masters create / edit. */
  masters: ["PlantManager", "Transport"],
  /** Read masters (the challan pickers). */
  readMasters: ["PlantManager", "Transport", "Dispatch", "Store", "Watchman"],
  /** Trips: create manual, close, edit an open trip. */
  trips: ["Transport", "Dispatch", "PlantManager"],
  /** Edit a CLOSED trip (with a reason). */
  editClosed: ["PlantManager"],
  /** Fuel, maintenance, driver payments. */
  costs: ["Transport", "PlantManager"],
  reports: ["PlantManager", "Transport", "Accounts"],
} as const
export type TransportAction = keyof typeof TRANSPORT_ROLES
export function canTransport(action: TransportAction, roles: Iterable<string | null | undefined>): boolean {
  const set = new Set(Array.from(roles).filter(Boolean) as string[])
  if (set.has("Owner") || set.has("Admin")) return true
  return (TRANSPORT_ROLES[action] as readonly string[]).some((role) => set.has(role))
}
