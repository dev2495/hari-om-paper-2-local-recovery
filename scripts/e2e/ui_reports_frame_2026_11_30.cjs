#!/usr/bin/env node
/*
 * NEVER POINT THIS AT LIVE. Read-only: it signs in with a local test user and screenshots report pages.
 * It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the web UI is on loopback and ERP_DB_PREFIX is the
 * isolated hariom_nverify_.
 *
 * Screenshots of the report frame reference (/reports/_frame) and, with --pages, any report pages:
 * desktop light, desktop dark, phone 390 light (+ the drawer open), headless Chromium via Playwright.
 *
 *   . orchestration/local_env.sh && cd apps/web-ui && node ../../scripts/e2e/ui_reports_frame_2026_11_30.cjs [--pages /reports/sales,/reports/owner] [--out DIR]
 *
 * Shots go to OUT (default ../orchestration/e2e-shots/2026-11-30-reports-r0), named <slug>-<desktop|phone>-<light|dark>.jpg.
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

const args = process.argv.slice(2)
const arg = (name) => { const index = args.indexOf(name); return index >= 0 ? args[index + 1] : null }
const OUT = arg("--out") || path.join(__dirname, "../../../orchestration/e2e-shots/2026-11-30-reports-r0")
const PAGES = (arg("--pages") || "/reports/_frame").split(",").filter(Boolean)
// Test credentials (local stack only): from the environment, else RUNBOOK.md's test values.
const USER = { email: process.env.E2E_OWNER_EMAIL || "nverify.owner@example.com", password: process.env.E2E_USER_PASSWORD || "Nverify_User1!" }
const PA = "00000000-0000-0000-0000-0000000000a1"
fs.mkdirSync(OUT, { recursive: true })

const SIZES = { desktop: { width: 1366, height: 900 }, phone: { width: 390, height: 844 } }

async function newPage(browser, { size = "desktop", theme = "light" } = {}) {
  const context = await browser.newContext({
    viewport: SIZES[size], deviceScaleFactor: size === "phone" ? 2 : 1, isMobile: size === "phone", hasTouch: size === "phone",
    colorScheme: theme, timezoneId: "Asia/Kolkata", reducedMotion: "no-preference",
  })
  await context.addInitScript(([t, p]) => { try { localStorage.setItem("hariom_theme_v1", t); localStorage.setItem("hariom_active_plant", p) } catch {} }, [theme, PA])
  const page = await context.newPage()
  page.setDefaultTimeout(45000)
  const errors = []
  page.on("pageerror", (error) => errors.push(String(error)))
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()) })
  for (let attempt = 1; ; attempt++) {
    try {
      await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" })
      await page.waitForTimeout(800)
      if (!page.url().includes("/login")) break
      const button = page.getByRole("button", { name: /Open ERP/ })
      await button.waitFor()
      await page.locator("form input:not([type=password])").first().fill(USER.email)
      await page.locator("form input[type=password]").fill(USER.password)
      await button.click()
      await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 60000 })
      break
    } catch (error) {
      if (attempt >= 3) throw error
    }
  }
  return { page, context, errors }
}

async function go(page, url) {
  await page.goto(`${BASE}${url}`, { waitUntil: "domcontentloaded" })
  await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {})
  // Entrance motion finishes and the off-screen blocks show (the frame's fallback is 2.5 s).
  await page.waitForTimeout(3500)
}

async function shot(page, name, full = true) {
  const file = path.join(OUT, `${name}.jpg`)
  if (full) {
    // Grow the window to the page first and let the charts redraw (a full-page capture resizes the window,
    // and recharts draws its bars in again after a resize).
    const size = page.viewportSize()
    const height = await page.evaluate(() => document.documentElement.scrollHeight)
    await page.setViewportSize({ width: size.width, height: Math.min(height, 16000) })
    await page.waitForTimeout(1500)
    await page.screenshot({ path: file, fullPage: true, type: "jpeg", quality: 72 })
    await page.setViewportSize(size)
    await page.waitForTimeout(300)
  } else {
    await page.screenshot({ path: file, type: "jpeg", quality: 72 })
  }
  console.log("shot", file)
}

async function sidewaysScroll(page) {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
}

;(async () => {
  const browser = await chromium.launch()
  const problems = []
  try {
    for (const route of PAGES) {
      const slug = route.replace(/^\//, "").replace(/[^a-z0-9]+/gi, "-") || "home"
      for (const [size, theme] of [["desktop", "light"], ["desktop", "dark"], ["phone", "light"]]) {
        const { page, context, errors } = await newPage(browser, { size, theme })
        await go(page, route)
        await shot(page, `${slug}-${size}-${theme}`)
        const extra = await sidewaysScroll(page)
        if (extra > 2) problems.push(`${route} ${size} ${theme}: the page scrolls sideways by ${extra}px`)
        if (route === "/reports/_frame" && theme === "light") {
          // the drawer: open the first row of the late-orders table
          const row = size === "phone" ? page.locator(".rf-cards button").first() : page.locator(".rf-table tbody tr").first()
          await row.scrollIntoViewIfNeeded()
          await row.click()
          await page.waitForTimeout(700)
          await shot(page, `${slug}-${size}-${theme}-drawer`, false)
          await page.keyboard.press("Escape")
          await page.waitForTimeout(400)
          const open = await page.locator(".rf-drawer").count()
          if (open) problems.push(`${route} ${size}: Escape did not close the drawer`)
        }
        const real = errors.filter((text) => !/Download the React DevTools|favicon|ResizeObserver loop|status of 401/.test(text))
        if (real.length) problems.push(`${route} ${size} ${theme}: console errors: ${real.slice(0, 3).join(" | ")}`)
        await context.close()
      }
    }
  } finally {
    await browser.close()
  }
  if (problems.length) {
    console.log("PROBLEMS\n" + problems.join("\n"))
    process.exitCode = 1
  } else {
    console.log("OK: no sideways scroll, no console errors, drawer opens and closes")
  }
})()
