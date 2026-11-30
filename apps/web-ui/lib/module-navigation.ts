import navModel from "./nav-model.json"

export type ModuleLink = {
  name: string
  /** A page, or a tab of a page ("/inventory/stock-control?tab=book"). */
  href: string
  /** Other pages that belong under this link (a count's own pages sit under Counts). */
  also?: string[]
  /** For a tab link: the tab the page opens on when the address has no tab. */
  defaultTab?: boolean
  /** Roles that see this link (blank = everyone who sees its menu entry; Owner and Admin always). */
  roles?: string[] | null
  /** Only the Owner (not Admin), like the old Production season entry. */
  ownerOnly?: boolean
}

/** Can someone with these roles see the link? Same rule as the sidebar's entries. */
export function canSeeModuleLink(link: ModuleLink, roles: Set<string>): boolean {
  if (link.ownerOnly) return roles.has("Owner")
  if (!link.roles?.length || roles.has("Owner") || roles.has("Admin")) return true
  return link.roles.some((role) => roles.has(role))
}

const pathOf = (href: string) => href.split("?")[0]
const queryOf = (href: string) => new URLSearchParams(href.split("?")[1] || "")

/** The longest page of the link (its own path or one of `also`) that contains the path, else "". */
export function moduleLinkBase(link: ModuleLink, pathname: string): string {
  return [pathOf(link.href), ...(link.also || [])]
    .filter((base) => pathname === base || pathname.startsWith(base + "/"))
    .sort((a, b) => b.length - a.length)[0] || ""
}

/** Does the path belong to this module link (its page, a sub-page, or one of `also`)? */
export function moduleLinkCovers(link: ModuleLink, pathname: string): boolean {
  return Boolean(moduleLinkBase(link, pathname))
}

/** The module link a page belongs to. On the page itself a tab link wins when the address has its tab
 * (the default tab when it has none); deeper pages take the longest link they sit under, so
 * /inventory/counts/<id> marks Counts and /production/reconciliation/limits marks Usage limits. */
export function activeModuleLink(links: ModuleLink[] | undefined, pathname: string, search = ""): ModuleLink | undefined {
  const list = links || []
  const current = new URLSearchParams(search.replace(/^\?/, ""))
  const onPage = list.filter((link) => pathOf(link.href) === pathname)
  if (onPage.length) {
    const exact = onPage.find((link) => {
      const wanted = Array.from(queryOf(link.href).entries())
      return wanted.length > 0 && wanted.every(([key, value]) => current.get(key) === value)
    })
    return exact || onPage.find((link) => !queryOf(link.href).toString()) || onPage.find((link) => link.defaultTab) || onPage[0]
  }
  let best: ModuleLink | undefined
  let bestLength = 0
  for (const link of list) {
    const base = moduleLinkBase(link, pathname)
    if (base && (base.length > bestLength || (base.length === bestLength && link.defaultTab))) {
      best = link
      bestLength = base.length
    }
  }
  return best
}

/**
 * Each page's tabs, keyed by the page's address (30 Nov 2026): they now live with their workspace pages in
 * nav-model.json, so the sidebar, the workspace homes, search and the e2e check read one list. Small pages
 * became tabs of the page they belong to (Job card manager = Manage, Fuel / Maintenance / Driver pay =
 * Vehicle costs, Invoice differences + Debit notes = Bills & claims); their addresses are unchanged.
 */
type ModelPage = { href: string; tabs?: ModuleLink[] }
export const MODULE_NAVIGATION: Record<string, ModuleLink[]> = Object.fromEntries(
  (navModel.workspaces as Array<{ pages: ModelPage[] }>)
    .flatMap((workspace) => workspace.pages)
    .filter((page) => page.tabs?.length)
    .map((page) => [page.href, page.tabs as ModuleLink[]]),
)
