/**
 * Transport report definitions (R3, 29 Nov 2026): one entry per report in the contract — its filters,
 * its columns (with how each cell is shown on screen and written to Excel) and its totals.
 */
import type {
  CustomerCostRow, DriverBenefitRow, KmRow, MaintenanceHistoryRow, MileageRow, ReportKey, TransporterPayableRow, TyreLifeRow, VehicleMonthlyRow,
} from "@/lib/api-transport"
import {
  EXPENSE_LABEL, FUEL_LABEL, MAINT_TYPE_LABEL, SPARE_LABEL, VEHICLE_TYPE_LABEL, count, day, fuelQty, kg, km, mileage, mileageUnit, money, monthLabel, perKg, perKm, positionLabel,
} from "@/lib/transport-format"

export type CellKind = "text" | "money" | "kg" | "km" | "count" | "perkg" | "perkm" | "date" | "fuel" | "mileage" | "month"
export type ReportColumn = {
  key: string
  label: string
  kind: CellKind
  value: (row: any) => string | number | null | undefined
  /** Fuel unit of the row (fuel qty and mileage). */
  unit?: (row: any) => string | null | undefined
  /** Sum this column when the server sends no total for it. */
  sum?: boolean
  /** On screen only (Excel keeps every column): shown as the muted second line of another column, so a wide
   *  report fits a 1366 px screen without a sideways scroll. */
  screenHidden?: boolean
  /** A muted second line under this column's value on screen (the hidden columns' figures). */
  sub?: (row: any) => string | null | undefined
  /** On screen only; the Excel file has the separate columns instead. */
  screenOnly?: boolean
  /** A shorter header on screen (Excel keeps `label`), so the report fits a 1440 px screen. */
  screenLabel?: string
}

/** "service ₹1,800.00 · spares ₹13,000.00" (only the parts that are not 0). */
function parts(items: Array<[string, unknown]>): string | null {
  const shown = items.filter(([, value]) => Number(value)).map(([label, value]) => `${label} ${money(value)}`)
  return shown.length ? shown.join(" · ") : null
}
export type ReportFilter = "range" | "month" | "vehicle" | "basis"
export type ReportDef = { key: ReportKey; title: string; short: string; description: string; filters: ReportFilter[]; columns: ReportColumn[]; headline?: boolean }

const vehicleOf = (row: any) => row.vehicle_no ?? row.vehicle ?? ""
const num = (value: unknown) => (value === null || value === undefined || value === "" ? null : Number(value))
/** The by-mode split of a customer row (flat fields or by_mode, as the server sends it). */
function modeCost(row: CustomerCostRow, mode: "COMPANY" | "TRANSPORTER" | "CUSTOMER_PICKUP"): number | null {
  const flat = mode === "COMPANY" ? row.company : mode === "TRANSPORTER" ? row.transporter : row.pickup
  if (flat != null) return Number(flat)
  // The API sends by_mode keyed company / transporter / pickup ({trips, kg, cost, cost_per_kg}); older shapes used the mode codes.
  const pick = (...keys: string[]) => {
    for (const key of keys) { const value = (row.by_mode as any)?.[key]; if (value != null) return typeof value === "number" ? value : num(value.cost) }
    return null
  }
  if (mode === "COMPANY") { const a = pick("company", "COMPANY"); const b = pick("TWO_FOUR_WHEELER"); return a == null && b == null ? null : (a || 0) + (b || 0) }
  return mode === "TRANSPORTER" ? pick("transporter", "TRANSPORTER") : pick("pickup", "CUSTOMER_PICKUP")
}

/** Screen text of a cell. */
export function cellText(column: ReportColumn, row: any): string {
  const value = column.value(row)
  switch (column.kind) {
    case "money": return money(value)
    case "kg": return kg(value)
    case "km": return km(value)
    case "count": return value == null ? "—" : count(value)
    case "perkg": return perKg(value)
    case "perkm": return perKm(value)
    case "date": return day(value == null ? null : String(value))
    case "month": return value ? monthLabel(String(value)) : "—"
    case "fuel": return fuelQty(value, column.unit?.(row))
    case "mileage": return mileage(value, column.unit?.(row))
    default: return value == null || value === "" ? "—" : String(value)
  }
}

/** Excel number format of a column. */
export function excelFormat(column: ReportColumn): string | undefined {
  switch (column.kind) {
    case "money": case "perkg": case "perkm": return '"₹"#,##0.00'
    case "kg": return "#,##0.000"
    case "km": return "#,##0.0"
    case "fuel": case "mileage": return "#,##0.00"
    case "count": return "#,##0"
    default: return undefined
  }
}

/** Header of a column for Excel, with its unit. */
export function excelHeader(column: ReportColumn, rows: any[]): string {
  const units = Array.from(new Set(rows.map((row) => column.unit?.(row)).filter(Boolean)))
  if (column.kind === "money") return `${column.label} (₹)`
  if (column.kind === "perkg") return `${column.label} (₹/kg)`
  if (column.kind === "perkm") return `${column.label} (₹/km)`
  if (column.kind === "kg") return `${column.label} (kg)`
  if (column.kind === "km") return `${column.label} (km)`
  if (column.kind === "fuel") return units.length === 1 ? `${column.label} (${units[0]})` : `${column.label} (see unit)`
  if (column.kind === "mileage") return units.length === 1 ? `${column.label} (${mileageUnit(units[0])})` : `${column.label} (km per unit)`
  return column.label
}

export const REPORTS: ReportDef[] = [
  {
    key: "customer-cost", headline: true, title: "Transport cost ₹/kg per customer", short: "₹/kg per customer",
    description: "Each trip's cost shared over its challans by kg. Company trips: km × the vehicle's fuel ₹/km of the month + trip expenses; transporter trips: the freight; customer pickups ₹0.",
    filters: ["range", "basis"],
    columns: [
      { key: "customer", label: "Customer", kind: "text", value: (row: CustomerCostRow) => row.customer_name },
      { key: "trips", label: "Trips", kind: "count", value: (row: CustomerCostRow) => row.trips, sum: true },
      { key: "kg", label: "Kg delivered", screenLabel: "Kg", kind: "kg", value: (row: CustomerCostRow) => row.kg, sum: true },
      // Screen: the split by mode rides under the cost (company · transporter · pickup); Excel keeps the columns.
      { key: "cost", label: "Cost", kind: "money", value: (row: CustomerCostRow) => row.cost, sum: true,
        sub: (row: CustomerCostRow) => parts([["company", modeCost(row, "COMPANY")], ["transporter", modeCost(row, "TRANSPORTER")], ["pickup", modeCost(row, "CUSTOMER_PICKUP")]]) },
      { key: "cost_per_kg", label: "Cost per kg", screenLabel: "₹/kg", kind: "perkg", value: (row: CustomerCostRow) => row.cost_per_kg },
      { key: "company", label: "Company vehicles", kind: "money", value: (row: CustomerCostRow) => modeCost(row, "COMPANY"), sum: true, screenHidden: true },
      { key: "transporter", label: "Transporters", kind: "money", value: (row: CustomerCostRow) => modeCost(row, "TRANSPORTER"), sum: true, screenHidden: true },
      { key: "pickup", label: "Customer pickup", kind: "money", value: (row: CustomerCostRow) => modeCost(row, "CUSTOMER_PICKUP"), sum: true, screenHidden: true },
    ],
  },
  {
    key: "vehicle-monthly", headline: true, title: "Monthly cost per vehicle", short: "Vehicle monthly cost",
    description: "Fuel + maintenance + spares + other costs + trip expenses + incentives = total, against km, ₹/km, kg carried and ₹/kg.",
    filters: ["month"],
    columns: [
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: VehicleMonthlyRow) => row.vehicle_no,
        sub: (row: VehicleMonthlyRow) => [VEHICLE_TYPE_LABEL[row.type] || row.type, FUEL_LABEL[row.fuel_type] || row.fuel_type].filter(Boolean).join(" · ") },
      { key: "type", label: "Type", kind: "text", value: (row: VehicleMonthlyRow) => VEHICLE_TYPE_LABEL[row.type] || row.type, screenHidden: true },
      { key: "fuel_type", label: "Fuel", kind: "text", value: (row: VehicleMonthlyRow) => FUEL_LABEL[row.fuel_type] || row.fuel_type, screenHidden: true },
      { key: "km", label: "Km", kind: "km", value: (row: VehicleMonthlyRow) => row.km, sum: true },
      { key: "fuel_qty", label: "Fuel filled", kind: "fuel", value: (row: VehicleMonthlyRow) => row.fuel_qty, unit: (row: VehicleMonthlyRow) => row.unit, screenHidden: true },
      { key: "mileage", label: "Mileage", kind: "mileage", value: (row: VehicleMonthlyRow) => row.mileage, unit: (row: VehicleMonthlyRow) => row.unit, screenHidden: true },
      { key: "fuel_cost", label: "Fuel", kind: "money", value: (row: VehicleMonthlyRow) => row.fuel_cost, sum: true,
        sub: (row: VehicleMonthlyRow) => (row.fuel_qty ? `${fuelQty(row.fuel_qty, row.unit)} · ${mileage(row.mileage, row.unit)}` : null) },
      // Screen: vehicle costs and trip costs in one column each (their parts underneath); Excel keeps every column.
      { key: "vehicle_costs", label: "Vehicle costs", kind: "money", sum: true, screenOnly: true,
        value: (row: VehicleMonthlyRow) => (Number(row.maintenance) || 0) + (Number(row.spares) || 0) + (Number(row.expenses) || 0),
        sub: (row: VehicleMonthlyRow) => parts([["service", row.maintenance], ["spares", row.spares], ["other", row.expenses]]) },
      { key: "trip_costs", label: "Trip costs", kind: "money", sum: true, screenOnly: true,
        value: (row: VehicleMonthlyRow) => (Number(row.trip_expenses) || 0) + (Number(row.incentives) || 0),
        sub: (row: VehicleMonthlyRow) => parts([["expenses", row.trip_expenses], ["incentives", row.incentives]]) },
      { key: "maintenance", label: "Maintenance", kind: "money", value: (row: VehicleMonthlyRow) => row.maintenance, sum: true, screenHidden: true },
      { key: "spares", label: "Spares", kind: "money", value: (row: VehicleMonthlyRow) => row.spares, sum: true, screenHidden: true },
      { key: "expenses", label: "Other costs", kind: "money", value: (row: VehicleMonthlyRow) => row.expenses, sum: true, screenHidden: true },
      { key: "trip_expenses", label: "Trip expenses", kind: "money", value: (row: VehicleMonthlyRow) => row.trip_expenses, sum: true, screenHidden: true },
      { key: "incentives", label: "Incentives", kind: "money", value: (row: VehicleMonthlyRow) => row.incentives, sum: true, screenHidden: true },
      { key: "total", label: "Total", kind: "money", value: (row: VehicleMonthlyRow) => row.total, sum: true },
      { key: "cost_per_km", label: "Per km", kind: "perkm", value: (row: VehicleMonthlyRow) => row.cost_per_km },
      { key: "kg", label: "Kg carried", kind: "kg", value: (row: VehicleMonthlyRow) => row.kg, sum: true },
      { key: "cost_per_kg", label: "Per kg", kind: "perkg", value: (row: VehicleMonthlyRow) => row.cost_per_kg },
    ],
  },
  {
    key: "mileage", title: "Vehicle mileage", short: "Mileage",
    description: "Month km (odometer) ÷ fuel filled that month, in km/L or km/kg. Blank when no fuel was entered.",
    filters: ["range", "vehicle"],
    columns: [
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: MileageRow) => row.vehicle_no },
      { key: "month", label: "Month", kind: "month", value: (row: MileageRow) => row.month },
      { key: "km", label: "Km", kind: "km", value: (row: MileageRow) => row.km },
      { key: "fuel_qty", label: "Fuel filled", kind: "fuel", value: (row: MileageRow) => row.fuel_qty, unit: (row: MileageRow) => row.unit },
      { key: "mileage", label: "Mileage", kind: "mileage", value: (row: MileageRow) => row.mileage, unit: (row: MileageRow) => row.unit },
    ],
  },
  {
    key: "km", title: "Km run per vehicle", short: "Km run",
    description: "The sum of actual trip km. Unlogged km — a gap between one closing km and the next opening km — is shown apart; that is where misuse shows up.",
    filters: ["range", "vehicle"],
    columns: [
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: KmRow) => vehicleOf(row) },
      { key: "trips", label: "Trips", kind: "count", value: (row: KmRow) => row.trips, sum: true },
      { key: "trip_km", label: "Trip km", kind: "km", value: (row: KmRow) => row.trip_km, sum: true },
      { key: "unlogged_km", label: "Unlogged km", kind: "km", value: (row: KmRow) => row.unlogged_km, sum: true },
      { key: "route_km_total", label: "Route km", kind: "km", value: (row: KmRow) => row.route_km_total, sum: true },
      { key: "over_route_trips", label: "Trips over route", kind: "count", value: (row: KmRow) => row.over_route_trips, sum: true },
    ],
  },
  {
    key: "driver-benefit", title: "Driver benefit per vehicle", short: "Driver benefit",
    description: "Incentives, helper pay and food per vehicle, split by driver.",
    filters: ["range"],
    columns: [
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: DriverBenefitRow) => vehicleOf(row) },
      { key: "driver", label: "Driver", kind: "text", value: (row: DriverBenefitRow) => row.driver_name ?? row.driver },
      { key: "trips", label: "Trips", kind: "count", value: (row: DriverBenefitRow) => row.trips, sum: true },
      { key: "incentive", label: "Incentive", kind: "money", value: (row: DriverBenefitRow) => row.incentive, sum: true },
      { key: "helper_pay", label: "Helper pay", kind: "money", value: (row: DriverBenefitRow) => row.helper_pay, sum: true },
      { key: "food", label: "Food", kind: "money", value: (row: DriverBenefitRow) => row.food, sum: true },
      { key: "total", label: "Total", kind: "money", value: (row: DriverBenefitRow) => row.total, sum: true },
    ],
  },
  {
    key: "maintenance-history", title: "Maintenance history", short: "Maintenance",
    description: "Every service, spare change, breakdown and other vehicle cost, with its spares.",
    filters: ["range", "vehicle"],
    columns: [
      { key: "date", label: "Date", kind: "date", value: (row: MaintenanceHistoryRow) => row.date },
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: MaintenanceHistoryRow) => row.vehicle_no },
      { key: "type", label: "Type", kind: "text", value: (row: MaintenanceHistoryRow) => `${MAINT_TYPE_LABEL[row.type] || row.type}${row.expense_category ? ` · ${EXPENSE_LABEL[row.expense_category]}` : ""}` },
      { key: "description", label: "Work", kind: "text", value: (row: MaintenanceHistoryRow) => row.description },
      { key: "parts", label: "Spares", kind: "text", value: (row: MaintenanceHistoryRow) => (row.parts || []).map((part) => `${SPARE_LABEL[part.spare_type]}${part.position ? ` ${positionLabel(part.position)}` : ""} ${part.serial_no}${part.make ? ` (${part.make})` : ""}`).join("; ") },
      { key: "garage", label: "Garage", kind: "text", value: (row: MaintenanceHistoryRow) => row.garage },
      { key: "odometer_km", label: "Odometer", kind: "km", value: (row: MaintenanceHistoryRow) => row.odometer_km },
      { key: "total_cost", label: "Total", kind: "money", value: (row: MaintenanceHistoryRow) => row.total_cost, sum: true },
    ],
  },
  {
    key: "tyre-life", title: "Tyre life", short: "Tyre life",
    description: "Km run per tyre and position since fitting, and the cost per 1,000 km.",
    filters: ["range", "vehicle"],
    columns: [
      { key: "vehicle", label: "Vehicle", kind: "text", value: (row: TyreLifeRow) => vehicleOf(row) },
      { key: "position", label: "Position", kind: "text", value: (row: TyreLifeRow) => positionLabel(row.position) },
      { key: "serial", label: "Serial no.", kind: "text", value: (row: TyreLifeRow) => row.serial ?? row.serial_no },
      { key: "fitted_on", label: "Fitted", kind: "date", value: (row: TyreLifeRow) => row.fitted_on,
        sub: (row: TyreLifeRow) => (row.removed_on ? `removed ${day(row.removed_on)}` : "fitted now") },
      { key: "removed_on", label: "Removed", kind: "text", value: (row: TyreLifeRow) => (row.removed_on ? day(row.removed_on) : "Fitted now"), screenHidden: true },
      { key: "km_run", label: "Km run", kind: "km", value: (row: TyreLifeRow) => row.km_run },
      { key: "days_fitted", label: "Days fitted", kind: "count", value: (row: TyreLifeRow) => row.days_fitted ?? null },
      { key: "rate", label: "Rate", kind: "money", value: (row: TyreLifeRow) => row.rate, sum: true },
      { key: "cost_per_1000km", label: "Per 1,000 km", kind: "money", value: (row: TyreLifeRow) => row.cost_per_1000km },
    ],
  },
  {
    key: "transporter-payable", title: "Transporter payable", short: "Transporter payable",
    description: "Freight per transporter for the month, with the trip, LR and bill numbers to match their bills.",
    filters: ["month"],
    columns: [
      { key: "transporter", label: "Transporter", kind: "text", value: (row: TransporterPayableRow) => row.transporter_name ?? row.transporter },
      { key: "trips", label: "Trips", kind: "count", value: (row: TransporterPayableRow) => row.trips, sum: true },
      { key: "kg", label: "Kg", kind: "kg", value: (row: TransporterPayableRow) => row.kg, sum: true },
      { key: "freight", label: "Freight", kind: "money", value: (row: TransporterPayableRow) => row.freight, sum: true },
      { key: "bills", label: "Trips · LR · bill", kind: "text", value: (row: TransporterPayableRow) => (row.bills || []).map((bill) => [bill.trip_no, bill.lr_no ? `LR ${bill.lr_no}` : "", bill.bill_no ? `bill ${bill.bill_no}` : "no bill"].filter(Boolean).join(" ")).join("; ") },
    ],
  },
]

export const REPORT_BY_KEY = Object.fromEntries(REPORTS.map((report) => [report.key, report])) as Record<ReportKey, ReportDef>
