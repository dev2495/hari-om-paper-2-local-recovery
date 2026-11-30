#!/usr/bin/env node
/*
 * NEVER POINT THIS AT LIVE. It signs in with local test users (read only: it saves nothing).
 * It refuses to run unless ERP_ISOLATED_VERIFY=1 is set, the web UI is on loopback and ERP_DB_PREFIX is the
 * isolated hariom_nverify_.
 *
 * The 30 Nov 2026 sidebar (Stream D): signs in as Owner, Store and Operator, checks the workspaces shown
 * against apps/web-ui/lib/nav-model.json and saves screenshots of the sidebar per role (desktop rail, the rail
 * on a page with tabs, the phone drawer), plus the Owner's workspace home and All reports and the Store's
 * Ctrl K search for "AIT 00001".
 *
 *   . orchestration/local_env.sh && cd apps/web-ui && node ../../scripts/e2e/ui_sidebar_2026_11_30.cjs [outDir]
 *
 * Prints PASS / FAIL lines; exits 1 when a check failed.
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
const OUT = process.argv[2] || process.env.SHOTS || path.join(__dirname, "../../../orchestration/e2e-shots/sidebar-2026-11-30")
// Test credentials (local stack only): from the environment, else RUNBOOK.md's test values.
const PW = process.env.E2E_USER_PASSWORD || "Nverify_User1!"
const PA = "00000000-0000-0000-0000-0000000000a1"
fs.mkdirSync(OUT, { recursive: true })
const MODEL = JSON.parse(fs.readFileSync(path.join(__dirname, "../../apps/web-ui/lib/nav-model.json"), "utf8"))

// The same rule as lib/nav-model.ts: which workspaces a role set sees.
function canSee(item, roles) {
  if (roles.has("Watchman") && [...roles].every((role) => role === "Watchman")) return item.href === "/gate"
  if (item.ownerOnly) return roles.has("Owner")
  if (!item.roles || !item.roles.length || roles.has("Owner") || roles.has("Admin")) return true
  return item.roles.some((role) => roles.has(role))
}
function expectedWorkspaces(roleList) {
  const roles = new Set(roleList)
  const reports = MODEL.reports.some((report) => canSee(report, roles))
  return MODEL.workspaces.filter((ws) => ws.pages.some((page) => (page.reports ? reports : canSee(page, roles)))).map((ws) => ws.key)
}

const USERS = [
  { label: "owner", email: "nverify.owner@example.com", roles: ["Owner"], page: "/inventory/stock-alerts" },
  { label: "store", email: "nverify.store.a@example.com", roles: ["Store"], page: "/purchase/inward" },
  { label: "operator", email: "nverify.operator.a@example.com", roles: ["Operator"], page: "/production/entry" },
]
const SIZES = { desktop: { width: 1366, height: 900 }, phone: { width: 375, height: 812 } }
let failed = 0
const check = (name, ok, detail = "") => { if (!ok) failed++; console.log(`${ok ? "PASS" : "FAIL"}  ${name}${ok ? "" : `  ${detail}`}`) }

async function newPage(browser, email, size) {
  const context = await browser.newContext({
    viewport: SIZES[size], deviceScaleFactor: size === "phone" ? 2 : 1, isMobile: size === "phone", hasTouch: size === "phone", timezoneId: "Asia/Kolkata",
  })
  await context.addInitScript((p) => { try { localStorage.setItem("hariom_theme_v1", "light"); localStorage.setItem("hariom_active_plant", p) } catch {} }, PA)
  const page = await context.newPage()
  page.setDefaultTimeout(45000)
  for (let attempt = 1; ; attempt++) {
    try {
      await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" })
      await page.waitForTimeout(800)
      if (!page.url().includes("/login")) break
      const button = page.getByRole("button", { name: /Open ERP/ })
      await button.waitFor()
      await page.locator("form input:not([type=password])").first().fill(email)
      await page.locator("form input[type=password]").fill(PW)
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

async function shot(target, name) {
  const file = path.join(OUT, `${name}.jpg`)
  await target.screenshot({ path: file, type: "jpeg", quality: 75 })
  console.log("shot", file)
}

;(async () => {
  const browser = await chromium.launch()
  try {
    for (const user of USERS) {
      const page = await newPage(browser, user.email, "desktop")
      await go(page, "/dashboard")
      const rail = page.locator("aside.tube-rail")
      await rail.locator('[data-testid^="nav-ws:"]').first().waitFor()
      const shown = await rail.locator('[data-testid^="nav-ws:"]').evaluateAll((nodes) => nodes.map((node) => node.dataset.testid.slice("nav-ws:".length)))
      const want = expectedWorkspaces(user.roles)
      check(`${user.label}: sidebar shows workspaces ${want.join(", ")}`, JSON.stringify(shown) === JSON.stringify(want), `shown ${shown.join(", ")}`)
      check(`${user.label}: My shortcuts are listed`, (await rail.locator('[data-testid="nav-shortcuts"] a').count()) > 0)
      check(`${user.label}: Guide sits at the bottom`, (await rail.locator('[data-testid="nav-bottom"] [data-testid="nav-guide"]').count()) === 1)
      await shot(rail, `sidebar-${user.label}-desktop`)
      await go(page, user.page)
      const open = await rail.locator('.tube-nav-group[data-open="true"] [data-testid^="nav-ws:"]').evaluateAll((nodes) => nodes.map((node) => node.dataset.testid))
      check(`${user.label}: only the current workspace is open on ${user.page}`, open.length === 1, `open: ${open.join(", ")}`)
      check(`${user.label}: the "?" opens this page's guide`, /\/help\?/.test((await page.locator('[data-testid="page-guide"]').getAttribute("href")) || ""))
      await shot(rail, `sidebar-${user.label}-on-page`)
      if (user.label === "owner") {
        await go(page, "/workspace/production")
        check("owner: Production home has a card per page", (await page.locator('[data-testid^="workspace-card:"]').count()) === 7)
        await page.screenshot({ path: path.join(OUT, "workspace-home-production-owner.jpg"), type: "jpeg", quality: 70, fullPage: true })
        await go(page, "/workspace/reports")
        check("owner: All reports lists 15 reports (30 Nov reports redo: 23 pages became 15)", (await page.locator('[data-testid^="report-card:"]').count()) === 15)
        await page.screenshot({ path: path.join(OUT, "all-reports-owner.jpg"), type: "jpeg", quality: 70, fullPage: true })
      }
      if (user.label === "store") {
        await page.keyboard.press("Control+k")
        await page.locator('[data-testid="global-search-input"]').fill("AIT 00001")
        await page.locator('[data-testid="global-search-record"]').first().waitFor({ timeout: 15000 }).catch(() => {})
        check("store: Ctrl K finds the reel AIT 00001", (await page.locator('[data-testid="global-search-record"]', { hasText: "AIT 00001" }).count()) > 0)
        await shot(page, "search-store-ait")
        await page.keyboard.press("Escape")
      }
      await page.context().close()

      const phone = await newPage(browser, user.email, "phone")
      await go(phone, user.page)
      await phone.getByRole("button", { name: "Open workspace navigation" }).click()
      await phone.waitForTimeout(700)
      const drawerWs = await phone.locator('[role="dialog"] [data-testid^="nav-ws:"]').count()
      check(`${user.label}: the phone drawer has the same workspaces`, drawerWs === want.length, `${drawerWs} vs ${want.length}`)
      await shot(phone, `sidebar-${user.label}-phone`)
      await phone.context().close()
    }
  } finally {
    await browser.close()
  }
  console.log(`\nScreenshots in ${OUT}`)
  process.exit(failed ? 1 : 0)
})().catch((error) => { console.error(error); process.exit(1) })
