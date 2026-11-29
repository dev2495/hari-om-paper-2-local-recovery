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
