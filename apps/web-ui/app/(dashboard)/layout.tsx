"use client"

import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { AlertTriangle, CheckCircle2, CircleDot, CircleHelp, Info, LogOut, Menu, PanelLeftClose, PanelLeftOpen, X } from "lucide-react"
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { PlantSwitcher } from "@/components/PlantSwitcher"
import { BooksLockedChip } from "@/components/workspace/books-locked-chip"
import { SeasonChip } from "@/components/workspace/SeasonChip"
import { NotificationCenter } from "@/components/workspace/notification-center"
import { RoleSwitcher } from "@/components/workspace/role-switcher"
import { AppearanceControls, ThemeToggle } from "@/components/workspace/appearance-controls"
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogTrigger } from "@/components/ui/dialog"
import { useApp } from "@/context/AppContext"
import { useAuth } from "@/context/AuthContext"
import { guideHrefFor } from "@/lib/guide-paths"
import { GUIDE_LINK, locate, resolveTarget, starTargetFor } from "@/lib/nav-model"
import { roleLabel } from "@/lib/role-matrix"
import { RouteProgress } from "@/components/workspace/route-progress"
import { SidebarNav, WORKSPACE_ICON } from "@/components/workspace/sidebar-nav"
import { GlobalSearch } from "@/components/workspace/global-search"
import { NavProvider, ShortcutStar, useNavState } from "@/components/workspace/nav-context"
import { BreadcrumbCapsule } from "@/components/workspace/breadcrumb-capsule"
import { BreadcrumbLabelProvider, useBreadcrumbLabelFor } from "@/components/workspace/breadcrumb-label"
import { usePeopleDirectory, usePeopleReady } from "@/hooks/use-people"
import { forgetPeople } from "@/lib/people"
import { MessageMirror } from "@/components/workspace/message-mirror"

const SIDEBAR_STORAGE_KEY = "hariom_sidebar_pinned_v3"

// The sidebar (30 Nov 2026, plan section 11): 8 workspaces, My shortcuts, Settings and Guide at the bottom.
// Its pages, tabs and roles are lib/nav-model.json; who sees what is lib/nav-model.ts (the old canSeeLink, unchanged).

// The address query (?mode= for Log QC, ?tab= for the stock hub's tabs) marks the right menu entry.
function SearchWatcher({ onChange }: { onChange: (search: string) => void }) {
  const params = useSearchParams()
  const search = params?.toString() || ""
  useEffect(() => { onChange(search) }, [search, onChange])
  return null
}

// Pages may name their own last breadcrumb (useBreadcrumbLabel), so the provider wraps the whole shell.
export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return <BreadcrumbLabelProvider><DashboardShell>{children}</DashboardShell></BreadcrumbLabelProvider>
}

// The last crumb for a record page (".../counts/<id>") when the page does not name itself.
const RECORD_CRUMB: Record<string, string> = {
  "/inventory/counts": "Count",
  "/inventory/locations": "Location",
  "/production/job-cards": "Job card",
  "/sales-orders": "Order",
  "/purchase": "Purchase order",
  "/logistics/dispatch": "Dispatch",
}
// Fixed sub-pages whose URL word is not the name people use.
const PAGE_CRUMB: Record<string, string> = {
  "/inventory/locations/labels": "Rack labels",
}

function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || "/dashboard"
  const router = useRouter()
  const { toast, clearToast } = useApp()
  const { user, isLoading, logout, activeRole } = useAuth()
  // Names, not logins, wherever pages say who did something (client 2026-10-28).
  const peopleQuery = usePeopleDirectory(user)
  // Pages show people by name while they render, so a page waits (briefly) for the directory's first load.
  const namesReady = usePeopleReady(peopleQuery, Boolean(user?.email))
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [sidebarPinned, setSidebarPinned] = useState(true)
  // Only the workspace of the current page is open; the chevron peeks into another (undefined = follow the page).
  const [peek, setPeek] = useState<string | null | undefined>(undefined)
  const [searchOpen, setSearchOpen] = useState(false)
  const nav = useNavState(user)
  const { roles: userRoles, workspaces, reports, gateOnly, shortcuts, usingDefaults, badges } = nav
  const [navSearch, setNavSearch] = useState("")
  const location = useMemo(() => locate(workspaces, reports, pathname, navSearch), [workspaces, reports, pathname, navSearch])
  const pageCrumb = useBreadcrumbLabelFor(pathname)
  const crumbs = useMemo(() => {
    const list: Array<{ label: string; href?: string; icon?: any }> = []
    const { workspace, page, tab, report } = location
    if (location.guide) list.push({ label: GUIDE_LINK.name, href: GUIDE_LINK.href })
    if (workspace) list.push({ label: workspace.name, href: workspace.homeHref, icon: WORKSPACE_ICON[workspace.key] })
    if (page && !page.reports) list.push({ label: page.name, href: page.entryHref })
    if (report) list.push({ label: report.name, href: report.href })
    else if (page && tab && tab.name !== page.name) list.push({ label: tab.name, href: tab.href })
    const base = location.base
    const deeper = page && base && pathname.startsWith(base + "/") ? pathname.slice(base.length).split("/").filter(Boolean) : []
    if (deeper.length) {
      // One crumb per level below the page: "<id>" is the record ("Count"), "rack/<id>" is a
      // "Rack", a plain word is its own page. Every level but the last links back to itself.
      const isId = (part: string) => /^[0-9a-f-]{20,}$/i.test(part) || part === "unassigned"
      const words = (part: string) => part.replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase())
      let path = base
      for (let index = 0; index < deeper.length; index += 1) {
        const part = deeper[index]
        const next = deeper[index + 1]
        if (isId(part)) {
          path += `/${part}`
          // /logistics/dispatch/<job card>/print has no page at /logistics/dispatch/<job card>: no crumb for it.
          if (base === "/logistics/dispatch" && next) continue
          list.push({ label: RECORD_CRUMB[base] || "Detail", href: path })
        } else if (next && isId(next)) {
          path += `/${part}/${next}`
          index += 1
          list.push({ label: words(part), href: path })
        } else {
          path += `/${part}`
          list.push({ label: PAGE_CRUMB[path] || words(part), href: path })
        }
      }
    }
    if (list.length) list[list.length - 1] = { ...list[list.length - 1], href: undefined }
    if (pageCrumb && list.length) list[list.length - 1] = { ...list[list.length - 1], label: pageCrumb, href: undefined }
    return list.length ? list : [{ label: "Workspace" }]
  }, [location, pathname, pageCrumb])
  const openHref = location.report?.href || location.page?.entryHref
  const starHref = gateOnly ? null : starTargetFor(location)
  const starLabel = starHref ? resolveTarget(starHref, workspaces, reports)?.label : null
  useEffect(() => {
    try {
      const saved = localStorage.getItem(SIDEBAR_STORAGE_KEY); if (saved !== null) setSidebarPinned(saved === "true")
    } catch { /* Session-only layout. */ }
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setSearchOpen(open => !open) }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])
  // Signed out on a deep link (a scanned job card or label, an idle phone): login comes back to the
  // same page and query (client 2026-10-27). A deliberate Logout goes to a plain login page.
  const signingOut = useRef(false)
  useEffect(() => {
    if (isLoading || user) return
    forgetPeople()
    if (signingOut.current) { router.replace("/login"); return }
    router.replace(`/login?reason=session&next=${encodeURIComponent(window.location.pathname + window.location.search)}`)
  }, [isLoading, user, router])
  useEffect(() => { setMobileNavOpen(false); setSearchOpen(false); setPeek(undefined) }, [pathname])
  // The gate desk login opens only /gate (the server refuses everything else for it too).
  useEffect(() => { if (user && gateOnly && pathname !== "/gate" && !pathname.startsWith("/gate/")) router.replace("/gate") }, [user, gateOnly, pathname, router])
  const toggleSidebar = () => {
    setSidebarPinned(!sidebarPinned)
    try { localStorage.setItem(SIDEBAR_STORAGE_KEY, String(!sidebarPinned)) } catch { /* Session-only layout. */ }
  }
  const signOut = async () => { signingOut.current = true; await logout(); router.push("/login") }
  const navigate = (href: string) => { setSearchOpen(false); setMobileNavOpen(false); router.push(href) }
  const initials = (user?.name || "Hari Om").split(/\s+/).slice(0,2).map(word => word[0]).join("")
  const isOpen = useCallback((key: string) => (peek === undefined ? key === location.workspace?.key : peek === key), [peek, location.workspace?.key])
  const toggleWorkspace = (key: string) => setPeek(isOpen(key) ? null : key)
  const navigation = (mobile = false) => <SidebarNav
    workspaces={workspaces}
    location={location}
    pathname={pathname}
    search={navSearch}
    shortcuts={shortcuts}
    usingDefaults={usingDefaults}
    mobile={mobile}
    compact={!sidebarPinned && !mobile}
    isOpen={isOpen}
    onToggle={toggleWorkspace}
    onNavigate={() => setMobileNavOpen(false)}
    badges={badges}
    guideHref={gateOnly ? null : GUIDE_LINK.href}
  />
  if (isLoading) return <div className="tube-shell" role="status" aria-label="Loading workspace">
    <aside className="tube-rail"><div className="tube-brand"><span className="tube-mark"><CircleDot size={18} strokeWidth={1.75} /></span><span className="tube-brand-label"><strong>Hari Om <span className="text-primary">TubeOS</span></strong><small>Paper tube manufacturing</small></span></div><div className="space-y-2 p-3">{Array.from({ length: 9 }, (_, n) => <div key={n} className="skeleton h-7" style={{ width: `${60 + ((n * 17) % 35)}%` }} />)}</div></aside>
    <div className="tube-workspace"><div className="tube-topbar"><div className="skeleton h-4 w-40" /></div><div className="tube-content space-y-5"><div className="skeleton h-8 w-72" /><div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[0,1,2,3].map(n => <div key={n} className="skeleton h-28 rounded-xl" />)}</div><div className="skeleton h-80 rounded-xl" /></div></div>
  </div>
  if (!user) return null
  return <NavProvider value={nav}><div className="tube-shell" data-rail={sidebarPinned ? "expanded" : "compact"}>
    <Suspense fallback={null}><SearchWatcher onChange={setNavSearch} /></Suspense>
    <a href="#workspace-content" className="tube-skip">Skip to workspace</a>
    <aside className="tube-rail" aria-label="Workspace navigation">
      <Link href="/dashboard" className="tube-brand" aria-label="Hari Om TubeOS home"><span className="tube-mark"><CircleDot size={18} strokeWidth={1.75} /></span><span className="tube-brand-label"><strong>Hari Om <span className="text-primary">TubeOS</span></strong><small>Paper tube manufacturing</small></span></Link>
      {navigation()}
      <div className="tube-user"><span className="tube-avatar">{initials}</span><div className="tube-user-detail min-w-0 flex-1"><p className="truncate text-xs font-semibold">{user.name}</p><p className="mt-1 truncate text-[11px] text-muted-foreground">{roleLabel(String(activeRole || user.role || user.roles?.[0] || ""))}</p></div><button className="tube-user-detail" aria-label="Logout" title="Logout" onClick={signOut}><LogOut size={15} /></button></div>
    </aside>
    <div className="tube-workspace">
      <header className="tube-topbar">
        <button type="button" className="tube-icon-button tube-desktop-toggle" aria-label={sidebarPinned ? "Collapse navigation" : "Expand navigation"} title={sidebarPinned ? "Collapse navigation" : "Expand navigation"} aria-expanded={sidebarPinned} onClick={toggleSidebar}>{sidebarPinned ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}</button>
        <Dialog open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
          <DialogTrigger asChild><button className="tube-icon-button tube-mobile-trigger" aria-label="Open workspace navigation"><Menu size={18} /></button></DialogTrigger>
          <DialogContent className="tube-sheet !left-0 !top-0 !h-dvh !max-h-dvh !w-[min(86vw,320px)] !translate-x-0 !translate-y-0 !rounded-none !rounded-r-2xl !border-y-0 !border-l-0 !bg-[hsl(var(--surface-2))] !p-0 flex flex-col gap-0">
            <div className="flex items-center gap-3 border-b border-border px-4 py-3"><span className="tube-mark"><CircleDot size={18} strokeWidth={1.75} /></span><div><DialogTitle className="!text-[15px]">Hari Om TubeOS</DialogTitle><DialogDescription className="!text-xs">Choose a workspace</DialogDescription></div></div>
            {navigation(true)}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border p-4"><RoleSwitcher mobile /><button className="erp-btn-secondary" onClick={signOut}><LogOut size={16} />Logout</button></div>
          </DialogContent>
        </Dialog>
        <div className="tube-context"><BreadcrumbCapsule routeKey={pathname} crumbs={crumbs} backHref={openHref && openHref.split("?")[0] !== pathname ? openHref : undefined} /></div>
        {starHref && starLabel ? <ShortcutStar href={starHref} label={starLabel} className="max-sm:!hidden" /> : null}
        <GlobalSearch open={searchOpen} onOpenChange={setSearchOpen} workspaces={workspaces} reports={reports} shortcuts={shortcuts} gateOnly={gateOnly} onNavigate={navigate} />
        <div className="ml-auto flex shrink-0 items-center gap-1 sm:ml-0">
          {gateOnly ? null : <SeasonChip />}<ThemeToggle /><AppearanceControls /><BooksLockedChip compact /><RoleSwitcher compact /><NotificationCenter />
          {userRoles.has("Owner") || userRoles.has("Admin") ? <PlantSwitcher compact /> : null}
          <Link href={guideHrefFor(pathname)} className="tube-icon-button max-[340px]:!hidden" aria-label="Open the guide for this page" title="Guide for this page" data-testid="page-guide"><CircleHelp size={17} /></Link>
        </div>
      </header>
      <main id="workspace-content" tabIndex={-1} className="tube-content focus:outline-none"><div key={pathname} className="tube-page">{namesReady ? children : <div className="space-y-5" role="status" aria-label="Loading page"><div className="skeleton h-8 w-72 max-w-full" /><div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[0, 1, 2, 3].map(n => <div key={n} className="skeleton h-28 rounded-xl" />)}</div><div className="skeleton h-80 rounded-xl" /></div>}</div></main>
    </div>
    <RouteProgress />
    <MessageMirror />
    {toast ? <div key={toast.message} className="tube-toast fixed bottom-4 right-4 z-[70] w-[min(400px,calc(100vw-32px))] overflow-hidden rounded-xl border border-border bg-popover text-popover-foreground shadow-pop" role={toast.type === "error" ? "alert" : "status"}><div className="flex items-start gap-3 p-3.5"><span className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full ${toast.type === "error" ? "bg-signal-rose-soft text-signal-rose-ink" : toast.type === "success" ? "bg-signal-emerald-soft text-signal-emerald-ink" : "bg-signal-blue-soft text-signal-blue-ink"}`}>{toast.type === "error" ? <AlertTriangle size={13} /> : toast.type === "success" ? <CheckCircle2 size={13} /> : <Info size={13} />}</span><p className="flex-1 text-[13px] leading-5">{toast.message}</p><button className="grid h-6 w-6 place-items-center rounded-md text-muted-foreground hover:bg-foreground/[.06] hover:text-foreground" aria-label="Dismiss notification" onClick={clearToast}><X size={14} /></button></div><div className={`h-0.5 ${toast.type === "error" ? "bg-signal-rose-ink/60" : toast.type === "success" ? "bg-signal-emerald-ink/60" : "bg-primary/60"}`} /></div> : null}
  </div></NavProvider>
}
