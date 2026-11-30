"use client"

import Link from "next/link"
import { useParams } from "next/navigation"

import { AllReportsCatalog, ReportCard } from "@/components/reports/catalog"
import { PAGE_ICON } from "@/components/workspace/sidebar-nav"
import { PageHeader } from "@/components/workspace/page-header"
import { ShortcutStar, useNav } from "@/components/workspace/nav-context"
import { WORKSPACES, reportAreaLabel } from "@/lib/nav-model"

/**
 * A workspace's home (30 Nov 2026, plan section 11): a card for every page in it that this person may open,
 * with one line on what it is for and its tabs, then the workspace's own reports. /workspace/reports is the
 * All reports page.
 */
export default function WorkspaceHomePage() {
  const params = useParams<{ key: string }>()
  const key = String(params?.key || "")
  if (key === "reports") return <AllReportsCatalog />
  return <WorkspaceHome workspaceKey={key} />
}

function WorkspaceHome({ workspaceKey }: { workspaceKey: string }) {
  const { workspaces, reports, badges } = useNav()
  const known = WORKSPACES.find((entry) => entry.key === workspaceKey)
  const workspace = workspaces.find((entry) => entry.key === workspaceKey)
  if (!known || !workspace) {
    return (
      <div className="space-y-4" data-testid="workspace-home:empty">
        <PageHeader title={known?.name || "Workspace"} description={known ? "None of the pages in this workspace are open to your role." : "There is no workspace at this address."} />
        <Link href="/dashboard" className="erp-btn-secondary">Go to My desk</Link>
      </div>
    )
  }
  const own = reports.filter((report) => report.area === workspaceKey)
  return (
    <div className="space-y-6" data-testid={`workspace-home:${workspace.key}`}>
      <PageHeader title={workspace.name} description={`${workspace.desc} Open a page here or from the sidebar; star one to keep it in My shortcuts.`} />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {workspace.pages.map((page) => {
          const Icon = PAGE_ICON[page.key]
          const badge = badges[page.href]
          return (
            <div key={page.key} className="flex h-full flex-col gap-2 rounded-xl border border-border bg-card p-4 transition hover:border-signal-cyan-line" data-testid={`workspace-card:${page.key}`}>
              <div className="flex items-start gap-3">
                {Icon ? <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-secondary text-primary"><Icon size={17} aria-hidden="true" /></span> : null}
                <div className="min-w-0 flex-1">
                  <Link href={page.entryHref} className="text-[14px] font-semibold hover:text-primary">{page.name}</Link>
                  <div className="mt-0.5 flex flex-wrap gap-1.5">
                    {page.isNew ? <span className="rounded-full bg-signal-emerald-soft px-2 py-0.5 text-[11px] font-semibold text-signal-emerald-ink">New</span> : null}
                    {badge ? <span className={badge.tone === "rose" ? "rounded-full bg-signal-rose-soft px-2 py-0.5 text-[11px] font-semibold text-signal-rose-ink" : "rounded-full bg-signal-amber-soft px-2 py-0.5 text-[11px] font-semibold text-signal-amber-ink"}>{badge.label}</span> : null}
                  </div>
                </div>
                {page.reports ? null : <ShortcutStar href={page.href} label={page.name} className="-mr-1.5 -mt-1.5" />}
              </div>
              <p className="text-[13px] leading-5 text-muted-foreground">{page.desc}</p>
              {page.tabs.length > 1 ? (
                <div className="mt-auto flex flex-wrap gap-1.5 pt-1" aria-label={`Tabs of ${page.name}`}>
                  {page.tabs.map((tab) => <Link key={tab.href} href={tab.href} className="inline-flex min-h-[32px] items-center rounded-full border border-border px-2.5 text-[12px] text-muted-foreground hover:border-signal-cyan-line hover:text-foreground">{tab.name}</Link>)}
                </div>
              ) : null}
            </div>
          )
        })}
      </div>
      {own.length ? (
        <section className="space-y-2">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[15px] font-semibold">Reports for {workspace.key === "home" ? reportAreaLabel("home") : workspace.name}</h2>
            <Link href="/workspace/reports" className="text-[13px] font-medium text-primary hover:underline">All reports</Link>
          </div>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{own.map((report) => <ReportCard key={report.key} report={report} />)}</div>
        </section>
      ) : null}
    </div>
  )
}
