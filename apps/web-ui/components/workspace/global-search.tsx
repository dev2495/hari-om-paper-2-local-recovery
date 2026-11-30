"use client"

import { CornerDownLeft, FileSearch, Loader2, Search, Star } from "lucide-react"
import { useMemo, useState } from "react"

import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { PAGE_ICON, WORKSPACE_ICON } from "@/components/workspace/sidebar-nav"
import { useRecordSearch, type RecordHit } from "@/hooks/use-navigation"
import { GUIDE_LINK, absorbedNames, locate, reportAreaLabel, type NavTarget, type VisibleReport, type VisibleWorkspace } from "@/lib/nav-model"
import { WORKSPACE_JUMP_ITEMS } from "@/lib/workspace-jump"

type Entry = { key: string; name: string; detail: string; href: string; icon?: any; haystack: string }

const norm = (value: string) => value.toLowerCase().replace(/\s+/g, " ").trim()

/** Every page, tab and report this person may open, plus the extra jump targets (New sales order, rack labels…). */
function buildIndex(workspaces: VisibleWorkspace[], reports: VisibleReport[], gateOnly: boolean): Entry[] {
  const out: Entry[] = []
  const seen = new Set<string>()
  const add = (entry: Omit<Entry, "haystack">, extra: string[] = []) => {
    if (seen.has(entry.href + "|" + entry.name)) return
    seen.add(entry.href + "|" + entry.name)
    out.push({ ...entry, haystack: norm([entry.name, entry.detail, ...extra].join(" ")) })
  }
  for (const workspace of workspaces) {
    if (!workspace.single) add({ key: `ws:${workspace.key}`, name: workspace.name, detail: "Workspace home", href: workspace.homeHref, icon: WORKSPACE_ICON[workspace.key] }, [workspace.desc])
    for (const page of workspace.pages) {
      add({ key: `page:${page.key}`, name: page.name, detail: workspace.name, href: page.entryHref, icon: PAGE_ICON[page.key] }, [page.desc, ...(page.keywords || []), ...(page.legacy || [])])
      for (const tab of page.tabs) if (tab.name !== page.name) add({ key: `tab:${page.key}:${tab.href}`, name: `${page.name} › ${tab.name}`, detail: workspace.name, href: tab.href, icon: PAGE_ICON[page.key] }, page.keywords || [])
    }
  }
  for (const report of reports) {
    add({ key: `report:${report.key}`, name: report.name, detail: `Report · ${reportAreaLabel(report.area)}`, href: report.href, icon: PAGE_ICON["all-reports"] }, [report.desc, "report", report.legacy || "", ...absorbedNames(report)])
    for (const tab of report.tabs) add({ key: `report:${report.key}:${tab.href}`, name: `${report.name} › ${tab.name}`, detail: "Report", href: tab.href, icon: PAGE_ICON["all-reports"] })
  }
  if (!gateOnly) add({ key: "guide", name: GUIDE_LINK.name, detail: "Handbook and page guides", href: GUIDE_LINK.href }, ["help", "handbook"])
  // Extra places people jump to (a new order, rack labels): only those under a page this person may open.
  for (const item of WORKSPACE_JUMP_ITEMS) {
    const [path, query = ""] = item.href.split("?")
    const where = locate(workspaces, reports, path, query)
    if (!where.page || out.some((entry) => entry.href === item.href)) continue
    add({ key: `jump:${item.href}`, name: item.name, detail: where.workspace?.name || item.group, href: item.href, icon: PAGE_ICON[where.page.key] }, [item.description, ...(item.keywords || [])])
  }
  return out
}

function rank(entries: Entry[], query: string, limit: number): Entry[] {
  const needle = norm(query)
  if (!needle) return []
  const words = needle.split(" ")
  return entries
    .filter((entry) => words.every((word) => entry.haystack.includes(word)))
    .map((entry) => {
      const name = norm(entry.name)
      const score = name.startsWith(needle) ? 0 : name.split(/[\s›]+/).some((word) => word.startsWith(needle)) ? 1 : name.includes(needle) ? 2 : 3
      return { entry, score }
    })
    .sort((a, b) => a.score - b.score || a.entry.name.length - b.entry.name.length)
    .slice(0, limit)
    .map((row) => row.entry)
}

const focusRow = (index: number) => document.getElementById(`search-row-${index}`)?.focus()

export function GlobalSearch({
  open, onOpenChange, workspaces, reports, shortcuts, gateOnly, onNavigate,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspaces: VisibleWorkspace[]
  reports: VisibleReport[]
  shortcuts: NavTarget[]
  gateOnly: boolean
  onNavigate: (href: string) => void
}) {
  const [query, setQuery] = useState("")
  const index = useMemo(() => buildIndex(workspaces, reports, gateOnly), [workspaces, reports, gateOnly])
  const pages = useMemo(() => rank(index, query, 10), [index, query])
  const records = useRecordSearch(query, open && !gateOnly)
  const hits: RecordHit[] = query.trim().length >= 2 ? records.data?.items || [] : []
  const searching = query.trim().length >= 2 && records.isFetching
  const failed = query.trim().length >= 2 && (records.isError || Boolean(records.data?.warnings?.length))
  const idle = !query.trim()
  const suggestions: Entry[] = idle ? shortcuts.map((target) => ({ key: `star:${target.key}`, name: target.label, detail: target.detail, href: target.href, icon: Star, haystack: "" })) : []
  const rows: Array<{ key: string; name: string; detail?: string; href: string; icon?: any; chip?: string }> = idle
    ? suggestions
    : [...pages, ...hits.map((hit, n) => ({ key: `rec:${hit.kind}:${n}:${hit.href}`, name: hit.label, detail: hit.subtitle, href: hit.href, chip: hit.kind_label }))]
  const go = (href: string) => { setQuery(""); onNavigate(href) }
  const close = (next: boolean) => { if (!next) setQuery(""); onOpenChange(next) }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogTrigger asChild>
        <button className="tube-command sm:ml-auto" aria-label="Search pages and records" data-testid="global-search-open"><Search size={16} /><span>Search pages and records</span><kbd>Ctrl K</kbd></button>
      </DialogTrigger>
      <DialogContent className="!top-[12vh] !translate-y-0 gap-0 overflow-hidden !p-0 sm:max-w-xl">
        <div className="flex items-center gap-2 border-b border-border pl-4 pr-14 sm:pr-12">
          <Search size={16} className="shrink-0 text-muted-foreground" aria-hidden="true" />
          <DialogTitle className="sr-only">Search pages and records</DialogTitle>
          <DialogDescription className="sr-only">Find a page or tab, or a record: order number, job card number, AIT reel number, GRN number, vendor or customer.</DialogDescription>
          <Input
            autoFocus
            aria-label="Search pages and records"
            data-testid="global-search-input"
            placeholder="Page, SO no., job card, AIT reel, GRN, vendor, customer…"
            className="h-12 border-0 bg-transparent px-0 text-[14px] shadow-none focus-visible:ring-0"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && rows[0]) { event.preventDefault(); go(rows[0].href) }
              if (event.key === "ArrowDown") { event.preventDefault(); focusRow(0) }
            }}
          />
          {searching ? <Loader2 size={15} className="shrink-0 animate-spin text-muted-foreground" aria-label="Searching records" /> : null}
          <kbd className="hidden rounded border border-border bg-muted px-1.5 py-0.5 text-[10.5px] text-muted-foreground sm:inline">esc</kbd>
        </div>
        <div className="max-h-[60dvh] overflow-y-auto p-1.5" aria-label="Search results" data-testid="global-search-results">
          {idle ? (
            <p className="px-2.5 pb-1 pt-2 text-[11px] font-medium text-muted-foreground">{suggestions.length ? "My shortcuts" : "Type a page name or a number"}</p>
          ) : null}
          {rows.map((row, position) => {
            const firstRecord = !idle && position === pages.length
            const Icon = row.icon || (row.chip ? FileSearch : CornerDownLeft)
            return (
              <div key={row.key}>
                {!idle && position === 0 && pages.length ? <p className="px-2.5 pb-1 pt-2 text-[11px] font-medium text-muted-foreground">Pages</p> : null}
                {firstRecord ? <p className="px-2.5 pb-1 pt-3 text-[11px] font-medium text-muted-foreground">Records in this plant</p> : null}
                <button
                  id={`search-row-${position}`}
                  type="button"
                  data-testid={row.chip ? "global-search-record" : "global-search-page"}
                  className="group flex min-h-[44px] w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left outline-none transition-colors hover:bg-foreground/[.05] focus-visible:bg-accent"
                  onClick={() => go(row.href)}
                  onKeyDown={(event) => {
                    if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); focusRow(position + (event.key === "ArrowDown" ? 1 : -1)) }
                  }}
                >
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-border bg-card text-muted-foreground group-hover:text-primary group-focus-visible:text-primary"><Icon size={15} aria-hidden="true" /></span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-medium">{row.name}</span>
                    {row.detail ? <span className="block truncate text-xs text-muted-foreground">{row.detail}</span> : null}
                  </span>
                  {row.chip ? <span className="shrink-0 rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground">{row.chip}</span> : null}
                </button>
              </div>
            )
          })}
          {!idle && !rows.length && !searching ? (
            <p className="p-5 text-center text-sm text-muted-foreground">Nothing found that your role can open. Try a page name, or a number such as SO/26/11/02, 26/11/01, AIT 00001 or P/26/001.</p>
          ) : null}
          {!idle && query.trim().length < 2 ? <p className="px-2.5 py-2 text-xs text-muted-foreground">Type 2 or more letters to search records too.</p> : null}
          {failed ? <p className="px-2.5 py-2 text-xs text-muted-foreground" role="status">Some records could not be searched just now{records.data?.warnings?.length ? ` (${records.data.warnings.map((warning) => warning.source).join(", ")})` : ""}. Pages are still listed.</p> : null}
        </div>
        <div className="flex items-center gap-3 border-t border-border bg-[hsl(var(--surface-2))] px-4 py-2 text-[11px] text-muted-foreground">
          <span><kbd className="rounded border border-border bg-card px-1">↑</kbd> <kbd className="rounded border border-border bg-card px-1">↓</kbd> move</span>
          <span><kbd className="rounded border border-border bg-card px-1">↵</kbd> open</span>
          <span className="ml-auto">Ctrl K anywhere</span>
        </div>
      </DialogContent>
    </Dialog>
  )
}
