import assert from "node:assert/strict"

import { compareWords, dateShort, dateWords, days, inr, inrShort, inrTick, inrWords, num, pct, qty, rangeWords, share, stageWords, statusWords, words } from "../components/reports/frame/format"
import { granularityFor, presetRange, previousPeriod, resolvePeriod, shortRange } from "../components/reports/frame/period"

// 30 Nov 2026 Reports R0: the frame's words and periods.

// Money: lakh and crore on tiles, exact rupees in tables, never "K".
assert.deepEqual(inrShort(1_26_29_915.75), { main: "₹1.26", unit: "crore" })
assert.deepEqual(inrShort(38_60_000), { main: "₹38.6", unit: "lakh" })
assert.deepEqual(inrShort(1_21_000), { main: "₹1.21", unit: "lakh" })
assert.equal(inrWords(48_200), "₹48,200")
assert.equal(inr(1_26_29_915.75), "₹1,26,29,916")
assert.equal(inrTick(3_80_000), "₹3.8 L")
assert.equal(inrTick(1_20_00_000), "₹1.2 Cr")
assert.ok(!inrWords(83_900).includes("K"))

// Numbers with units, not measured is "—" (never 0).
assert.equal(num(150000), "1,50,000")
assert.equal(qty(134400, "pcs"), "1,34,400 pcs")
assert.equal(qty(1, "orders"), "1 order")
assert.equal(pct(null), "—")
assert.equal(pct(92.44), "92.4%")
assert.equal(share(5, 0), null)
assert.equal(days(2.44), "2.4 days")

// Dates: 30 Nov 2026, three-letter months.
assert.equal(dateWords("2026-11-30"), "30 Nov 2026")
assert.equal(dateShort("2026-09-28"), "28 Sep")
assert.equal(rangeWords("2026-11-01", "2026-11-30"), "1–30 Nov 2026")
assert.equal(rangeWords("2026-10-28", "2026-11-03"), "28 Oct – 3 Nov 2026")
assert.equal(rangeWords("2025-12-01", "2026-01-05"), "1 Dec 2025 – 5 Jan 2026")

// Codes as words.
assert.equal(stageWords("WINDER"), "Winding")
assert.equal(statusWords("SHORT_CLOSED"), "Short closed")
assert.equal(words("SOME_NEW_CODE"), "Some new code")

// Compare lines.
assert.equal(compareWords(38.6, 34.5, "Oct")?.text, "▲ 12% vs Oct")
assert.equal(compareWords(86, 90, "Oct", "points")?.text, "▼ 4 points vs Oct")
assert.equal(compareWords(5, 0, "Oct"), null)
assert.equal(compareWords(null, 4, "Oct"), null)

// Periods (the same rule as the server's previous_period).
assert.deepEqual(previousPeriod("2026-11-01", "2026-11-30"), { from: "2026-10-01", to: "2026-10-31" })
assert.deepEqual(previousPeriod("2026-03-01", "2026-03-31"), { from: "2026-02-01", to: "2026-02-28" })
assert.deepEqual(previousPeriod("2026-12-01", "2026-12-15"), { from: "2026-11-01", to: "2026-11-15" })
assert.deepEqual(previousPeriod("2026-10-01", "2026-11-30"), { from: "2026-08-01", to: "2026-09-30" })
assert.deepEqual(previousPeriod("2026-11-24", "2026-11-30"), { from: "2026-11-17", to: "2026-11-23" })
assert.deepEqual(previousPeriod("2026-11-05", "2026-11-20"), { from: "2026-10-20", to: "2026-11-04" })
assert.deepEqual(presetRange("last-month", "2026-11-30"), { from: "2026-10-01", to: "2026-10-31" })
assert.deepEqual(presetRange("quarter", "2026-11-30"), { from: "2026-10-01", to: "2026-11-30" })
assert.deepEqual(presetRange("7d", "2026-11-30"), { from: "2026-11-24", to: "2026-11-30" })

const month = resolvePeriod({}, "this-month", "2026-11-30")
assert.equal(month.preset, "this-month")
assert.equal(month.tag, "Nov")
assert.equal(month.compareLabel, "Oct")
const today = resolvePeriod({ period: "today" }, "this-month", "2026-11-30")
assert.equal(today.compareLabel, "yesterday")
const custom = resolvePeriod({ period: "custom", from: "2026-11-20", to: "2026-11-05" }, "this-month", "2026-11-30")
assert.deepEqual([custom.from, custom.to], ["2026-11-05", "2026-11-20"])
const junk = resolvePeriod({ period: "custom", from: "bad" }, "this-month", "2026-11-30")
assert.equal(junk.preset, "this-month")
assert.equal(resolvePeriod({ period: "quarter" }, "this-month", "2026-11-30").tag, "Q3")
assert.equal(shortRange("2026-11-01", "2026-11-15", "2026-12-15"), "1–15 Nov")
assert.equal(granularityFor("2026-11-24", "2026-11-30"), "day")
assert.equal(granularityFor("2026-11-01", "2026-11-30"), "week")
assert.equal(granularityFor("2026-06-01", "2026-11-30"), "month")

console.log("report-frame: ok")
