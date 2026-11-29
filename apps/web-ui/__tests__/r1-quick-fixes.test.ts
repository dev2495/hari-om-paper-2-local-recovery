import assert from "node:assert/strict"

import { colourWithoutVendor, vendorNamesOf } from "../lib/parchment-colour"
import { noTypeRuleText, ownBandsFor, rangeText } from "../lib/qc-bands"
import { issuedOnState, shiftHours } from "../lib/shift"

// ── COBB wording (client 29 Nov 2026): a line band is used; the message only says there is no type-wide rule ──
const items = [
  { item_code: "KRAFT-230-18BF", name: "Kraft 230 GSM 18 BF", bands: { cobb: { min: 105, max: 125, source: "ITEM" } } },
  { item_code: "KRAFT-180-16BF", name: "Kraft 180", bands: { cobb: { min: null, max: null, source: null } } },
  { item_code: "KRAFT-300", name: "Kraft 300", bands: { cobb: { min: 90, max: 110, source: "GROUP" } } },
]
const own = ownBandsFor("cobb", items, [], "s")
assert.deepEqual(own, [{ scope: "ITEM", name: "KRAFT-230-18BF", detail: "Kraft 230 GSM 18 BF", text: "105–125 s" }])
assert.equal(noTypeRuleText("COBB", "paper", own), "No rule for every line · COBB band set on 1 paper line — KRAFT-230-18BF (105–125 s)")
const withGroup = ownBandsFor("cobb", items, [{ scope: "GROUP", scope_key: "Kraft 300", parameter_key: "cobb", mode: "RANGE", min_value: 90, max_value: 110 }], "s")
assert.equal(noTypeRuleText("COBB", "paper", withGroup, 1), "No rule for every line · COBB band set on 1 paper line and 1 group — Kraft 300 (90 to 110 s) and 1 more")
assert.match(noTypeRuleText("COBB", "paper", []), /readings are recorded only/)
assert.equal(rangeText({ min: 18, max: null }), "at least 18")

// ── Issued on (back-dated issue, client 29 Nov 2026) ─────────────────────────────────────────────
const now = new Date("2026-11-29T04:30:00Z") // 10:00 IST: Shift A of 29 Nov
assert.deepEqual(
  (({ isNow, backdated, error, request }) => ({ isNow, backdated, error, request }))(issuedOnState(null, false, now)),
  { isNow: true, backdated: false, error: "", request: undefined },
)
const twoBack = issuedOnState({ date: "2026-11-27", shift: "B" }, false, now)
assert.equal(twoBack.backdated, true)
assert.equal(twoBack.label, "Shift B · 27 Nov")
assert.equal(twoBack.dayText, "Fri 27 Nov")
assert.deepEqual(twoBack.request, { date: "2026-11-27", shift: "B" })
assert.equal(shiftHours("2026-11-27", "B"), "20:00 on 27 Nov to 08:00 on 28 Nov")
assert.match(issuedOnState({ date: "2026-11-29", shift: "B" }, true, now).error, /has not started yet/)
assert.match(issuedOnState({ date: "2026-11-24", shift: "A" }, false, now).error, /5 days back/)
assert.equal(issuedOnState({ date: "2026-11-24", shift: "A" }, true, now).error, "")
assert.equal(issuedOnState({ date: "2026-11-29", shift: "A" }, false, now).isNow, true)


// ── Full parchment colour name on the job card and box labels (client 29 Nov 2026) ───────────────
const vendors = vendorNamesOf([{ name: "SAGAR POLYFILMS" }, { name: "  Shree  Coaters " }, {}])
assert.deepEqual(vendors, ["SAGAR POLYFILMS", "Shree Coaters"])
assert.equal(colourWithoutVendor("BLACK ZIG ZAG / SAGAR POLYFILMS", vendors), "BLACK ZIG ZAG")
assert.equal(colourWithoutVendor("RED / WHITE STRIPE", vendors), "RED / WHITE STRIPE")
assert.equal(colourWithoutVendor("RED / WHITE STRIPE / shree coaters", vendors), "RED / WHITE STRIPE")
assert.equal(colourWithoutVendor("  GOLD   / SAGAR  POLYFILMS ", vendors), "GOLD")
assert.equal(colourWithoutVendor("BLUE/GREEN", vendors), "BLUE/GREEN")
assert.equal(colourWithoutVendor("", vendors), "")
assert.equal(colourWithoutVendor("RED / WHITE", []), "RED / WHITE")
console.log("r1-quick-fixes: ok")
