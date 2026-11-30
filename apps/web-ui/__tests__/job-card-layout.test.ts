import assert from "node:assert/strict"

import { CLIENT_LAYOUT, fitsOneSheet, frontHeightMm, maxRowsFor, withDefaults } from "../lib/job-card-layout"

// Same height model as production-service job_card_layout.front_height_mm (client preset 270.1 mm).
assert.equal(frontHeightMm(CLIENT_LAYOUT), 270.1)
assert.ok(fitsOneSheet(CLIENT_LAYOUT))
const previous = withDefaults({ ...CLIENT_LAYOUT, reading_ranges: "PRINT", dispatch: "FRONT", rows: { winder: 4, oven: 4, process: 4 }, run_rows: { winder: 2, process: 3 } })
assert.equal(frontHeightMm(previous), 310.3)
assert.ok(fitsOneSheet(previous))
// A crowded card offers fewer rows than the hard maximum.
const crowded = withDefaults({ ...previous, rows: { winder: 8, oven: 6, process: 2 } })
assert.ok(maxRowsFor(crowded, "process") < 8)
// Dispatch on the back is one choice: the back block follows it.
assert.equal(withDefaults({ dispatch: "FRONT", back_blocks: { ...CLIENT_LAYOUT.back_blocks, dispatch: true } }).back_blocks.dispatch, false)
// Unknown or missing header boxes fall back to the client preset, always 12.
const odd = withDefaults({ header: [{ field: "vendor" }, { field: "nope" as any }] })
assert.equal(odd.header.length, 12)
assert.equal(odd.header[0].field, "vendor")
assert.equal(odd.header[1].field, CLIENT_LAYOUT.header[1].field)
console.log("job-card-layout tests passed")
