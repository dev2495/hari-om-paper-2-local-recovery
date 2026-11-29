#!/usr/bin/env node
/*
 * NEVER POINT THIS AT LIVE. It signs in with test users and saves data through the screens. It refuses to run
 * unless ERP_ISOLATED_VERIFY=1 is set, the web UI is on loopback and ERP_DB_PREFIX is the isolated hariom_nverify_.
 *
 * Browser checks and screenshots for the 29 Nov 2026 release (R1 + R3), headless Chromium via Playwright.
 * Local stack only. Test users from orchestration/RUNBOOK.md; passwords from E2E_USER_PASSWORD and
 * E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD, defaulting to the local test values only once the guard passed.
 *
 *   . orchestration/local_env.sh && cd apps/web-ui && node ../../scripts/e2e/ui_2026_11_29.cjs <scenario> [args...]
 *
 * Screenshots go to SHOTS (default ../orchestration/e2e-shots), named <area>-<screen>-<desktop|phone>-<light|dark>.jpg.
 */
const path = require("path")
const fs = require("fs")
const { chromium } = require(require.resolve("playwright", { paths: [path.join(__dirname, "../../apps/web-ui")] }))

const BASE = process.env.UI_BASE || "http://127.0.0.1:23000"
const ISOLATED_PREFIX = "hariom_nverify_"
function isolationProblems(env = process.env, base = BASE) {
  const problems = []
  if (env.ERP_ISOLATED_VERIFY !== "1") problems.push("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
  let host = ""
  try { host = new URL(base).hostname } catch { host = "" }
  if (!["127.0.0.1", "localhost", "[::1]", "::1"].includes(host)) problems.push(`the web UI ${base} is not on loopback`)
  if (!String(env.ERP_DB_PREFIX || ISOLATED_PREFIX).startsWith(ISOLATED_PREFIX)) problems.push(`ERP_DB_PREFIX ${env.ERP_DB_PREFIX} is not the isolated ${ISOLATED_PREFIX}`)
  return problems
}
if (isolationProblems().length) throw new Error(`Refusing to run (never point this at live): ${isolationProblems().join("; ")}`)
const SHOTS = process.env.SHOTS || path.join(__dirname, "../../../orchestration/e2e-shots")
const STATE_DIR = process.env.UI_STATE_DIR || path.join(require("os").tmpdir(), "hariom-ui-e2e-state")
// Test credentials (local stack only): from the environment, else RUNBOOK.md's test values.
const PW = process.env.E2E_USER_PASSWORD || "Nverify_User1!"
const ADMIN = { email: process.env.E2E_ADMIN_EMAIL || "admin@hariom.com", password: process.env.E2E_ADMIN_PASSWORD || "admin123" }
const PA = "00000000-0000-0000-0000-0000000000a1"
fs.mkdirSync(SHOTS, { recursive: true })
fs.mkdirSync(STATE_DIR, { recursive: true })

const SIZES = { desktop: { width: 1366, height: 900 }, phone: { width: 375, height: 812 } }

async function newPage(browser, email, { size = "desktop", theme = "light", password = PW, plant = PA } = {}) {
  // A fresh sign-in per page: sessions end after 15 minutes idle, and a reused one races the login redirect.
  const context = await browser.newContext({
    viewport: SIZES[size], deviceScaleFactor: size === "phone" ? 2 : 1, isMobile: size === "phone", hasTouch: size === "phone",
    colorScheme: theme, timezoneId: "Asia/Kolkata",
  })
  await context.addInitScript(([t, p]) => { try { localStorage.setItem("hariom_theme_v1", t); if (p) localStorage.setItem("hariom_active_plant", p) } catch {} }, [theme, plant])
  const page = await context.newPage()
  page.setDefaultTimeout(45000)
  // Sessions end after 15 minutes idle: sign in again whenever the app sends us to /login.
  // The dev server recompiles after a code edit and can miss the first sign-in: try three times.
  for (let attempt = 1; ; attempt++) {
    try {
      await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" })
      await page.waitForTimeout(800)
      if (!page.url().includes("/login")) break
      const button = page.getByRole("button", { name: /Open ERP/ })
      await button.waitFor()
      await page.locator("form input:not([type=password])").first().fill(email)
      await page.locator("form input[type=password]").fill(password)
      await button.click()
      await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 60000 })
      break
    } catch (error) {
      if (attempt >= 3) throw error
    }
  }
  return page
}

async function go(page, url, settle = 2500) {
  await page.goto(`${BASE}${url}`, { waitUntil: "domcontentloaded" })
  await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {})
  await page.waitForTimeout(settle)
}

async function shot(page, name, { full = true } = {}) {
  const file = path.join(SHOTS, `${name}.jpg`)
  await page.screenshot({ path: file, fullPage: full, type: "jpeg", quality: 70 })
  console.log("shot", file)
  return file
}

/** Every theme and size for one screen. `prepare(page)` runs after the page loads. */
async function allViews(browser, email, url, base, prepare, views = [["desktop", "light"], ["desktop", "dark"], ["phone", "light"], ["phone", "dark"]]) {
  for (const [size, theme] of views) {
    const page = await newPage(browser, email, { size, theme })
    await go(page, url)
    if (prepare) await prepare(page, size, theme)
    await shot(page, `${base}-${size}-${theme}`)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    if (overflow > 2) console.log(`OVERFLOW ${base}-${size}-${theme}: ${overflow}px wider than the screen`)
    await page.context().close()
  }
}

module.exports = { BASE, SHOTS, ADMIN, isolationProblems, newPage, go, shot, allViews }

if (require.main === module) {
  const [scenario, ...args] = process.argv.slice(2)
  const scenarios = require(path.join(__dirname, "ui_scenarios_2026_11_29.cjs"))
  ;(async () => {
    const browser = await chromium.launch()
    try {
      if (!scenarios[scenario]) throw new Error(`scenario? ${Object.keys(scenarios).join(", ")}`)
      await scenarios[scenario](browser, ...args)
    } finally {
      await browser.close()
    }
  })().catch((error) => { console.error(error); process.exit(1) })
}
