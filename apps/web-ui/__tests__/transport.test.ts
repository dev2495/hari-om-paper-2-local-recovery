import assert from "node:assert/strict"

import { challanGaps, legacyTransporter, transportFromLegacy, transportGaps, withTransport } from "../lib/dispatch-challan"
import {
  canTransport, checkTripClose, docState, expensesTotal, fuelUnitFor, mileage, money, normaliseVehicleNo, perKg, round2, shareByKg, vehicleFitsMode,
} from "../lib/transport-format"

// ── Challan transport block: snapshot.transporter stays filled as the contract says ────────────
const own = withTransport({ items: [] }, { mode: "COMPANY", vehicle_id: "v1", vehicle_no: "GJ-15AV-7527", driver_id: "d1", driver_name: "Anil Kumar", trip_action: "JOIN" })
assert.deepEqual(own.transporter, { vehicle_no: "GJ-15AV-7527", lr_no: "", name: "Own vehicle" })
assert.equal(withTransport({}, { mode: "TWO_FOUR_WHEELER", vehicle_no: "GJ-05AB-1" }).transporter.name, "Own vehicle")
assert.equal(withTransport({}, { mode: "CUSTOMER_PICKUP", vehicle_no: "GJ-05CD-6789" }).transporter.name, "Customer pickup")
assert.deepEqual(withTransport({}, { mode: "TRANSPORTER", vehicle_no: "MH-04X-1", transporter_name: "VRL", lr_no: "LR-88" }).transporter, { vehicle_no: "MH-04X-0001", lr_no: "LR-88", name: "VRL" })  // stored shape, as the server keeps it
assert.deepEqual(legacyTransporter({ mode: "COMPANY", vehicle_no: " GJ-1 " }), { vehicle_no: "GJ-1", lr_no: "", name: "Own vehicle" })
// A pre-R3 draft opens in the editor as what it was.
assert.equal(transportFromLegacy({ vehicle_no: "GJ15AB1234", name: "VRL" }).mode, "TRANSPORTER")
assert.equal(transportFromLegacy({ vehicle_no: "", name: "" }).mode, "COMPANY")
assert.equal(transportFromLegacy({ vehicle_no: "GJ1", name: "Own vehicle" }).mode, "COMPANY")

// ── Seal rules per mode (dispatch.py checks the same) ──────────────────────────────────────────
const keys = (transport: any) => transportGaps(transport).map((gap) => gap.key)
assert.deepEqual(keys({ mode: "COMPANY", vehicle_no: "" }), ["vehicle_no", "driver"])
assert.deepEqual(keys({ mode: "COMPANY", vehicle_id: "v1", vehicle_no: "X", driver_name: "Anil" }), [])
assert.deepEqual(keys({ mode: "TRANSPORTER", vehicle_no: "" }), ["transporter", "vehicle_no", "driver"])
assert.deepEqual(keys({ mode: "TRANSPORTER", transporter_name: "VRL", vehicle_no: "MH-04X-1", driver_name: "Raju" }), [])
assert.deepEqual(keys({ mode: "TWO_FOUR_WHEELER", vehicle_no: "" }), ["vehicle_no"])
assert.deepEqual(keys({ mode: "TWO_FOUR_WHEELER", vehicle_no: "GJ-05AB-1" }), [])
assert.deepEqual(keys({ mode: "CUSTOMER_PICKUP", vehicle_no: "" }), ["vehicle_no"])
assert.equal(transportGaps({ mode: "COMPANY", vehicle_no: "" })[0].href, "#challan-vehicle")
// Review 29 Nov 2026 (M4): a company vehicle and driver not in the masters are typed; the challan still seals.
assert.deepEqual(keys({ mode: "COMPANY", vehicle_no: "GJ-05ZZ-0042", driver_name: "Ramesh" }), [])
// "Start a new trip" needs the open trip's closing km typed on the challan.
assert.deepEqual(keys({ mode: "COMPANY", vehicle_id: "v1", vehicle_no: "X", driver_name: "Anil", trip_action: "NEW" }), ["closing_km"])
assert.deepEqual(keys({ mode: "COMPANY", vehicle_id: "v1", vehicle_no: "X", driver_name: "Anil", trip_action: "NEW", previous_closing_km: 68246 }), [])
// An old "Own vehicle" draft opens as Company vehicle with its typed number, in the stored shape.
assert.deepEqual([transportFromLegacy({ vehicle_no: "gj 5 zz 42", name: "Own vehicle" }).mode, transportFromLegacy({ vehicle_no: "gj 5 zz 42", name: "Own vehicle" }).vehicle_no], ["COMPANY", "GJ-05ZZ-0042"])
// challanGaps uses the mode rule when snapshot.transport is there, and the old rule otherwise.
const plant = { legal_name: "P", address: "A", gstin: "24AAAAA0000A1Z5" }
const customer = { name: "Garden Silk Mills", address: "Surat" }
const items = [{ total_pcs: 95, net_weight: 3.2 }]
assert.deepEqual(challanGaps({ ...own, company: plant, customer, items }), [])
assert.deepEqual(challanGaps({ company: plant, customer, items, transport: { mode: "COMPANY", vehicle_no: "" }, transporter: { vehicle_no: "", name: "Own vehicle" } }).map((gap) => gap.key), ["vehicle_no", "driver"])
assert.deepEqual(challanGaps({ company: plant, customer, items, transporter: { vehicle_no: "", name: "" } }).map((gap) => gap.key), ["vehicle_no", "transporter"])

// ── Trip close checks ──────────────────────────────────────────────────────────────────────────
const mock = checkTripClose({ opening: 67971, closing: 68246, routeKm: 270, kmRequired: true })
assert.equal(mock.actualKm, 275)
assert.equal(mock.routePct, 2)
assert.deepEqual(mock.errors, [])
assert.deepEqual(mock.warnings, [])
assert.ok(checkTripClose({ opening: 100, closing: 90, routeKm: null, kmRequired: true }).errors[0].startsWith("Closing km"))
const long = checkTripClose({ opening: 0, closing: 1600, routeKm: null, kmRequired: true })
assert.equal(long.needsLongConfirm, true)
assert.equal(long.errors.length, 1)
assert.equal(checkTripClose({ opening: 0, closing: 1600, routeKm: null, kmRequired: true, confirmLong: true }).errors.length, 0)
const over = checkTripClose({ opening: 0, closing: 340, routeKm: 270, kmRequired: true })
assert.equal(over.warnings.length, 1) // 340 > 270 × 1.25 = 337.5: flagged, not refused
assert.equal(over.errors.length, 0)
assert.equal(checkTripClose({ opening: 0, closing: 337, routeKm: 270, kmRequired: true }).warnings.length, 0)
// A transporter trip: km optional.
assert.deepEqual(checkTripClose({ opening: "", closing: "", routeKm: 270, kmRequired: false }).errors, [])

// ── The plan's worked example: 275 km × ₹13.78 + ₹550 = ₹4,340 over 2,000 kg → ₹2.17/kg ───────
assert.equal(expensesTotal({ unloading: 200, food: 200, incentive: 150 }), 550)
const tripCost = round2(275 * 13.78 + 550)
assert.equal(Math.round(tripCost), 4340)
assert.deepEqual(shareByKg(4340, [{ net_kg: 1200 }, { net_kg: 800 }]), [2604, 1736])
assert.equal(round2(4340 / 2000), 2.17)
assert.deepEqual(shareByKg(100, [{ net_kg: 0 }]), [0])
// 120 km on 12 L gives 10 km/L (the PDF's case).
assert.equal(mileage(120 / 12, fuelUnitFor("DIESEL")), "10 km/L")
assert.equal(mileage(4221 / 707.87, fuelUnitFor("CNG")), "5.96 km/kg")
assert.equal(mileage(null, "L"), "—")

// ── Formatting and small rules ─────────────────────────────────────────────────────────────────
assert.equal(money(150000), "₹1,50,000.00")
assert.equal(money(-12.5), "−₹12.50")
assert.equal(perKg(2.17), "₹2.17/kg")
assert.equal(normaliseVehicleNo("gj15av7527"), "GJ-15AV-7527")
assert.equal(normaliseVehicleNo("GJ 15 AV 7527"), "GJ-15AV-7527")
// The same shape the server stores: district 2 digits, number 4 digits (the gate match compares these).
assert.equal(normaliseVehicleNo("gj5ab42"), "GJ-05AB-0042")
assert.equal(normaliseVehicleNo("forklift 2"), "FORKLIFT-2")
assert.equal(fuelUnitFor("CNG"), "kg")
assert.equal(fuelUnitFor("NONE"), null)
assert.equal(vehicleFitsMode("TEMPO", "COMPANY"), true)
assert.equal(vehicleFitsMode("FORKLIFT", "COMPANY"), false)
assert.equal(vehicleFitsMode("TWO_WHEELER", "TWO_FOUR_WHEELER"), true)
assert.equal(docState("2026-11-20", "2026-11-29").tone, "rose")
assert.equal(docState("2026-12-10", "2026-11-29").tone, "amber")
assert.equal(docState("2027-03-01", "2026-11-29").tone, "emerald")
assert.equal(canTransport("editClosed", ["Transport"]), false)
assert.equal(canTransport("editClosed", ["PlantManager"]), true)
assert.equal(canTransport("trips", ["Dispatch"]), true)
assert.equal(canTransport("costs", ["Dispatch"]), false)
assert.equal(canTransport("reports", ["Accounts"]), true)
assert.equal(canTransport("masters", ["Owner"]), true)

console.log("transport tests passed")
