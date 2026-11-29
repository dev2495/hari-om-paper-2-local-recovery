/* Scenarios for ui_2026_11_29.cjs (29 Nov 2026 release). Each takes (browser, ...args). */
const fs = require("fs")
const path = require("path")
const { newPage, go, shot, allViews } = require("./ui_2026_11_29.cjs")

const OUT = process.env.UI_OUT || require("os").tmpdir()

async function pick(page, label, text) {
  const box = page.getByRole("combobox", { name: label })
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
