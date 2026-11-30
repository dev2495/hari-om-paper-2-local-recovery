"use client"

import { Star } from "lucide-react"
import { createContext, useCallback, useContext, useMemo } from "react"

import { useApp } from "@/context/AppContext"
import { useNavPreferences, useSaveShortcuts } from "@/hooks/use-navigation"
import { useJobCardAggregates } from "@/hooks/use-production"
import { useSalesOrderAggregates } from "@/hooks/use-sales"
import { useNotificationSummary } from "@/hooks/use-workspace"
import { isGateOnly, resolveTarget, visibleReports, visibleWorkspaces, type NavTarget, type VisibleReport, type VisibleWorkspace } from "@/lib/nav-model"
import { canReadJobCardAggregates } from "@/lib/role-matrix"
import { cn } from "@/lib/utils"
import { defaultShortcutsFor } from "@/lib/workspace"

export type NavBadge = { count: number; tone?: "rose" | "amber" | "primary"; label: string }

type NavContextValue = {
  roles: Set<string>
  gateOnly: boolean
  workspaces: VisibleWorkspace[]
  reports: VisibleReport[]
  /** The saved list, or the role's defaults until the person saves their own. */
  shortcutHrefs: string[]
  /** Shortcuts this person may open, in their order. */
  shortcuts: NavTarget[]
  usingDefaults: boolean
  isStarred: (href: string) => boolean
  toggleStar: (href: string) => void
  /** Counts the app already fetches, by page address (no new polling). */
  badges: Record<string, NavBadge | undefined>
}

const NavContext = createContext<NavContextValue | null>(null)

const MAX_SHORTCUTS = 30

/** Everything the sidebar, search, workspace homes and All reports share. Built once in the dashboard layout. */
export function useNavState(user: { email?: string; role?: string | null; roles?: string[] } | null): NavContextValue {
  const { showToast } = useApp()
  const roles = useMemo(() => new Set([user?.role, ...(user?.roles || [])].filter(Boolean) as string[]), [user?.role, user?.roles])
  const gateOnly = isGateOnly(roles)
  const workspaces = useMemo(() => visibleWorkspaces(roles), [roles])
  const reports = useMemo(() => visibleReports(roles), [roles])
  const preferences = useNavPreferences(Boolean(user?.email) && !gateOnly)
  const { mutate: saveShortcuts } = useSaveShortcuts()
  const defaults = useMemo(() => defaultShortcutsFor(Array.from(roles)), [roles])
  const saved = preferences.data?.shortcuts
  const usingDefaults = !Array.isArray(saved)
  // A gate-only login keeps its one-page sidebar, as today: no shortcuts.
  const shortcutHrefs = useMemo(() => (gateOnly ? [] : Array.isArray(saved) ? saved : defaults), [gateOnly, saved, defaults])
  const shortcuts = useMemo(() => {
    const seen = new Set<string>()
    return shortcutHrefs.map((href) => resolveTarget(href, workspaces, reports)).filter((target): target is NavTarget => {
      if (!target || seen.has(target.href)) return false
      seen.add(target.href)
      return true
    })
  }, [shortcutHrefs, workspaces, reports])
  const isStarred = useCallback((href: string) => shortcutHrefs.includes(href), [shortcutHrefs])
  const toggleStar = useCallback((href: string) => {
    const next = shortcutHrefs.includes(href) ? shortcutHrefs.filter((entry) => entry !== href) : [...shortcutHrefs, href].slice(-MAX_SHORTCUTS)
    saveShortcuts(next, { onError: () => showToast("The shortcut could not be saved. Try again.", "error") })
  }, [shortcutHrefs, saveShortcuts, showToast])

  const visibleHrefs = useMemo(() => new Set(workspaces.flatMap((workspace) => workspace.pages.map((page) => page.href))), [workspaces])
  const inbox = useNotificationSummary(Boolean(user) && !gateOnly)
  const sales = useSalesOrderAggregates(Boolean(user) && visibleHrefs.has("/sales-orders"))
  const jobs = useJobCardAggregates(Boolean(user) && canReadJobCardAggregates(Array.from(roles)) && (visibleHrefs.has("/production/job-cards") || visibleHrefs.has("/quality")))
  const badges = useMemo(() => {
    const count = (value: unknown) => Number(value || 0)
    const unread = count(inbox.data?.unread)
    const drafts = count(sales.data?.draft_count)
    const overdue = count(jobs.data?.due_overdue)
    const holds = count(jobs.data?.qc_holds)
    return {
      "/inbox": unread ? { count: unread, tone: inbox.data?.by_priority?.critical ? "rose" as const : "primary" as const, label: `${unread} unread` } : undefined,
      "/sales-orders": drafts ? { count: drafts, tone: "amber" as const, label: `${drafts} draft order${drafts === 1 ? "" : "s"}` } : undefined,
      "/production/job-cards": overdue ? { count: overdue, tone: "rose" as const, label: `${overdue} job card${overdue === 1 ? "" : "s"} overdue` } : undefined,
      "/quality": holds ? { count: holds, tone: "amber" as const, label: `${holds} QC hold${holds === 1 ? "" : "s"}` } : undefined,
    }
  }, [inbox.data, sales.data, jobs.data])

  return useMemo(
    () => ({ roles, gateOnly, workspaces, reports, shortcutHrefs, shortcuts, usingDefaults, isStarred, toggleStar, badges }),
    [roles, gateOnly, workspaces, reports, shortcutHrefs, shortcuts, usingDefaults, isStarred, toggleStar, badges],
  )
}

export function NavProvider({ value, children }: { value: NavContextValue; children: React.ReactNode }) {
  return <NavContext.Provider value={value}>{children}</NavContext.Provider>
}

export function useNav(): NavContextValue {
  const value = useContext(NavContext)
  if (!value) throw new Error("useNav needs the dashboard layout")
  return value
}

/** A star that adds a page, tab or report to My shortcuts (or takes it off). */
export function ShortcutStar({ href, label, className, size = 16 }: { href: string; label: string; className?: string; size?: number }) {
  const { isStarred, toggleStar } = useNav()
  const on = isStarred(href)
  return (
    <button
      type="button"
      className={cn("tube-icon-button shrink-0", on && "!text-signal-amber-ink", className)}
      aria-pressed={on}
      aria-label={on ? `Remove ${label} from My shortcuts` : `Add ${label} to My shortcuts`}
      title={on ? "In My shortcuts (tap to remove)" : "Add to My shortcuts"}
      onClick={(event) => { event.preventDefault(); event.stopPropagation(); toggleStar(href) }}
    >
      <Star size={size} fill={on ? "currentColor" : "none"} aria-hidden="true" />
    </button>
  )
}
