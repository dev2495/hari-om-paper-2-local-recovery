/**
 * The sidebar's workspaces (30 Nov 2026, plan section 11 and decision 11). The data lives in nav-model.json
 * (scripts/e2e reads it too); this file says who sees what and where an address belongs.
 *
 * Same addresses, same access as the old 64-link sidebar: Owner and Admin pass every page and tab except an
 * ownerOnly one, a page with no roles is open to every signed-in role, and a Watchman-only login sees the
 * gate desk only. A tab follows its page unless it names its own roles.
 */
import raw from "./nav-model.json"
import { activeModuleLink, canSeeModuleLink, moduleLinkBase, type ModuleLink } from "./module-navigation"

export type NavTab = ModuleLink
export type NavPage = {
  key: string
  name: string
  href: string
  desc: string
  roles?: string[] | null
  ownerOnly?: boolean
  isNew?: boolean
  /** The All reports page: shown when the person may open at least one report. */
  reports?: boolean
  legacy?: string[]
  keywords?: string[]
  tabs?: NavTab[]
}
export type NavWorkspace = { key: string; name: string; desc: string; bottom?: boolean; reportsLabel?: string; pages: NavPage[] }
export type NavReport = {
  key: string
  name: string
  href: string
  area: string
  desc: string
  roles?: string[] | null
  legacy?: string
  tabs?: NavTab[]
  /** Listed in All reports, but the address belongs to a workspace page (Stock overview → Stores › Stock). */
  link?: boolean
}
/** An old report address and the page that now answers it (30 Nov 2026 reports redo, plan section 11). */
export type ReportRedirect = { from: string; name: string; to: string; roles?: string[]; else?: string }

type NavModel = {
  version: string
  workspaces: NavWorkspace[]
  guide: { key: string; name: string; href: string; roles?: string[] | null }
  reports: NavReport[]
  reportRedirects: ReportRedirect[]
  defaultShortcuts: Record<string, string[]>
}

export const NAV_MODEL = raw as unknown as NavModel
export const WORKSPACES = NAV_MODEL.workspaces
export const REPORTS = NAV_MODEL.reports
export const REPORT_REDIRECTS: ReportRedirect[] = NAV_MODEL.reportRedirects || []
export const GUIDE_LINK = NAV_MODEL.guide

const pathOf = (href: string) => href.split("?")[0]
const covers = (base: string, path: string) => path === base || path.startsWith(base + "/")

/** A watchman-only login (gate, 2026-11-06) sees the gate desk and nothing else. */
export function isGateOnly(roles: Set<string>) {
  return roles.has("Watchman") && Array.from(roles).every((role) => role === "Watchman")
}

/** The old sidebar's canSeeLink, unchanged. */
export function canSeeLink(item: { href: string; roles?: string[] | null; ownerOnly?: boolean }, roles: Set<string>) {
  if (isGateOnly(roles)) return item.href === "/gate"
  if (item.ownerOnly) return roles.has("Owner")
  if (!item.roles?.length || roles.has("Owner") || roles.has("Admin")) return true
  return item.roles.some((role) => roles.has(role))
}

export type VisiblePage = NavPage & { tabs: NavTab[]; entryHref: string; workspace: string }
export type VisibleWorkspace = Omit<NavWorkspace, "pages"> & { pages: VisiblePage[]; homeHref: string; single: boolean }
export type VisibleReport = NavReport & { tabs: NavTab[] }

export function visibleReports(roles: Set<string>): VisibleReport[] {
  if (isGateOnly(roles)) return []
  return REPORTS.filter((report) => canSeeLink(report, roles)).map((report) => ({ ...report, tabs: (report.tabs || []).filter((tab) => canSeeModuleLink(tab, roles)) }))
}

export const workspaceHomeHref = (key: string) => `/workspace/${key}`

/** Workspaces with the pages and tabs these roles may open (empty workspaces drop out). */
export function visibleWorkspaces(roles: Set<string>): VisibleWorkspace[] {
  const hasReports = visibleReports(roles).length > 0
  return WORKSPACES.map((workspace) => {
    const pages = workspace.pages
      .filter((page) => (page.reports ? hasReports : canSeeLink(page, roles)))
      .map((page) => {
        const tabs = (page.tabs || []).filter((tab) => canSeeModuleLink(tab, roles))
        // A page opens on its first tab this person may see when its own address is not one of them.
        const ownPage = tabs.some((tab) => pathOf(tab.href) === page.href)
        return { ...page, tabs, workspace: workspace.key, entryHref: tabs.length && !ownPage ? tabs[0].href : page.href }
      })
    return { ...workspace, pages, homeHref: workspaceHomeHref(workspace.key), single: pages.length === 1 }
  }).filter((workspace) => workspace.pages.length)
}

export type NavLocation = {
  workspace?: VisibleWorkspace
  page?: VisiblePage
  tab?: NavTab
  report?: VisibleReport
  /** The address the deeper crumbs hang from. */
  base: string
  /** On a workspace home (/workspace/<key>). */
  home?: boolean
  guide?: boolean
}

/** Where an address sits: its workspace, page, tab (or report). The longest page or tab address that holds it wins. */
export function locate(workspaces: VisibleWorkspace[], reports: VisibleReport[], pathname: string, search = ""): NavLocation {
  const path = pathname.startsWith("/landing/") ? "/dashboard" : pathname
  const home = /^\/workspace\/([^/]+)/.exec(path)
  if (home) {
    const workspace = workspaces.find((entry) => entry.key === home[1])
    const page = workspace?.pages.find((entry) => entry.href === path)
    return { workspace, page, base: path, home: !page }
  }
  if (covers(GUIDE_LINK.href, path)) return { base: path, guide: true }
  const pages = workspaces.flatMap((workspace) => workspace.pages)
  // Log output and Log QC share /production/entry; the ?mode= query says which one is open.
  if (covers("/production/entry", path)) {
    const qc = new URLSearchParams(search.replace(/^\?/, "")).get("mode") === "qc"
    const page = pages.find((entry) => entry.href === (qc ? "/production/entry?mode=qc" : "/production/entry")) || pages.find((entry) => pathOf(entry.href) === "/production/entry")
    if (page) return { workspace: workspaces.find((entry) => entry.key === page.workspace), page, base: "/production/entry" }
  }
  let best: { page: VisiblePage; score: number; report?: VisibleReport } | null = null
  const consider = (page: VisiblePage, base: string, report?: VisibleReport) => {
    if (!base || !covers(base, path)) return
    const score = base.length
    if (!best || score > best.score || (score === best.score && page.href.length > best.page.href.length)) best = { page, score, report }
  }
  for (const page of pages) {
    if (page.reports) {
      consider(page, page.href)
      for (const report of reports) {
        if (report.link) continue // its address belongs to a workspace page
        for (const base of [pathOf(report.href), ...report.tabs.map((tab) => pathOf(tab.href))]) consider(page, base, report)
      }
      continue
    }
    consider(page, pathOf(page.href))
    for (const tab of page.tabs) for (const base of [pathOf(tab.href), ...(tab.also || [])]) consider(page, base)
  }
  const found = best as { page: VisiblePage; score: number; report?: VisibleReport } | null
  if (!found) return { base: path }
  const tab = found.report ? undefined : activeModuleLink(found.page.tabs, path, search)
  const base = found.report ? pathOf(found.report.href) : (tab && moduleLinkBase(tab, path)) || pathOf(found.page.href)
  return { workspace: workspaces.find((entry) => entry.key === found.page.workspace), page: found.page, tab, report: found.report, base }
}

export type NavTarget = { key: string; label: string; href: string; detail: string; kind: "page" | "tab" | "report" }

/** A saved shortcut (a page, tab or report address) as this person may open it, else null. */
export function resolveTarget(href: string, workspaces: VisibleWorkspace[], reports: VisibleReport[]): NavTarget | null {
  // A shortcut saved on an old report address (30 Nov 2026 merges) opens the report that absorbed it.
  const moved = REPORT_REDIRECTS.find((row) => row.from === href)
  if (moved) {
    const surviving = reports.find((report) => pathOf(report.href) === pathOf(moved.to.split("#")[0]))
    if (surviving) return { key: href, label: surviving.name, href: surviving.href, detail: "Report", kind: "report" }
  }
  for (const workspace of workspaces) for (const page of workspace.pages) {
    if (page.href === href) return { key: href, label: page.name, href: page.entryHref, detail: workspace.name, kind: page.reports ? "report" : "page" }
    const tab = page.tabs.find((entry) => entry.href === href)
    if (tab) return { key: href, label: tab.name === page.name ? page.name : `${page.name} › ${tab.name}`, href: tab.href, detail: workspace.name, kind: "tab" }
  }
  for (const report of reports) {
    if (report.href === href) return { key: href, label: report.name, href: report.href, detail: "Report", kind: "report" }
    const tab = report.tabs.find((entry) => entry.href === href)
    if (tab) return { key: href, label: `${report.name} › ${tab.name}`, href: tab.href, detail: "Report", kind: "report" }
  }
  return null
}

/** What the star in the top bar saves for this address: the report, else the open tab, else the page. */
export function starTargetFor(location: NavLocation): string | null {
  if (location.report) return location.report.href
  const page = location.page
  if (!page || page.reports) return null
  if (location.tab && location.tab.href !== page.href && location.tab.href !== page.entryHref) return location.tab.href
  return page.href
}

/**
 * Where an old report address goes for these roles (null: not an old report address). Keeps the query
 * (period, plant, tab) unless the target sets its own; the target's #part stays last.
 * The redirect pages of the absorbing streams use it: redirect(reportRedirectTarget("/reports/planning", roles, search)).
 */
export function reportRedirectTarget(from: string, roles?: Set<string> | null, search = ""): string | null {
  const entry = REPORT_REDIRECTS.find((row) => row.from === pathOf(from))
  if (!entry) return null
  const mayOpen = !entry.roles || !roles || roles.has("Owner") || roles.has("Admin") || entry.roles.some((role) => roles.has(role))
  const target = mayOpen ? entry.to : entry.else || entry.to
  const [beforeHash, hash = ""] = target.split("#")
  const [path, ownQuery = ""] = beforeHash.split("?")
  const query = new URLSearchParams(search.replace(/^\?/, ""))
  new URLSearchParams(ownQuery).forEach((value, key) => query.set(key, value))
  const text = query.toString()
  return `${path}${text ? `?${text}` : ""}${hash ? `#${hash}` : ""}`
}

/** The old report names a surviving report answers now (for search: "Throughput" still finds Production). */
export function absorbedNames(report: Pick<NavReport, "href">): string[] {
  const base = pathOf(report.href)
  return Array.from(new Set(REPORT_REDIRECTS.filter((row) => pathOf(row.to.split("#")[0]) === base).map((row) => row.name)))
}

export const reportAreaLabel = (area: string) => {
  const workspace = WORKSPACES.find((entry) => entry.key === area)
  return workspace?.reportsLabel || workspace?.name || area
}
