/* Scenarios for ui_2026_11_29.cjs (29 Nov 2026 release). Each takes (browser, ...args). */
const fs = require("fs")
const path = require("path")
const { ADMIN, newPage, go, shot, allViews } = require("./ui_2026_11_29.cjs")

const OUT = process.env.UI_OUT || require("os").tmpdir()

async function pick(page, label, text) {
  const box = page.locator(`input[role=combobox][aria-label="${label}"]`).first()
  await box.click()
  await box.fill(text)
  await page.waitForTimeout(600)
  await page.getByRole("option").filter({ hasText: text }).first().click()
}

module.exports = {
  /** A company-vehicle challan for one box, sealed through the screen; the request body is saved for the API script. */
  async challan_company(browser, jobCardId, vehicleText, driverText, boxCode) {
    const page = await newPage(browser, "nverify.dispatch.a@example.com")
    await go(page, `/logistics/dispatch/new?job_card_id=${jobCardId}`, 4000)
    await page.getByRole("button", { name: "Clear", exact: true }).click()
    await page.getByRole("checkbox", { name: new RegExp(`Box ${boxCode}`) }).check()
    await pick(page, "Vehicle", vehicleText)
    await page.waitForTimeout(800)
    const driverValue = await page.getByRole("combobox", { name: "Driver" }).inputValue()
    if (!driverValue) await pick(page, "Driver", driverText)
    await page.locator("#challan-helpers").fill("1")
    await page.locator("#challan-transport, section:has-text('How the goods leave')").first().scrollIntoViewIfNeeded().catch(() => {})
    await shot(page, "dispatch-challan-transport-company-desktop-light")
    let body = null
    page.on("request", (req) => { if (req.method() === "POST" && /\/api\/dispatch\/?$/.test(new URL(req.url()).pathname)) body = req.postDataJSON() })
    await page.getByTestId("challan-seal").click()
    await page.getByTestId("challan-confirm-seal").click()
    await page.waitForTimeout(6000)
    fs.writeFileSync(path.join(OUT, "challan_company_body.json"), JSON.stringify(body, null, 1))
    console.log("sealed; url", page.url())
    console.log(await page.locator("main").innerText().then((t) => t.slice(0, 1500)))
    await shot(page, "dispatch-challan-sealed-desktop-light")
  },
}

/** Every new or changed screen in 4 views (desktop/phone × light/dark); prints overflow, console errors and raw ids. */
const SCREENS = [
  ["nverify.store.a@example.com", "/inventory/reels/issue", "inventory-reel-issue"],
  ["nverify.store.a@example.com", "/inventory/production-issue", "inventory-material-issue"],
  ["nverify.store.a@example.com", "/inventory/issue-history", "inventory-issue-history"],
  ["nverify.qc.a@example.com", "/quality/incoming", "quality-incoming"],
  ["nverify.qc.a@example.com", "/quality/material-standards", "quality-material-standards"],
  ["nverify.transport.a@example.com", "/transport/trips", "transport-trips"],
  ["nverify.transport.a@example.com", "/transport/fuel", "transport-fuel"],
  ["nverify.transport.a@example.com", "/transport/maintenance", "transport-maintenance"],
  ["nverify.transport.a@example.com", "/transport/driver-pay", "transport-driver-pay"],
  ["nverify.transport.a@example.com", "/transport/reports", "transport-reports"],
  ["nverify.transport.a@example.com", "/masters/transport", "masters-transport-vehicles"],
  ["nverify.transport.a@example.com", "/masters/transport?tab=drivers", "masters-transport-drivers"],
  ["nverify.transport.a@example.com", "/masters/transport?tab=transporters", "masters-transport-transporters"],
  ["nverify.transport.a@example.com", "/masters/transport?tab=stations", "masters-transport-stations"],
  ["nverify.accounts.a@example.com", "/transport/reports", "transport-reports-accounts"],
  ["nverify.watchman.a@example.com", "/gate?tab=out", "gate-goods-out"],
  ["nverify.dispatch.a@example.com", "/logistics/dispatch", "dispatch-register"],
]
module.exports.survey = async function survey(browser, only, viewsArg) {
  const views = viewsArg === "all" ? [["desktop", "light"], ["desktop", "dark"], ["phone", "light"], ["phone", "dark"]] : [["desktop", "light"], ["phone", "dark"]]
  for (const [email, url, name] of SCREENS) {
    if (only && only !== "-" && !name.includes(only)) continue
    for (const [size, theme] of views) {
      const page = await newPage(browser, email, { size, theme })
      const errors = []
      page.on("console", (m) => { if (m.type() === "error") errors.push(m.text().slice(0, 160)) })
      page.on("response", (r) => { if (r.status() >= 400 && r.url().includes("/api/")) errors.push(`${r.status()} ${new URL(r.url()).pathname}`) })
      await go(page, url, 3500)
      await shot(page, `${name}-${size}-${theme}`)
      const info = await page.evaluate(() => {
        const text = document.querySelector("main")?.innerText || document.body.innerText
        const uuids = (text.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g) || []).length
        const rawCodes = (text.match(/\b(COMPANY|TRANSPORTER|CUSTOMER_PICKUP|TWO_FOUR_WHEELER|SPARE_CHANGE|REGULAR_SERVICE|PREVIOUS_DAY_OPEN|KM_OVER_ROUTE|AWAITING_KM_24H|OPENING_GAP|undefined|NaN|null)\b/g) || [])
        return { overflow: document.documentElement.scrollWidth - window.innerWidth, uuids, rawCodes: Array.from(new Set(rawCodes)), head: text.slice(0, 300).replace(/\s+/g, " ") }
      })
      console.log(JSON.stringify({ name, size, theme, url: page.url().replace(/^https?:\/\/[^/]+/, ""), ...info, errors: Array.from(new Set(errors)).slice(0, 6) }))
      await page.context().close()
    }
  }
}

const say = (ok, what, detail = "") => console.log(`${ok ? "PASS" : "FAIL"}  ${what}${detail ? `  ↳ ${String(detail).slice(0, 240)}` : ""}`)

/** Trips desk: incentive pre-fill, close checks, closed drawer with cost split, closed-trip edit by role. */
module.exports.trips = async function trips(browser, tripNo, tripId, skipClose) {
  const page = await newPage(browser, "nverify.transport.a@example.com")
  if (!skipClose) {
  await go(page, "/transport/trips", 3500)
  const card = page.getByTestId("open-trip-card").filter({ hasText: tripNo }).first()
  await card.scrollIntoViewIfNeeded()
  const incentive = await card.getByTestId("trip-incentive").inputValue()
  say(Number(incentive) > 0, "incentive pre-filled from the driver's default", incentive)
  const closing = card.getByTestId("trip-closing-km")
  const opening = Number(await card.getByTestId("trip-opening-km").inputValue())
  await closing.fill(String(opening - 10))
  await card.getByTestId("trip-close-submit").click()
  await page.waitForTimeout(600)
  const below = await card.innerText()
  say(/less than|lower|below/i.test(below), "closing < opening refused on screen", below.match(/[^\n]*(less than|lower|below)[^\n]*/i)?.[0])
  await closing.fill(String(opening + 1600))
  await page.waitForTimeout(500)
  say(await card.getByTestId("trip-confirm-long").isVisible(), "> 1,500 km asks for the tick")
  await closing.fill(String(opening + 350))
  await page.waitForTimeout(500)
  const over = await card.getByTestId("trip-over-route").isVisible().catch(() => false)
  say(over, "over-route warning shown (350 km vs route 270)")
  await card.getByTestId("trip-food").fill("100")
  await shot(page, "transport-trip-close-desktop-light", { full: false })
  await card.getByTestId("trip-close-submit").click()
  await page.waitForTimeout(3000)
  const notice = await page.getByTestId("trip-closed-notice").innerText().catch(() => "")
  say(Boolean(notice), "trip closed with a notice", notice.replace(/\s+/g, " "))
  await shot(page, "transport-trip-closed-notice-desktop-light", { full: false })
  }
  // Closed trip drawer with the cost split by kg.
  await go(page, `/transport/trips?status=CLOSED&trip=${tripId}`, 3500)
  const drawer = page.getByTestId("trip-drawer")
  const text = await drawer.innerText().catch(() => "")
  say(/₹/.test(text) && /kg/.test(text) && (await page.getByTestId("trip-cost").count()) > 0, "closed trip drawer shows cost and ₹/kg split", text.replace(/\s+/g, " ").slice(0, 200))
  say(!(await page.getByTestId("trip-edit-closed").count()), "Transport sees no edit on a closed trip")
  await shot(page, "transport-trip-drawer-desktop-light", { full: false })
  await page.context().close()
  for (const [size, theme] of [["phone", "light"], ["phone", "dark"], ["desktop", "dark"]]) {
    const p = await newPage(browser, "nverify.transport.a@example.com", { size, theme })
    await go(p, `/transport/trips?status=CLOSED&trip=${tripId}`, 3500)
    await shot(p, `transport-trip-drawer-${size}-${theme}`, { full: false })
    await p.context().close()
  }
  const pm = await newPage(browser, "nverify.pm.a@example.com")
  await go(pm, `/transport/trips?status=CLOSED&trip=${tripId}`, 3500)
  const edit = pm.getByTestId("trip-edit-closed")
  say(await edit.isVisible(), "PlantManager can edit a closed trip")
  if (await edit.isVisible()) {
    await edit.click()
    await pm.waitForTimeout(800)
    await pm.getByTestId("trip-drawer").getByTestId("trip-food").fill("150")
    const reason = pm.getByLabel(/reason|why/i).first()
    await reason.fill("Lunch bill came in late")
    await pm.getByTestId("trip-drawer").getByTestId("trip-close-submit").click()
    await pm.waitForTimeout(2500)
    const after = await pm.getByTestId("trip-drawer").innerText()
    say(/Lunch bill came in late|150/.test(after), "closed trip edited with a reason", after.replace(/\s+/g, " ").slice(0, 200))
    await shot(pm, "transport-trip-edit-closed-desktop-light", { full: false })
  }
  await pm.context().close()
}

/** Reports: every report opens, shows a table or an empty state, and downloads its Excel. */
module.exports.reports = async function reports(browser, email = "nverify.transport.a@example.com", tag = "transport") {
  const keys = ["customer-cost", "vehicle-monthly", "mileage", "km", "driver-benefit", "maintenance-history", "tyre-life", "transporter-payable"]
  const page = await newPage(browser, email)
  for (const key of keys) {
    await go(page, `/transport/reports?report=${key}`, 3000)
    const body = await page.locator("main").innerText()
    const bad = body.match(/\b(NaN|undefined|null|Invalid Date)\b/)
    const [download] = await Promise.all([page.waitForEvent("download", { timeout: 20000 }).catch(() => null), page.getByTestId("report-excel").click()])
    const name = download ? download.suggestedFilename() : ""
    if (download) await download.saveAs(path.join(OUT, name))
    const size = download ? fs.statSync(path.join(OUT, name)).size : 0
    say(!bad && /\.xlsx$/.test(name) && size > 2000, `${tag} report ${key}: loads + Excel`, `${name} ${size} B${bad ? ` raw "${bad[0]}"` : ""}`)
    if (["customer-cost", "vehicle-monthly", "mileage"].includes(key)) await shot(page, `transport-report-${key}-desktop-light`)
  }
  for (const [size, theme] of [["desktop", "dark"], ["phone", "light"], ["phone", "dark"]]) {
    const p = await newPage(browser, email, { size, theme })
    await go(p, "/transport/reports?report=customer-cost", 3000)
    await shot(p, `transport-report-customer-cost-${size}-${theme}`)
    await p.context().close()
  }
  await page.context().close()
}

/** Gate goods-out: the typed vehicle no. shows its open trip; an unknown one an amber note; nothing blocks. */
module.exports.gate = async function gate(browser, knownNo) {
  for (const [size, theme] of [["desktop", "light"], ["phone", "light"], ["phone", "dark"], ["desktop", "dark"]]) {
    const page = await newPage(browser, "nverify.watchman.a@example.com", { size, theme })
    await go(page, "/gate?tab=out", 3000)
    const gateCard = page.getByText("Main gate").first()
    if (await gateCard.isVisible().catch(() => false)) { await gateCard.click(); await page.waitForTimeout(2000) }
    if (!(await page.getByTestId("gate-out-vehicle").count())) {
      const tab = page.getByRole("tab", { name: /goods out/i }).or(page.getByRole("button", { name: /goods out/i })).first()
      if (await tab.count()) { await tab.click(); await page.waitForTimeout(1500) }
    }
    const input = page.getByTestId("gate-out-vehicle").first()
    if (!(await input.count())) { say(false, "gate goods-out vehicle field present", page.url()); await page.context().close(); continue }
    await input.fill(knownNo)
    await page.waitForTimeout(2500)
    const match = await page.getByTestId("gate-trip-match").innerText().catch(() => "")
    if (size === "desktop" && theme === "light") say(/Trip TR\//.test(match), "known vehicle shows its open trip", match)
    await shot(page, `gate-goods-out-trip-match-${size}-${theme}`, { full: false })
    await input.fill("GJ01XX9999")
    await page.waitForTimeout(2500)
    const none = await page.getByTestId("gate-trip-match").innerText().catch(() => "")
    if (size === "desktop" && theme === "light") {
      say(/No open trip/.test(none), "unknown vehicle shows the amber note", none)
      const buttons = await page.locator("main button:not([disabled])").allInnerTexts()
      say(buttons.some((b) => /out|save|record/i.test(b)), "the truck is never held (goods-out button enabled)", buttons.filter((b) => /out|save|record/i.test(b)).join(" | "))
      await shot(page, `gate-goods-out-unknown-${size}-${theme}`, { full: false })
    }
    await page.context().close()
  }
}

/** Who lands where and sees what. */
module.exports.roles = async function roles(browser) {
  for (const [email, want, name] of [["nverify.transport.a@example.com", "/transport/trips", "transport"], ["nverify.accounts.a@example.com", "/transport/reports", "accounts"], ["nverify.watchman.a@example.com", "/gate", "watchman"]]) {
    const page = await newPage(browser, email)
    await page.waitForTimeout(2500)
    const landed = new URL(page.url()).pathname
    const nav = await page.locator("aside, nav").first().innerText().catch(() => "")
    say(landed.startsWith(want), `${name} lands on ${want}`, landed)
    console.log(`   ${name} sidebar: ${nav.replace(/\s+/g, " ").slice(0, 300)}`)
    await shot(page, `system-landing-${name}-desktop-light`, { full: false })
    await page.context().close()
  }
}

/** Incoming QC by bill: weigh + accept one reel → locked row; QC changes it to Hold; InwardQC sees no Change;
 * Accept all weighed skips the decided row; phone cards. */
module.exports.incoming = async function incoming(browser, billKey) {
  const url = `/quality/incoming?bill=${encodeURIComponent(billKey)}`
  const qc = await newPage(browser, "nverify.qc.a@example.com")
  await go(qc, url, 4000)
  const row0 = qc.getByTestId("bill-row-0")
  const code0 = (await row0.locator("td").first().innerText()).split("\n")[0].trim()
  if (await row0.locator("input[data-col='actual']").count()) {
    await row0.locator("input[data-col='actual']").fill(await row0.locator("td").nth(3).innerText().then((t) => t.replace(/,/g, "")))
    await qc.getByTestId("bill-save").first().click()
    await qc.waitForTimeout(4000)
  }
  const locked = await qc.getByTestId(`bill-decided-${code0}`).first().innerText().catch(() => "")
  say(/Accepted · usable/.test(locked) && /QC|Qc|nverify|,/.test(locked), "weigh + accept one reel → locked 'Accepted · usable · <name>, <time>'", locked.replace(/\s+/g, " "))
  await shot(qc, "quality-incoming-locked-desktop-light", { full: false })
  await qc.getByTestId(`bill-change-${code0}`).first().click()
  await qc.getByTestId("change-to-HOLD").click()
  await qc.getByTestId("change-decision-save").click()
  await qc.waitForTimeout(800)
  const err = await qc.getByTestId("change-reason-error").innerText().catch(() => "")
  say(Boolean(err), "Change decision needs a reason", err)
  await qc.getByTestId("change-reason-reason").click()
  await qc.locator("[data-testid^='change-reason-option-QD-RETEST']").click()
  const qcReason = qc.getByTestId("change-qc-reason-reason")
  if (await qcReason.count()) { await qcReason.click(); await qc.locator("[data-testid^='change-qc-reason-option-IQ-GSM']").click() }
  await shot(qc, "quality-incoming-change-decision-desktop-light", { full: false })
  await qc.getByTestId("change-decision-save").click()
  await qc.waitForTimeout(3500)
  const held = await qc.getByTestId(`bill-decided-${code0}`).first().innerText().catch(() => "")
  say(/Held/.test(held) && /changed/.test(held), "QC: Change decision → Hold with a reason saved", held.replace(/\s+/g, " "))
  // Accept all weighed: weigh the other two, then accept all; the held row stays held.
  for (const index of [1, 2]) {
    const row = qc.getByTestId(`bill-row-${index}`)
    await row.locator("input[data-col='actual']").fill(await row.locator("td").nth(3).innerText().then((t) => t.replace(/,/g, "")))
  }
  await qc.getByTestId("bill-accept-all").click()
  await qc.waitForTimeout(500)
  await qc.getByTestId("bill-save").first().click()
  await qc.waitForTimeout(4500)
  const after = await qc.getByTestId("qc-entry").innerText()
  const heldStill = await qc.getByTestId(`bill-decided-${code0}`).first().innerText().catch(() => "")
  say(/Held/.test(heldStill) && (after.match(/Accepted · usable/g) || []).length >= 2, "Accept all weighed skips the decided row", heldStill.replace(/\s+/g, " "))
  await shot(qc, "quality-incoming-bill-desktop-light")
  await qc.context().close()
  const iq = await newPage(browser, "nverify.inwardqc.a@example.com")
  await go(iq, url, 4000)
  const changeButtons = await iq.locator("table [data-testid^='bill-change-']").count()
  const decidedRows = await iq.locator("table [data-testid^='bill-decided-']").count()
  say(decidedRows >= 3 && changeButtons === 0, "InwardQC-only user sees no Change decision", `${decidedRows} decided rows, ${changeButtons} change buttons`)
  await iq.context().close()
  for (const [size, theme] of [["phone", "light"], ["phone", "dark"], ["desktop", "dark"]]) {
    const p = await newPage(browser, "nverify.qc.a@example.com", { size, theme })
    await go(p, url, 4000)
    const ovf = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    if (size === "phone") say(ovf <= 2 && (await p.getByTestId("bill-cards").count()) > 0, `phone card layout (${theme})`, `overflow ${ovf}px`)
    await shot(p, `quality-incoming-bill-${size}-${theme}`)
    await p.context().close()
  }
}

/** QC checks page: the COBB line band message, and "Set one rule for every line" opens the type editor on COBB. */
module.exports.cobb = async function cobb(browser) {
  for (const [email, name] of [["nverify.qc.a@example.com", "qc"], ["nverify.owner@example.com", "owner"]]) {
    const page = await newPage(browser, email)
    await go(page, "/quality/material-standards", 4000)
    const note = await page.getByTestId("qc-no-type-rule-cobb").innerText().catch(() => "")
    say(/COBB band set on 1 paper line — NVA-P350/.test(note) && /105–125 s/.test(note), `${name}: COBB message names the line and band`, note.replace(/\s+/g, " "))
    const link = page.getByTestId("qc-set-type-rule-cobb")
    if (await link.count()) {
      await link.scrollIntoViewIfNeeded()
      await shot(page, "quality-material-standards-cobb-desktop-light", { full: false })
      await link.click()
      await page.waitForURL(/masters\/inward-qc/, { timeout: 30000 })
      await page.waitForTimeout(4000)
      const focus = await page.getByTestId("band-focus").innerText().catch(() => "")
      say(page.url().includes("check=cobb") && /COBB/.test(focus), `${name}: 'Set one rule for every line' opens the all-paper editor on COBB`, `${new URL(page.url()).search} ${focus.replace(/\s+/g, " ").slice(0, 80)}`)
      await shot(page, "masters-inward-qc-cobb-focus-desktop-light", { full: false })
    } else console.log(`   ${name}: no "Set one rule" link (owner sets the rule)`)
    await page.context().close()
  }
}

/** Job card print and box labels: a colour whose own name has " / " prints in full; the vendor is dropped. */
module.exports.colour = async function colour(browser, jobCardId, colourName = "RED / WHITE STRIPE", vendor = "Amma") {
  const page = await newPage(browser, "nverify.pm.a@example.com")
  for (const [url, name] of [[`/production/job-cards/${jobCardId}/print`, "production-jobcard-print"], [`/production/box-labels?job_card_id=${jobCardId}`, "production-box-labels"]]) {
    await go(page, url, 6000)
    const text = await page.locator("body").innerText()
    const full = text.includes(colourName)
    const withVendor = text.includes(`${colourName} / ${vendor}`)
    const cut = /\bRED\b(?! \/ WHITE)/.test(text.replace(/RED \/ WHITE STRIPE/g, ""))
    say(full && !withVendor, `${name}: colour prints in full, vendor dropped`, `full=${full} withVendor=${withVendor} cutElsewhere=${cut}`)
    await shot(page, `${name}-desktop-light`)
  }
  await page.context().close()
}

/** Masters › Transport: add a vehicle; the duplicate number's 409 reads as a sentence; vehicle detail tiles. */
module.exports.masters = async function masters(browser, runTag) {
  const page = await newPage(browser, "nverify.transport.a@example.com")
  await go(page, "/masters/transport", 3500)
  await page.getByTestId("transport-master-add").click()
  await page.getByTestId("vehicle-no").fill(`gj 05 ui ${runTag}`)
  await page.getByTestId("vehicle-type").selectOption("TEMPO")
  await page.getByTestId("vehicle-fuel").selectOption("CNG").catch(() => {})
  await page.locator("#vehicle-odo").fill("12345")
  await shot(page, "masters-transport-vehicle-form-desktop-light", { full: false })
  await page.getByTestId("transport-master-save").click()
  await page.waitForTimeout(2500)
  const list = await page.getByTestId("vehicles-table").innerText().catch(() => "")
  say(list.includes(`GJ-05UI-${runTag}`), "vehicle added from the form, number normalised", `GJ-05UI-${runTag}`)
  await page.getByTestId("transport-master-add").click()
  await page.getByTestId("vehicle-no").fill("GJ15AV7527")
  await page.getByTestId("vehicle-type").selectOption("TEMPO")
  await page.getByTestId("transport-master-save").click()
  await page.waitForTimeout(2000)
  const form = await page.getByTestId("vehicle-form").innerText().catch(() => "")
  say(/already in (this plant's vehicle list|the master)/.test(form) && !/409|detail|\{/.test(form), "duplicate vehicle no. → plain 409 message in the form", form.match(/[^\n]*already[^\n]*/)?.[0])
  await shot(page, "masters-transport-vehicle-duplicate-desktop-light", { full: false })
  await page.keyboard.press("Escape")
  const id = await page.evaluate(async () => {
    const r = await fetch("/api/transport/vehicles?q=7527", { headers: { "X-Plant-ID": localStorage.getItem("hariom_active_plant") || "" } }); const j = await r.json(); return (j.items || [])[0]?.id
  })
  for (const [size, theme] of [["desktop", "light"], ["desktop", "dark"], ["phone", "light"], ["phone", "dark"]]) {
    const p = await newPage(browser, "nverify.transport.a@example.com", { size, theme })
    await go(p, `/masters/transport/vehicles/${id}`, 4000)
    if (size === "desktop" && theme === "light") {
      const t = await p.locator("main").innerText()
      say(/Documents/i.test(t) && /Tyre/i.test(t) && /Maintenance/i.test(t) && /trip/i.test(t), "vehicle detail shows documents, tyres, maintenance and trips", t.replace(/\s+/g, " ").slice(0, 200))
    }
    await shot(p, `masters-transport-vehicle-detail-${size}-${theme}`)
    await p.context().close()
  }
  await page.context().close()
}

/** Customer master: route km field. */
module.exports.customer = async function customer(browser) {
  const page = await newPage(browser, "nverify.owner@example.com")
  await go(page, "/masters/customers?edit=428f0273-3dcb-4aaa-aa48-c280c206a7d5", 5000)
  const field = page.getByTestId("customer-route-km").first()
  const value = await field.inputValue().catch(() => "")
  say(value === "135", "customer form shows route km (one way)", value)
  await field.scrollIntoViewIfNeeded().catch(() => {})
  await shot(page, "masters-customer-route-km-desktop-light", { full: false })
  await page.context().close()
}

/** Maintenance: a breakdown with a bill photo → the photo is in the Doc Vault against the entry. */
module.exports.maintenance = async function maintenance(browser, vehicleText, photoPath) {
  const page = await newPage(browser, "nverify.transport.a@example.com")
  await go(page, "/transport/maintenance", 3500)
  await page.getByTestId("maint-type-BREAKDOWN").click()
  await pick(page, "Vehicle", vehicleText)
  await page.locator("#m-garage").fill("UI garage")
  await page.locator("#m-bill").fill(`UI-${Date.now() % 100000}`)
  await page.getByTestId("m-total").fill("2750")
  await page.locator("#m-down").fill("1")
  await page.locator("#m-desc").fill("Clutch cable (UI check)")
  await page.locator("#m-photo").setInputFiles(photoPath)
  await shot(page, "transport-maintenance-entry-desktop-light", { full: false })
  const docs = []
  page.on("response", (r) => { if (r.url().includes("/api/documents") && r.request().method() === "POST") docs.push(r.status()) })
  await page.getByTestId("maint-save").click()
  await page.waitForTimeout(8000)
  const saved = await page.getByTestId("maint-saved").innerText().catch(() => "")
  say(/saved|recorded/i.test(saved) && docs.includes(200), "breakdown saved; bill photo uploaded to the Doc Vault", `${saved.replace(/\s+/g, " ")} · upload ${docs.join(",") || "none"}`)
  await page.getByTestId("maintenance-history").getByText("Clutch cable (UI check)").first().click().catch(() => {})
  await page.waitForTimeout(2500)
  const drawer = await page.getByTestId("maintenance-drawer").innerText().catch(() => "")
  say(/garage|bill/i.test(drawer) && /\.jpg|photo|page/i.test(drawer), "entry drawer lists the bill photo", drawer.replace(/\s+/g, " ").slice(0, 200))
  await shot(page, "transport-maintenance-drawer-desktop-light", { full: false })
  await page.context().close()
}

/** Reel issue desk: pick Issued on = 2 days back, Shift B; the history tags the row Back-dated. */
module.exports.issue = async function issue(browser, reelCode, backDate) {
  const page = await newPage(browser, "nverify.store.a@example.com")
  await go(page, "/inventory/reels/issue", 4000)
  await page.getByTestId("issued-on-date").fill(backDate)
  await page.getByTestId("issued-on-shift-B").click()
  await page.waitForTimeout(500)
  const words = await page.getByTestId("issued-on-words").innerText().catch(() => "")
  say(/Shift B/.test(words) && /back-dated|issued late|Back-dated/i.test(words + (await page.getByTestId("issued-on").innerText())), "Issued on picker shows the back-dated shift", words.replace(/\s+/g, " "))
  await shot(page, "inventory-reel-issue-backdated-desktop-light", { full: false })
  await page.getByPlaceholder(/Scan QR or type/i).fill(reelCode)
  await page.keyboard.press("Enter")
  await page.waitForTimeout(2000)
  const issueButton = page.getByRole("button", { name: /^Issue\b/ }).first()
  if (await issueButton.count()) { await issueButton.click(); await page.waitForTimeout(800) }
  const confirm = page.getByRole("button", { name: /Confirm|Issue \d|Issue reel/i }).first()
  if (await confirm.count()) { await confirm.click(); await page.waitForTimeout(3000) }
  await go(page, `/inventory/issue-history?from=${backDate}&to=${backDate}`, 4000)
  const hist = await page.locator("main").innerText()
  say(hist.includes(reelCode) && /Back-dated/i.test(hist), "issue history shows the Back-dated tag on that day", hist.match(new RegExp(`[^\\n]*${reelCode}[^\\n]*`))?.[0])
  await shot(page, "inventory-issue-history-backdated-desktop-light", { full: false })
  await page.context().close()
}

/** System › Users: the Transport and Accounts roles are offered when adding a user. */
module.exports.users = async function users(browser) {
  const page = await newPage(browser, ADMIN.email, { password: ADMIN.password })
  await go(page, "/system/users", 4000)
  const add = page.getByRole("button", { name: /add user|new user|invite/i }).first()
  if (await add.count()) { await add.click(); await page.waitForTimeout(1500) }
  const text = await page.locator("body").innerText()
  say(/\bTransport\b/.test(text) && /\bAccounts\b/.test(text), "System › Users offers the Transport and Accounts roles", (text.match(/[^\n]*(Transport|Accounts)[^\n]*/g) || []).slice(0, 4).join(" | "))
  await shot(page, "system-users-roles-desktop-light", { full: false })
  await page.context().close()
}

/** R2 screens in four views. */
module.exports.r2shots = async function r2shots(browser, openId, datedId, viewsArg) {
  const screens = [
    ["nverify.owner@example.com", "/purchase/open-orders", "purchase-open-orders"],
    ["nverify.owner@example.com", `/purchase/open-orders/${openId}`, "purchase-open-order-detail"],
    ["nverify.owner@example.com", "/purchase/open-orders/new", "purchase-open-order-new"],
    ["nverify.owner@example.com", "/purchase/scheduler", "purchase-planner"],
    ["nverify.owner@example.com", "/purchase/scheduler/calendar", "purchase-rm-calendar"],
    ["nverify.owner@example.com", `/purchase/${datedId}`, "purchase-dated-po"],
    ["nverify.store.a@example.com", "/purchase/inward", "purchase-goods-inward"],
    ["nverify.owner@example.com", "/purchase/reports/vendor-on-time", "purchase-vendor-on-time"],
    [ADMIN.email, "/system/plants", "system-plants-po-print"],
  ]
  const views = viewsArg === "all" ? [["desktop", "light"], ["desktop", "dark"], ["phone", "light"], ["phone", "dark"]] : [["desktop", "light"], ["phone", "dark"]]
  for (const [email, url, name] of screens) {
    for (const [size, theme] of views) {
      const page = await newPage(browser, email, { size, theme, password: email === ADMIN.email ? ADMIN.password : undefined })
      const errors = []
      page.on("response", (r) => { if (r.status() >= 400 && r.url().includes("/api/")) errors.push(`${r.status()} ${new URL(r.url()).pathname}`) })
      await go(page, url, 4500)
      await shot(page, `${name}-${size}-${theme}`)
      const info = await page.evaluate(() => {
        const text = document.querySelector("main")?.innerText || document.body.innerText
        return { overflow: document.documentElement.scrollWidth - window.innerWidth, uuids: (text.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g) || []).length,
          raw: Array.from(new Set(text.match(/\b(undefined|NaN|null|Invalid Date)\b/g) || [])), head: text.slice(0, 160).replace(/\s+/g, " ") }
      })
      console.log(JSON.stringify({ name, size, theme, ...info, errors: Array.from(new Set(errors)).slice(0, 5) }))
      await page.context().close()
    }
  }
}

/** The challan print of an old-style challan (no transport block) still shows vehicle, LR no. and transporter. */
module.exports.legacyprint = async function legacyprint(browser, jobCardId, dispatchId, vehicleNo) {
  const page = await newPage(browser, "nverify.dispatch.a@example.com")
  await go(page, `/logistics/dispatch/${jobCardId}/print?dispatch_id=${dispatchId}`, 5000)
  const text = await page.locator("body").innerText()
  say(text.includes(vehicleNo) && text.includes("OLD-LR") && text.includes("Old Roadways"), "legacy challan print shows vehicle, LR no. and transporter", `${text.includes(vehicleNo)} ${text.includes("OLD-LR")} ${text.includes("Old Roadways")}`)
  await shot(page, "dispatch-challan-print-legacy-desktop-light")
  await page.context().close()
}

/** Goods inward against a dated PO: the open PO quick actions (pull next delivery / make a dated PO) show. */
module.exports.inward = async function inward(browser, vendorName, poNo) {
  const page = await newPage(browser, "nverify.store.a@example.com")
  await go(page, "/purchase/inward", 4000)
  const selects = page.locator("main select")
  await selects.nth(1).selectOption({ label: vendorName })
  await page.waitForTimeout(1500)
  const option = await selects.nth(2).locator("option").filter({ hasText: poNo }).first().getAttribute("value")
  await selects.nth(2).selectOption(option)
  await page.waitForTimeout(3000)
  const actions = await page.getByTestId("grn-open-po-actions").innerText().catch(() => "")
  say(/Pull/i.test(actions) && /dated PO/i.test(actions), "Goods inward on a dated PO shows Pull next delivery + Make dated PO", actions.replace(/\s+/g, " ").slice(0, 200))
  await page.getByTestId("grn-open-po-actions").scrollIntoViewIfNeeded().catch(() => {})
  await shot(page, "purchase-goods-inward-open-po-actions-desktop-light", { full: false })
  await page.context().close()
}

/** One screen in four views: one <email> <url> <name>. */
module.exports.one = async function one(browser, email, url, name) {
  for (const [size, theme] of [["desktop", "light"], ["desktop", "dark"], ["phone", "light"], ["phone", "dark"]]) {
    const page = await newPage(browser, email, { size, theme })
    await go(page, url, 6000)
    await shot(page, `${name}-${size}-${theme}`)
    console.log(name, size, theme, "overflow", await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth))
    await page.context().close()
  }
}

/** Review M3 (29 Nov 2026): a held lot is re-tested on the sheet (fresh readings decide); Change decision offers only
 * Hold / Reject. `billKey` has two out-of-band held reels and one accepted reel (codes held1, held2, accepted). */
module.exports.retest = async function retest(browser, billKey, held1, held2, accepted) {
  const url = `/quality/incoming?bill=${encodeURIComponent(billKey)}`
  const qc = await newPage(browser, "nverify.qc.a@example.com")
  await go(qc, url, 4500)
  const box = qc.getByTestId(`bill-retest-${held1}`).first()
  const hint = await box.innerText().catch(() => "")
  say(/Re-test/.test(hint) && /GSM/.test(hint) && /stays held/.test(hint), "held row shows the re-test block (type GSM again)", hint.replace(/\s+/g, " "))
  // Change decision on the held row: Reject only, with the re-test note; never Accept.
  await qc.getByTestId(`bill-change-${held1}`).first().click()
  await qc.waitForTimeout(600)
  const heldTargets = await qc.locator("[data-testid^='change-to-']").evaluateAll((nodes) => nodes.map((node) => node.getAttribute("data-testid")))
  const note = await qc.getByTestId("change-decision-note").innerText().catch(() => "")
  say(JSON.stringify(heldTargets) === JSON.stringify(["change-to-REJECT"]) && /re-test/i.test(note), "Change decision on a held lot offers Reject only, and points to the re-test", `${heldTargets} · ${note}`)
  await shot(qc, "quality-incoming-change-held-desktop-light", { full: false })
  await qc.keyboard.press("Escape")
  await qc.waitForTimeout(400)
  await qc.getByTestId(`bill-change-${accepted}`).first().click()
  await qc.waitForTimeout(600)
  const acceptedTargets = await qc.locator("[data-testid^='change-to-']").evaluateAll((nodes) => nodes.map((node) => node.getAttribute("data-testid")))
  say(JSON.stringify(acceptedTargets) === JSON.stringify(["change-to-HOLD", "change-to-REJECT"]), "Change decision on an accepted lot offers Hold / Reject (no Accept)", String(acceptedTargets))
  await qc.keyboard.press("Escape")
  await qc.waitForTimeout(400)
  // Re-test in band on the sheet: show the checks, type GSM, the reason for closing the hold, save.
  const show = qc.getByTestId(`bill-retest-show-${held1}`).first()
  if (await show.count()) await show.click()
  await qc.getByLabel(`${held1} GSM`, { exact: true }).first().fill("352")
  const reason = qc.getByLabel(`${held1} reason`, { exact: true }).first()
  if (await reason.count()) await reason.selectOption({ index: 1 })
  await qc.waitForTimeout(400)
  await shot(qc, "quality-incoming-retest-desktop-light", { full: false })
  await qc.getByTestId("bill-save").first().click()
  await qc.waitForTimeout(4500)
  const after = await qc.getByTestId(`bill-decided-${held1}`).first().innerText().catch(() => "")
  say(/Accepted · usable/.test(after), "re-test in band on the sheet releases the held lot", after.replace(/\s+/g, " "))
  await qc.context().close()
  for (const theme of ["light", "dark"]) {
    const phone = await newPage(browser, "nverify.qc.a@example.com", { size: "phone", theme })
    await go(phone, url, 4500)
    const card = phone.getByTestId(`bill-retest-card-${held2}`).first()
    const ok = (await card.count()) > 0 && (await card.getByLabel(`${held2} GSM`, { exact: true }).count()) > 0
    const ovf = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    await card.scrollIntoViewIfNeeded().catch(() => {})
    say(ok && ovf <= 2, `phone card: re-test readings on the held reel (${theme})`, `overflow ${ovf}px`)
    await shot(phone, `quality-incoming-retest-phone-${theme}`, { full: false })
    await phone.context().close()
  }
  const dark = await newPage(browser, "nverify.qc.a@example.com", { theme: "dark" })
  await go(dark, url, 4500)
  await shot(dark, "quality-incoming-retest-desktop-dark", { full: false })
  await dark.context().close()
}

/** Final fix round: on the phone the driver-phone link is ≥ 44 px tall; a 0 km close of a trip with a challan asks
 * for "The vehicle did not move" and is not sent without it. */
module.exports.zerokm = async function zerokm(browser, tripNo) {
  const page = await newPage(browser, "nverify.transport.a@example.com", { size: "phone" })
  await go(page, "/transport/trips", 3500)
  const card = page.getByTestId("open-trip-card").filter({ hasText: tripNo }).first()
  await card.scrollIntoViewIfNeeded()
  const tel = card.locator('a[href^="tel:"]').first()
  const box = await tel.boundingBox()
  say(Boolean(box) && box.height >= 44, "driver phone link is at least 44 px tall on the phone", box && `${Math.round(box.width)} × ${Math.round(box.height)}`)
  const opening = await card.getByTestId("trip-opening-km").inputValue()
  await card.getByTestId("trip-closing-km").fill(opening)
  await page.waitForTimeout(400)
  const tick = card.getByTestId("trip-confirm-no-move")
  say(await tick.isVisible(), "0 km on a trip with a challan shows 'The vehicle did not move'")
  let sent = false
  page.on("request", (request) => { if (request.method() === "POST" && /\/close$/.test(request.url())) sent = true })
  await card.getByTestId("trip-close-submit").click()
  await page.waitForTimeout(800)
  const text = await card.innerText()
  say(!sent && /did not move/.test(text), "without the tick nothing is sent and the reason is shown", text.match(/[^\n]*same as the opening km[^\n]*/)?.[0])
  await shot(page, "transport-trip-zero-km-phone-light", { full: false })
  await page.context().close()
}
