"use client"

import Link from "next/link"
import { useCallback, useLayoutEffect, useRef, useState, type CSSProperties } from "react"
import {
  AlertTriangle, BarChart3, BookCheck, BookOpen, Boxes, CalendarClock, ChevronRight, ClipboardCheck, ClipboardList, ClipboardPen, DoorOpen, Factory, FileText,
  Fuel, Gauge, HandHelping, Home, Inbox, Layers, LayoutTemplate, LineChart, LockKeyhole, Package, Route, ScrollText, Settings, ShieldCheck, ShoppingCart, Sparkles, Star,
  Tag, Truck, Undo2, UserCheck, Users, Warehouse, type LucideIcon,
} from "lucide-react"

import type { NavBadge } from "@/components/workspace/nav-context"
import { activeModuleLink } from "@/lib/module-navigation"
import type { NavLocation, NavTarget, VisibleWorkspace } from "@/lib/nav-model"
import { cn } from "@/lib/utils"

export const WORKSPACE_ICON: Record<string, LucideIcon> = {
  home: Home, sales: ClipboardList, production: Factory, quality: ShieldCheck, purchase: ShoppingCart, stores: Warehouse,
  dispatch: Truck, reports: BarChart3, settings: Settings,
}

/** One accent per workspace so the rail reads as sections at a glance (theme tokens, so dark mode follows). */
const WORKSPACE_ACCENT: Record<string, string> = {
  home: "var(--chart-2)", sales: "var(--chart-1)", production: "var(--chart-3)", quality: "var(--primary)", purchase: "var(--chart-4)",
  stores: "var(--chart-6)", dispatch: "var(--chart-5)", reports: "var(--chart-8)", settings: "var(--muted-foreground)",
}

export const PAGE_ICON: Record<string, LucideIcon> = {
  "my-desk": Gauge, inbox: Inbox, "my-visitors": UserCheck, "my-requests": HandHelping,
  orders: ClipboardList,
  planner: Sparkles, "job-cards": Factory, "log-output": ClipboardPen, "log-qc": ShieldCheck, "box-labels": Tag, specifications: ScrollText, "month-end-close": BookCheck,
  "qc-desk": ShieldCheck, "incoming-qc": ClipboardList, "in-process-qc": Factory, holds: LockKeyhole, complaints: Undo2, "qc-rules": ScrollText,
  "purchase-planner": CalendarClock, "open-pos": FileText, "purchase-orders": FileText, "expected-arrivals": Truck, approvals: ShieldCheck, "bills-claims": ScrollText,
  "goods-inward": Package, "issue-to-floor": Layers, stock: Boxes, "counts-book": ClipboardCheck, "doc-vault": FileText, "rm-costing": ScrollText,
  dispatch: Truck, trips: Route, "vehicle-costs": Fuel, "vehicles-drivers": Truck, gate: DoorOpen,
  "all-reports": LineChart,
  masters: Layers, system: Users, "job-card-layout": LayoutTemplate, audit: FileText,
}
const pageIcon = (key: string) => PAGE_ICON[key] || AlertTriangle

type Box = { top: number; height: number } | null

export function SidebarNav({
  workspaces,
  location,
  pathname,
  search = "",
  shortcuts,
  usingDefaults,
  isOpen,
  onToggle,
  onNavigate,
  badges,
  guideHref,
  mobile = false,
  compact = false,
}: {
  workspaces: VisibleWorkspace[]
  location: NavLocation
  pathname: string
  /** The address query: tab links (?tab=book) are marked from it. */
  search?: string
  shortcuts: NavTarget[]
  usingDefaults: boolean
  isOpen: (key: string) => boolean
  onToggle: (key: string) => void
  onNavigate?: () => void
  badges: Record<string, NavBadge | undefined>
  /** The Guide link at the bottom (none for a gate-only login). */
  guideHref?: string | null
  mobile?: boolean
  compact?: boolean
}) {
  const canvas = useRef<HTMLDivElement | null>(null)
  const scroller = useRef<HTMLElement | null>(null)
  const [active, setActive] = useState<Box>(null)
  const [hover, setHover] = useState<Box>(null)

  const measure = useCallback((element: Element | null): Box => {
    if (!element || !canvas.current) return null
    const host = canvas.current.getBoundingClientRect()
    const rect = element.getBoundingClientRect()
    if (!rect.height) return null
    return { top: rect.top - host.top, height: rect.height }
  }, [])

  // Re-measure the active item whenever the route, the open workspace or the width changes, and while it animates.
  useLayoutEffect(() => {
    const element = canvas.current
    if (!element) return
    const update = () => setActive(measure(element.querySelector('[data-level="top"][aria-current="page"]')))
    update()
    const observer = new ResizeObserver(update)
    observer.observe(element)
    element.addEventListener("transitionend", update)
    return () => {
      observer.disconnect()
      element.removeEventListener("transitionend", update)
    }
  }, [location.page?.key, location.workspace?.key, pathname, compact, workspaces, measure])

  // Keep the current page (or its tab) scrolled into view, never hidden below the fold or under the user card.
  useLayoutEffect(() => {
    const nav = scroller.current
    if (!nav) return
    const reveal = () => {
      const target = (nav.querySelector('[data-level="sub"][aria-current="page"]') || nav.querySelector('[data-level="top"][aria-current="page"]')) as HTMLElement | null
      if (!target) return
      const navBox = nav.getBoundingClientRect()
      const box = target.getBoundingClientRect()
      const margin = 48
      if (box.top >= navBox.top + margin && box.bottom <= navBox.bottom - margin) return
      nav.scrollTop += box.top - navBox.top - nav.clientHeight / 2 + box.height / 2
    }
    reveal()
    const timer = window.setTimeout(reveal, 320)
    return () => window.clearTimeout(timer)
  }, [location.page?.key, pathname, search, compact])

  const style = (box: Box): CSSProperties | undefined => (box ? { transform: `translateY(${box.top}px)`, height: box.height } : undefined)
  const spot = { onMouseEnter: (event: React.MouseEvent<HTMLElement>) => setHover(measure(event.currentTarget)), onFocus: (event: React.FocusEvent<HTMLElement>) => setHover(measure(event.currentTarget)) }
  const navigate = (event: React.MouseEvent<HTMLElement>) => { onNavigate?.(); if (compact && event.detail > 0) event.currentTarget.blur() }
  const main = workspaces.filter((workspace) => !workspace.bottom)
  const bottom = workspaces.filter((workspace) => workspace.bottom)
  const suffix = mobile ? "-m" : ""
  const currentShortcut = shortcuts.find((target) => target.href === pathname || (location.page && target.href === location.page.entryHref && !location.tab))

  const renderWorkspace = (workspace: VisibleWorkspace, index: number) => {
    const open = !workspace.single && isOpen(workspace.key)
    const here = location.workspace?.key === workspace.key
    const Icon = WORKSPACE_ICON[workspace.key] || Layers
    const waiting = workspace.pages.map((page) => badges[page.href]).filter(Boolean) as NavBadge[]
    const titleHref = workspace.single ? workspace.pages[0].entryHref : workspace.homeHref
    const titleCurrent = workspace.single ? here : Boolean(here && location.home)
    const listId = `nav-ws-${workspace.key}${suffix}`
    return (
      <div className="tube-nav-group" key={workspace.key} data-open={open} data-active={here} style={{ ["--group-accent" as any]: `hsl(${WORKSPACE_ACCENT[workspace.key] || "var(--primary)"})`, ["--group-index" as any]: index }}>
        <div className="flex items-center gap-0.5">
          <Link
            href={titleHref}
            className="tube-nav-link min-w-0 flex-1 font-semibold"
            data-level="top"
            data-testid={`nav-ws:${workspace.key}`}
            aria-current={titleCurrent ? "page" : undefined}
            aria-label={!open && waiting.length ? `${workspace.name}, something waits here: ${waiting.map((badge) => badge.label).join(", ")}` : workspace.name}
            title={compact ? workspace.name : !open && waiting.length ? `Waiting here: ${waiting.map((badge) => badge.label).join(", ")}` : undefined}
            {...spot}
            onClick={navigate}
          >
            <Icon aria-hidden="true" />
            <span className="tube-nav-label">{workspace.name}</span>
            {!open && waiting.length ? <span className="h-2 w-2 shrink-0 rounded-full bg-signal-rose-ink" data-testid={`nav-dot:${workspace.key}`} aria-hidden="true" /> : null}
            {workspace.single ? null : <span className="tube-nav-group-count" aria-hidden="true">{workspace.pages.length}</span>}
          </Link>
          {workspace.single ? null : (
            <button
              type="button"
              className={cn("grid shrink-0 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-foreground/[.05] hover:text-foreground", mobile ? "h-11 w-11" : "h-8 w-7")}
              aria-expanded={open}
              aria-controls={listId}
              aria-label={open ? `Hide the pages of ${workspace.name}` : `Show the pages of ${workspace.name}`}
              onClick={() => onToggle(workspace.key)}
            >
              <ChevronRight size={13} aria-hidden="true" className={cn("transition-transform duration-200", open && "rotate-90")} />
            </button>
          )}
        </div>
        {workspace.single && here && workspace.pages[0].tabs.length ? renderTabs(workspace.pages[0]) : null}
        {workspace.single ? null : (
          <div className="tube-nav-items" id={listId}>
            <div className="ml-2.5">
              {workspace.pages.map((page, pageIndex) => {
                const isCurrent = location.page?.key === page.key
                const badge = badges[page.href]
                const PageIcon = pageIcon(page.key)
                return (
                  <div key={page.key} style={{ ["--item-index" as any]: pageIndex }}>
                    <Link
                      href={page.entryHref}
                      className="tube-nav-link"
                      data-level="top"
                      data-testid={`nav-page:${page.key}`}
                      aria-label={badge ? `${page.name}, ${badge.label}` : page.name}
                      title={compact ? page.name : undefined}
                      aria-current={isCurrent ? "page" : undefined}
                      tabIndex={open ? undefined : -1}
                      {...spot}
                      onClick={navigate}
                    >
                      <PageIcon aria-hidden="true" />
                      <span className="tube-nav-label">{page.name}</span>
                      {page.isNew ? <span className="shrink-0 rounded-full bg-signal-emerald-soft px-1.5 text-[10px] font-semibold text-signal-emerald-ink">new</span> : null}
                      {badge ? <em className={cn("tube-nav-badge", badge.tone && `is-${badge.tone}`)} key={badge.count}>{badge.count > 99 ? "99+" : badge.count}</em> : null}
                    </Link>
                    {isCurrent && page.tabs.length ? renderTabs(page) : null}
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>
    )
  }

  const renderTabs = (page: VisibleWorkspace["pages"][number]) => (
    <div className="tube-subnav">
      {page.tabs.map((tab) => (
        <Link
          key={tab.href}
          href={tab.href}
          className="tube-nav-link"
          data-level="sub"
          aria-current={activeModuleLink(page.tabs, pathname, search)?.href === tab.href ? "page" : undefined}
          onMouseEnter={(event) => setHover(measure(event.currentTarget))}
          onClick={navigate}
        >
          <span className="tube-nav-label">{tab.name}</span>
        </Link>
      ))}
    </div>
  )

  return (
    <nav ref={scroller} className="tube-navigation" aria-label={mobile ? "Mobile workspaces" : "Workspaces"} onMouseLeave={() => setHover(null)}>
      <div ref={canvas} className="tube-nav-canvas flex min-h-full flex-col">
        <span className="tube-nav-spotlight" data-visible={Boolean(hover)} style={style(hover)} aria-hidden="true" />
        <span className="tube-nav-active" data-visible={Boolean(active)} style={style(active)} aria-hidden="true" />
        {shortcuts.length ? (
          <div className="tube-nav-group" data-open="true" data-testid="nav-shortcuts">
            <p className="tube-nav-group-toggle" title={usingDefaults ? "Suggested for your role. Star any page to make this list your own." : "Star or unstar any page to change this list."}>
              <span className="tube-nav-group-title">My shortcuts</span>
            </p>
            <div>
              {shortcuts.map((target) => (
                <Link
                  key={target.key}
                  href={target.href}
                  className="tube-nav-link"
                  data-level="shortcut"
                  aria-current={currentShortcut?.key === target.key ? "true" : undefined}
                  title={compact ? target.label : target.detail}
                  {...spot}
                  onClick={navigate}
                >
                  <Star aria-hidden="true" className="text-signal-amber-ink" fill="currentColor" />
                  <span className="tube-nav-label">{target.label}</span>
                </Link>
              ))}
            </div>
          </div>
        ) : null}
        {main.length ? <p className="tube-nav-group-toggle"><span className="tube-nav-group-title">Workspaces</span></p> : null}
        {main.map(renderWorkspace)}
        {bottom.length || guideHref ? (
          <div className="mt-auto border-t border-border/70 pt-1.5" data-testid="nav-bottom">
            {bottom.map((workspace, index) => renderWorkspace(workspace, main.length + index))}
            {guideHref ? (
              <Link href={guideHref} className="tube-nav-link" data-level="top" data-testid="nav-guide" aria-current={location.guide ? "page" : undefined} title={compact ? "Guide" : undefined} {...spot} onClick={navigate}>
                <BookOpen aria-hidden="true" />
                <span className="tube-nav-label">Guide</span>
              </Link>
            ) : null}
          </div>
        ) : null}
      </div>
    </nav>
  )
}

