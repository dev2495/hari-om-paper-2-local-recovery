#!/usr/bin/env node
/*
 * NEVER POINT THIS AT LIVE. Read-only: signs in with local test users and screenshots the redone report pages
 * (30 Nov 2026 reports redo, integration check). Refuses to run unless ERP_ISOLATED_VERIFY=1, the web UI is on
 * loopback and ERP_DB_PREFIX is the isolated hariom_nverify_.
 *
 *   . orchestration/local_env.sh && cd apps/web-ui && node ../../scripts/e2e/ui_reports_after_2026_11_30.cjs [--only pages,phone,extra,redirects,roles,motion] [--pages /reports/sales,...] [--out DIR]
 *
 * Writes <OUT>/*.jpg and <OUT>/checks.json (per shot: sideways scroll, console errors, suspicious text such as
 * NaN / undefined / UUIDs / raw codes, drawer opened) and prints one line per problem.
 */
const path = require("path")
const fs = require("fs")
const { chromium } = require(require.resolve("playwright", { paths: [path.join(__dirname, "../../apps/web-ui")] }))

const BASE = process.env.UI_BASE || "http://127.0.0.1:23000"
const ISOLATED_PREFIX = "hariom_nverify_"
{
  const problems = []
  if (process.env.ERP_ISOLATED_VERIFY !== "1") problems.push("ERP_ISOLATED_VERIFY=1 is not set (source orchestration/local_env.sh)")
  let host = ""
  try { host = new URL(BASE).hostname } catch { host = "" }
  if (!["127.0.0.1", "localhost", "[::1]", "::1"].includes(host)) problems.push(`the web UI ${BASE} is not on loopback`)
  if (!String(process.env.ERP_DB_PREFIX || ISOLATED_PREFIX).startsWith(ISOLATED_PREFIX)) problems.push(`ERP_DB_PREFIX is not ${ISOLATED_PREFIX}`)
  if (problems.length) throw new Error(`Refusing to run (never point this at live): ${problems.join("; ")}`)
}

const args = process.argv.slice(2)
const arg = (name) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null }
const OUT = arg("--out") || path.join(__dirname, "../../../orchestration/e2e-shots/2026-11-30-reports-after")
const ONLY = new Set((arg("--only") || "pages,phone,extra,redirects,roles,motion").split(","))
const PW = process.env.E2E_USER_PASSWORD || "Nverify_User1!" // local test value (RUNBOOK.md)
const USERS = { owner: "nverify.owner@example.com", pm: "nverify.pm.a@example.com", sales: "nverify.sales.a@example.com", planner: "nverify.planner.a@example.com" }
const PA = "00000000-0000-0000-0000-0000000000a1"
fs.mkdirSync(OUT, { recursive: true })

const ALL_PAGES = [
  "/reports/owner", "/reports/sales", "/reports/customer-360", "/reports/dispatch", "/transport/reports", "/reports/production",
  "/reports/plan-vs-actual", "/reports/employees", "/reports/tooling", "/reports/quality", "/reports/variance", "/reports/loss",
  "/reports/slitting", "/purchase/registers", "/inventory", "/reports/exceptions",
]
const PAGES = (arg("--pages") || [
  "/reports/owner", "/reports/sales", "/reports/customer-360", "/reports/dispatch", "/transport/reports", "/reports/production",
  "/reports/plan-vs-actual", "/reports/employees", "/reports/tooling", "/reports/quality", "/reports/variance", "/reports/loss",
  "/reports/slitting", "/purchase/registers", "/inventory", "/reports/exceptions",
].join(",")).split(",").filter(Boolean)

const checks = []
const problems = []
const slugOf = (route) => route.replace(/^\//, "").replace(/[^a-z0-9]+/gi, "-").replace(/-+$/, "") || "home"

async function open(browser, { who = "owner", width = 1440, theme = "light", plant = PA, reduced = false } = {}) {
  const phone = width < 640
  const context = await browser.newContext({
    viewport: { width, height: phone ? 844 : 900 }, deviceScaleFactor: phone ? 2 : 1, isMobile: phone, hasTouch: phone,
    colorScheme: theme, timezoneId: "Asia/Kolkata", reducedMotion: reduced ? "reduce" : "no-preference",
  })
  await context.addInitScript(([t, p]) => { try { localStorage.setItem("hariom_theme_v1", t); if (p) localStorage.setItem("hariom_active_plant", p) } catch {} }, [theme, plant])
  const page = await context.newPage()
  page.setDefaultTimeout(60000)
  const errors = []
  page.on("pageerror", (e) => errors.push(String(e)))
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()) })
  let landing = null
  for (let attempt = 1; ; attempt++) {
    try {
      await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" })
      await page.waitForTimeout(800)
      if (!page.url().includes("/login")) break
      const button = page.getByRole("button", { name: /Open ERP/ })
      await button.waitFor()
      await page.locator("form input:not([type=password])").first().fill(USERS[who])
      await page.locator("form input[type=password]").fill(PW)
      await button.click()
      await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 90000 })
      await page.waitForLoadState("networkidle", { timeout: 30000 }).catch(() => {})
      await page.waitForTimeout(1500)
      landing = new URL(page.url()).pathname + new URL(page.url()).hash
      break
    } catch (e) {
      if (attempt >= 3) throw e
    }
  }
  errors.length = 0
  return { page, context, errors, landing }
}

async function settle(page, ms = 3500) {
  await page.waitForLoadState("networkidle", { timeout: 45000 }).catch(() => {})
  // skeletons gone (or 20 s)
  await page.waitForFunction(() => !document.querySelector(".rf-page .skeleton, .rf-page [data-skeleton]"), null, { timeout: 20000 }).catch(() => {})
  await page.waitForTimeout(ms)
}

async function go(page, url) {
  // next dev recompiles after an edit and can take minutes on this machine: one retry
  for (let attempt = 1; ; attempt++) {
    try {
      await page.goto(`${BASE}${url}`, { waitUntil: "domcontentloaded", timeout: 240000 })
      break
    } catch (e) {
      if (attempt >= 2) throw e
    }
  }
  await settle(page)
}

const SUSPICIOUS = [
  [/\bNaN\b/, "NaN"], [/\bundefined\b/, "undefined"], [/\bnull\b/, "null"], [/\bInfinity\b/, "Infinity"],
  [/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i, "UUID"],
  [/\b(UNRESTRICTED|RAW_PAPER|FINISHED_GOOD|QC_HOLD|PLANT_A|PLANT_B|IN_PROGRESS|NOT_STARTED|COUNT_NEEDED|MANUAL_REVIEW|WINDER|OVEN|PROCESS|PACKING|DISPATCH|NORMAL|URGENT)\b/, "code"],
  [/\b\d{4}-\d{2}-\d{2}\b/, "ISO date"], [/₹\s?[\d.]+K\b/, "₹ in K"],
]

async function inspect(page, name) {
  const text = await page.evaluate(() => {
    const root = document.querySelector("main") || document.body
    return root.innerText
  })
  const found = []
  for (const [re, label] of SUSPICIOUS) {
    const m = text.match(re)
    if (m) {
      const at = text.indexOf(m[0])
      found.push(`${label}: “…${text.slice(Math.max(0, at - 40), at + m[0].length + 30).replace(/\s+/g, " ")}…”`)
    }
  }
  const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  return { found, sideways }
}

async function shot(page, name, { full = true, errors = [], note = "" } = {}) {
  const file = path.join(OUT, `${name}.jpg`)
  if (!name.endsWith("-drawer") && !name.includes("-mid")) await page.mouse.move(2, 2).catch(() => {}) // no hover left from the sign-in click
  if (full) {
    const size = page.viewportSize()
    const height = await page.evaluate(() => document.documentElement.scrollHeight)
    await page.setViewportSize({ width: size.width, height: Math.min(height, 14000) })
    await page.waitForTimeout(1500)
    await page.screenshot({ path: file, fullPage: true, type: "jpeg", quality: 70 })
    await page.setViewportSize(size)
    await page.waitForTimeout(300)
  } else {
    await page.screenshot({ path: file, type: "jpeg", quality: 75 })
  }
  const { found, sideways } = await inspect(page, name)
  const real = errors.filter((t) => !/Download the React DevTools|favicon|ResizeObserver loop|status of 401|Fast Refresh|\[HMR\]/.test(t))
  const row = { name, url: page.url().replace(BASE, ""), sideways, text: found, console: real.slice(0, 4), note }
  checks.push(row)
  if (sideways > 2) problems.push(`${name}: scrolls sideways by ${sideways}px`)
  if (real.length) problems.push(`${name}: console: ${real.slice(0, 2).join(" | ").slice(0, 300)}`)
  console.log(`shot ${name}${found.length ? "  TEXT? " + found.join(" ; ") : ""}${sideways > 2 ? "  SIDEWAYS " + sideways : ""}`)
  errors.length = 0
}

/** Opens the first row's drawer if the page has a table with one; closes it with Escape. */
async function drawer(page, name, errors, phone = false) {
  const rows = phone ? page.locator(".rf-cards button") : page.locator(".rf-table tbody tr")
  const n = await rows.count()
  for (let i = 0; i < Math.min(n, 1); i++) {
    const before = page.url()
    const row = rows.nth(i)
    await row.scrollIntoViewIfNeeded().catch(() => {})
    await row.click({ timeout: 5000 }).catch(() => {})
    await page.waitForTimeout(900)
    if (await page.locator(".rf-drawer").count()) {
      // the drawer's own rows load after it opens (Customer 360 asks for one customer)
      await page.waitForFunction(() => !document.querySelector(".rf-drawer .skeleton"), null, { timeout: 30000 }).catch(() => {})
      await page.waitForTimeout(800)
      await shot(page, `${name}-drawer`, { full: false, errors })
      await page.keyboard.press("Escape")
      await page.waitForTimeout(500)
      if (await page.locator(".rf-drawer").count()) problems.push(`${name}: Escape did not close the drawer`)
      return true
    }
    if (page.url() !== before) {
      await page.goBack({ waitUntil: "domcontentloaded" }).catch(() => {})
      await settle(page, 1500)
      return false
    }
  }
  return false
}

async function pages(browser) {
  // the Owner landing after sign-in (decision 1)
  {
    const { page, context, errors, landing } = await open(browser)
    await settle(page)
    checks.push({ name: "owner-landing", landing })
    console.log("owner landing:", landing)
    await shot(page, "00-owner-landing", { errors, full: false, note: `landed on ${landing}` })
    await context.close()
  }
  for (const route of PAGES) {
    const { page, context, errors } = await open(browser)
    await go(page, route)
    const index = ALL_PAGES.indexOf(route) + 1
    const name = `${String(index || 99).padStart(2, "0")}-${slugOf(route)}`
    await shot(page, name, { errors })
    await drawer(page, name, errors)
    await context.close()
  }
}

async function phone(browser) {
  for (const route of ["/reports/owner", "/reports/customer-360", "/reports/production", "/reports/variance"]) {
    const { page, context, errors } = await open(browser, { width: 390 })
    await go(page, route)
    await shot(page, `p-${slugOf(route)}-phone`, { errors })
    if (route === "/reports/customer-360") await drawer(page, `p-${slugOf(route)}-phone`, errors, true)
    await context.close()
  }
}

async function extra(browser) {
  // Owner pack on All plants; dark mode; Stock overview at the movers panel
  {
    const { page, context, errors } = await open(browser, { plant: "ALL" })
    await go(page, "/reports/owner")
    await shot(page, "x-owner-all-plants", { errors })
    await context.close()
  }
  {
    const { page, context, errors } = await open(browser, { theme: "dark" })
    await go(page, "/reports/owner")
    await shot(page, "x-owner-dark", { errors })
    await context.close()
  }
  {
    const { page, context, errors } = await open(browser)
    await go(page, "/inventory#movers")
    await page.waitForTimeout(1500)
    await shot(page, "x-stock-overview-movers", { errors, full: false })
    await context.close()
  }
  // one transport report on the frame (the period line must not promise a compare)
  {
    const { page, context, errors } = await open(browser)
    await go(page, "/transport/reports?report=customer-cost")
    await shot(page, "x-transport-customer-cost", { errors })
    await context.close()
  }
  // Customer 360 opened with ?customer=<id> (the Owner pack's link) opens that customer's drawer
  {
    const { page, context, errors } = await open(browser)
    await go(page, `/reports/customer-360?customer=${process.env.E2E_C360_CUSTOMER || "428f0273-3dcb-4aaa-aa48-c280c206a7d5"}`)
    await page.waitForFunction(() => !document.querySelector(".rf-drawer .skeleton"), null, { timeout: 30000 }).catch(() => {})
    const opened = await page.locator(".rf-drawer").count()
    checks.push({ name: "c360-customer-param-opens-drawer", opened: !!opened })
    if (!opened) problems.push("Customer 360 ?customer= did not open the drawer")
    await shot(page, "x-c360-customer-param-drawer", { errors, full: false })
    await context.close()
  }
  // a period switch mid-capture: the old figures stay (dimmed) and cross-fade, no flash of zeros
  {
    const { page, context, errors } = await open(browser)
    await go(page, "/reports/owner")
    const tiles = async () => page.evaluate(() => [...document.querySelectorAll(".rf-kpi")].slice(0, 6).map((el) => (el.innerText || "").split("\n").slice(0, 3).join(" | ")))
    const before = await tiles()
    const target = page.getByRole("button", { name: /^Last month$/ }).first()
    const has = await target.count()
    let mid = [], midBusy = null
    if (has) {
      await target.click()
      await page.waitForTimeout(120)
      mid = await tiles()
      midBusy = await page.evaluate(() => !!document.querySelector(".rf-refresh[aria-busy='true']"))
      await shot(page, "x-owner-period-switch-mid", { errors, full: false })
      await settle(page, 1500)
      await shot(page, "x-owner-period-switch-after", { errors, full: false })
    }
    const after = await tiles()
    const zeros = mid.filter((t) => /(^|\|)\s*(₹?0|0%|0 pcs)\s*(\||$)/.test(t))
    checks.push({ name: "period-switch", found: !!has, before, mid, midBusy, after, zeros })
    if (!has) problems.push("period switch: no 'Last month' button found on the Owner pack")
    if (zeros.length) problems.push(`period switch: zeros mid-switch: ${zeros.join(" ; ")}`)
    await context.close()
  }
}

async function redirects(browser) {
  const table = JSON.parse(fs.readFileSync(path.join(__dirname, "../../apps/web-ui/lib/nav-model.json"), "utf8")).reportRedirects || []
  for (const who of ["owner", "planner"]) {
    const { page, context } = await open(browser, { who })
    for (const row of table) {
      const url = `${row.from}?period=last-month`
      await page.goto(`${BASE}${url}`, { waitUntil: "domcontentloaded", timeout: 180000 }).catch(() => {})
      await page.waitForURL((u) => u.pathname !== row.from, { timeout: 60000 }).catch(() => {})
      // /analytics/plants goes through next.config (→ /reports/plants) and then the role-aware page
      await page.waitForURL((u) => !table.some((r) => r.from === u.pathname), { timeout: 60000 }).catch(() => {})
      await page.waitForTimeout(600)
      const u = new URL(page.url())
      const got = u.pathname + u.search + u.hash
      const roles = row.roles || null
      const may = !roles || who === "owner"
      const want = (may ? row.to : row.else || row.to).split(/[?#]/)[0]
      const ok = u.pathname === want && u.searchParams.get("period") === "last-month"
      checks.push({ name: `redirect ${who} ${row.from}`, got, want, ok })
      if (!ok) problems.push(`redirect as ${who}: ${row.from} → ${got} (want ${want} with period kept)`)
      console.log(`redirect ${who} ${row.from} → ${got} ${ok ? "OK" : "WRONG"}`)
    }
    await context.close()
  }
}

async function roles(browser) {
  for (const [who, route] of [["pm", "/reports/owner"], ["sales", "/reports/owner"], ["sales", "/reports/sales"], ["sales", "/reports/customer-360"], ["pm", "/reports/sales"]]) {
    const { page, context, errors, landing } = await open(browser, { who })
    await go(page, route)
    await shot(page, `r-${who}-${slugOf(route)}`, { errors, full: false, note: `landing ${landing}` })
    await context.close()
  }
}

async function motion(browser) {
  const out = {}
  // 1) normal motion: entrance animations exist on load; a refetch does not replay them
  {
    const { page, context } = await open(browser)
    await page.goto(`${BASE}/reports/owner`, { waitUntil: "domcontentloaded" })
    await page.waitForSelector(".rf-kpi", { timeout: 120000 }).catch(() => {})
    const samples = []
    for (let t = 0; t < 8; t++) {
      samples.push(await page.evaluate(() => ({
        anims: document.getAnimations().map((a) => a.animationName || a.transitionProperty || "x").filter(Boolean).length,
        names: [...new Set(document.getAnimations().map((a) => a.animationName).filter(Boolean))],
        kpi: (document.querySelector(".rf-kpi [data-kpi-value], .rf-kpi .tabular-nums") || {}).textContent || null,
      })))
      await page.waitForTimeout(150)
    }
    out.load = samples
    await settle(page, 1500)
    const idle = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running").map((a) => a.animationName || a.transitionProperty))
    out.idle = idle
    // refetch: the Refresh button (if any) must not replay entrance animations
    const refresh = page.getByRole("button", { name: /refresh|update now|↻/i }).first()
    if (await refresh.count()) {
      await refresh.click().catch(() => {})
      const after = []
      for (let t = 0; t < 6; t++) {
        after.push(await page.evaluate(() => [...new Set(document.getAnimations().filter((a) => a.playState === "running").map((a) => a.animationName || a.transitionProperty))]))
        await page.waitForTimeout(120)
      }
      out.refetch = after
    }
    // layout shift during load
    out.cls = await page.evaluate(() => new Promise((resolve) => {
      let cls = 0
      try {
        new PerformanceObserver((list) => { for (const e of list.getEntries()) if (!e.hadRecentInput) cls += e.value }).observe({ type: "layout-shift", buffered: true })
      } catch {}
      setTimeout(() => resolve(cls), 300)
    }))
    // tabs: the sliding indicator has a transition
    out.indicator = await page.evaluate(() => {
      const el = document.querySelector(".rf-seg-indicator, .rf-tab-indicator")
      return el ? getComputedStyle(el).transitionDuration : null
    })
    // print: no animation
    await page.emulateMedia({ media: "print" })
    out.print = await page.evaluate(() => {
      const els = [...document.querySelectorAll(".rf-reveal, .rf-stagger > *, .rf-bar-x, .rf-bar-y, .rf-spark-line")]
      return { checked: els.length, animated: els.filter((el) => getComputedStyle(el).animationName !== "none").length }
    })
    await page.emulateMedia({ media: "screen" })
    await context.close()
  }
  // 2) reduced motion
  {
    const { page, context } = await open(browser, { reduced: true })
    await page.goto(`${BASE}/reports/owner`, { waitUntil: "domcontentloaded" })
    await page.waitForSelector(".rf-kpi", { timeout: 120000 }).catch(() => {})
    const samples = []
    for (let t = 0; t < 6; t++) {
      samples.push(await page.evaluate(() => [...new Set(document.getAnimations().filter((a) => a.playState === "running").map((a) => a.animationName || a.transitionProperty))]))
      await page.waitForTimeout(200)
    }
    out.reduced = samples
    out.reducedStyles = await page.evaluate(() => {
      const pick = (sel) => { const el = document.querySelector(sel); return el ? { anim: getComputedStyle(el).animationName, trans: getComputedStyle(el).transitionDuration } : null }
      return { reveal: pick(".rf-reveal"), stagger: pick(".rf-stagger > *"), lift: pick(".rf-lift"), seg: pick(".rf-seg-indicator"), bar: pick(".rf-bar-x, .rf-bar-y") }
    })
    // drawer under reduced motion
    const row = page.locator(".rf-table tbody tr").first()
    if (await row.count()) {
      await row.click().catch(() => {})
      await page.waitForTimeout(200)
      out.reducedDrawer = await page.evaluate(() => { const d = document.querySelector(".rf-drawer"); return d ? getComputedStyle(d).animationName : "no drawer" })
    }
    await context.close()
  }
  // 3) drawer slide (normal motion) on Customer 360
  {
    const { page, context } = await open(browser)
    await go(page, "/reports/customer-360")
    const row = page.locator(".rf-table tbody tr").first()
    if (await row.count()) {
      await row.click().catch(() => {})
      await page.waitForTimeout(60)
      out.drawer = await page.evaluate(() => { const d = document.querySelector(".rf-drawer"); return d ? { anim: getComputedStyle(d).animationName, dur: getComputedStyle(d).animationDuration } : "no drawer" })
    }
    await context.close()
  }
  checks.push({ name: "motion", ...out })
  console.log("motion", JSON.stringify(out, null, 1).slice(0, 4000))
}

// Period switch and drawer timing, sampled every 40 ms (motion review).
async function probe(browser) {
  const out = {}
  for (const reduced of [false, true]) {
    const tag = reduced ? "reduced" : "normal"
    const { page, context } = await open(browser, { reduced })
    await go(page, "/reports/owner")
    const read = () => page.evaluate(() => {
      const tile = document.querySelector("[data-testid='kpi-dispatched-value']")
      const busy = !!document.querySelector(".rf-refresh[aria-busy='true']")
      const op = document.querySelector(".rf-refresh") ? getComputedStyle(document.querySelector(".rf-refresh")).opacity : null
      const value = tile ? (tile.querySelector(".tabular-nums") || {}).textContent : null
      const skeleton = tile ? !!tile.querySelector(".skeleton") : null
      return { t: Math.round(performance.now()), url: location.search, busy, op, value, skeleton }
    })
    const button = page.getByRole("button", { name: /^7 days$/ }).first()
    const samples = []
    if (await button.count()) {
      await button.click()
      for (let i = 0; i < 60; i++) { samples.push(await read()); await page.waitForTimeout(40) }
    }
    out[`period_${tag}`] = samples.filter((row, i, all) => i === 0 || JSON.stringify({ ...row, t: 0 }) !== JSON.stringify({ ...all[i - 1], t: 0 }))
    await go(page, `/reports/customer-360?customer=${process.env.E2E_C360_CUSTOMER || "428f0273-3dcb-4aaa-aa48-c280c206a7d5"}`)
    await page.keyboard.press("Escape")
    await page.waitForTimeout(800)
    const row = page.locator(".rf-table tbody tr").first()
    if (await row.count()) {
      await row.click()
      const seen = []
      for (let i = 0; i < 12; i++) {
        seen.push(await page.evaluate(() => {
          const d = document.querySelector(".rf-drawer")
          const b = document.querySelector(".rf-backdrop")
          return d ? { drawer: getComputedStyle(d).animationName, state: d.getAttribute("data-state"), backdrop: b ? getComputedStyle(b).animationName : null, transform: getComputedStyle(d).transform } : null
        }))
        await page.waitForTimeout(30)
      }
      out[`drawer_${tag}`] = seen.filter(Boolean).slice(0, 4)
      await page.keyboard.press("Escape")
      await page.waitForTimeout(60)
      out[`drawer_close_${tag}`] = await page.evaluate(() => { const d = document.querySelector(".rf-drawer"); return d ? { state: d.getAttribute("data-state"), anim: getComputedStyle(d).animationName } : "closed" })
    }
    await context.close()
  }
  checks.push({ name: "probe", ...out })
  console.log("probe", JSON.stringify(out, null, 1).slice(0, 6000))
}

;(async () => {
  const browser = await chromium.launch()
  try {
    if (ONLY.has("pages")) await pages(browser)
    if (ONLY.has("phone")) await phone(browser)
    if (ONLY.has("extra")) await extra(browser)
    if (ONLY.has("redirects")) await redirects(browser)
    if (ONLY.has("roles")) await roles(browser)
    if (ONLY.has("motion")) await motion(browser)
    if (ONLY.has("probe")) await probe(browser)
  } finally {
    await browser.close()
    const file = path.join(OUT, `checks-${[...ONLY].join("-")}.json`)
    fs.writeFileSync(file, JSON.stringify({ checks, problems }, null, 1))
    console.log(problems.length ? "PROBLEMS\n" + problems.join("\n") : "OK: no problems found by the script")
  }
})()
