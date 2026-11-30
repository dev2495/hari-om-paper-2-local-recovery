"use client"

import { Search } from "lucide-react"
import Link from "next/link"
import { useMemo, useState } from "react"

import { ShortcutStar, useNav } from "@/components/workspace/nav-context"
import { WORKSPACES, reportAreaLabel, type VisibleReport } from "@/lib/nav-model"

import { PageHeader } from "@/components/workspace/page-header"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"

export type AudienceFilter = "all" | "owner" | "operations" | "commercial" | "inventory" | "quality" | "dispatch"

export const INTELLIGENCE_REPORTS: Array<{
  href: string
  title: string
  description: string
  audience: Exclude<AudienceFilter, "all">
}> = [
  // 30 Nov 2026 reports redo: the surviving pages and their names (absorbed addresses redirect; nav-model reportRedirects).
  { href: "/reports/owner", title: "Owner daily pack", description: "How we did this period and today, and what needs a decision: dispatch ₹, order book, on time, floor, quality, stock and the material check.", audience: "owner" },
  { href: "/production/reconciliation", title: "Month-end close", description: "Recipe use, issued and the month-end count per material; the gaps to explain before the month is closed.", audience: "owner" },
  { href: "/reports/production", title: "Production", description: "Output by stage against plan, machines, operators, stopped work and how late output is entered.", audience: "operations" },
  { href: "/reports/plan-vs-actual", title: "Plan vs actual", description: "Did the plan hold, by day, stage, shift and machine; the runs that were not as planned first.", audience: "operations" },
  { href: "/reports/tooling", title: "Tooling", description: "Tools by type, output per tool, output between sharpenings and tool history.", audience: "operations" },
  { href: "/reports/owner#plants", title: "Plants side by side", description: "Every plant's dispatch, order book, on time, stock and late orders (pick All plants).", audience: "operations" },
  { href: "/reports/sales", title: "Sales", description: "Booked and dispatched in ₹ and pcs, order book, on time, late orders and lead time.", audience: "commercial" },
  { href: "/reports/customer-360", title: "Customer 360", description: "Customers ranked by dispatch with on time and trend; tap one for their orders, sizes and quality.", audience: "commercial" },
  { href: "/inventory#movers", title: "Stock overview", description: "Stock value, age and health, with the materials moving fast and not moving.", audience: "inventory" },
  {
    href: "/purchase/scheduler?view=list",
    title: "RM inward calendar: demand and cover",
    description: "Forward RM demand from orders and planned job cards against stock, QC-pending lots and dated arrivals; first shortage per material.",
    audience: "inventory",
  },
  {
    href: "/purchase/reports/vendor-on-time",
    title: "Vendor on-time deliveries",
    description: "Per vendor and month: dated POs due, received on time and in full (OTIF), late, short or still open; gate-made POs counted apart.",
    audience: "inventory",
  },
  { href: "/reports/loss", title: "Suppliers & paper", description: "Per paper mill: QC first pass, rejects, weight short, on time and ₹/kg.", audience: "inventory" },
  { href: "/reports/quality", title: "Quality", description: "Pass rate per check point against target, what fails most, holds and complaints.", audience: "quality" },
  { href: "/reports/dispatch", title: "Dispatch", description: "What we sent, on time against the due date, and what waits at the gate.", audience: "dispatch" },
  // Transport (R3, 29 Nov 2026): Transport › Reports, Excel on each.
  { href: "/transport/reports?report=customer-cost", title: "Transport cost ₹/kg per customer", description: "Each trip's cost shared over its challans by kg: ₹, kg delivered and ₹/kg per customer; running or full cost.", audience: "dispatch" },
  { href: "/transport/reports?report=vehicle-monthly", title: "Monthly cost per vehicle", description: "Fuel, maintenance, spares, trip expenses and incentives against km, ₹/km, kg carried and ₹/kg.", audience: "dispatch" },
  { href: "/transport/reports?report=mileage", title: "Vehicle mileage", description: "Month km ÷ fuel filled, in km/L or km/kg, per vehicle and month.", audience: "dispatch" },
  { href: "/transport/reports?report=km", title: "Km run per vehicle", description: "Trip km, unlogged km between trips, route km and trips over the route.", audience: "dispatch" },
  { href: "/transport/reports?report=driver-benefit", title: "Driver benefit", description: "Incentives, helper pay and food per vehicle, split by driver.", audience: "dispatch" },
  { href: "/transport/reports?report=maintenance-history", title: "Vehicle maintenance history", description: "Services, spare changes and other vehicle costs with their parts.", audience: "dispatch" },
  { href: "/transport/reports?report=tyre-life", title: "Tyre life", description: "Km run per tyre and position, and ₹ per 1,000 km.", audience: "dispatch" },
  { href: "/transport/reports?report=transporter-payable", title: "Transporter payable", description: "Freight per transporter per month, with the LR and bill numbers.", audience: "dispatch" },
]

const AUDIENCE_LABELS: Record<AudienceFilter, string> = {
  all: "All audiences",
  owner: "Owner / exec",
  operations: "Operations",
  commercial: "Commercial",
  inventory: "Inventory",
  quality: "Quality",
  dispatch: "Dispatch & transport",
}

const AUDIENCE_ORDER: Exclude<AudienceFilter, "all">[] = [
  "owner",
  "operations",
  "commercial",
  "inventory",
  "quality",
  "dispatch",
]

export function IntelligenceReportCatalog() {
  const [audience, setAudience] = useState<AudienceFilter>("all")
  const visible = useMemo(
    () => INTELLIGENCE_REPORTS.filter((report) => audience === "all" || report.audience === audience),
    [audience],
  )

  return (
    <section className="space-y-4" data-testid="intelligence-report-catalog">
      <PageHeader
        eyebrow="Finished reports"
        title="Report library"
        description="KPIs live on this page. Each tile opens the canonical report route. Duplicate analytics/report URLs redirect here or to the matching report."
      />
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Report audience">
        {(["all", ...AUDIENCE_ORDER] as AudienceFilter[]).map((value) => (
          <Button
            key={value}
            type="button"
            role="tab"
            aria-selected={audience === value}
            variant={audience === value ? "default" : "outline"}
            className="h-8 rounded-full px-3 text-[12px] font-semibold"
            onClick={() => setAudience(value)}
          >
            {AUDIENCE_LABELS[value]}
          </Button>
        ))}
      </div>
      {AUDIENCE_ORDER.filter((group) => audience === "all" || group === audience).map((group) => {
        const groupReports = visible.filter((report) => report.audience === group)
        if (!groupReports.length) return null
        return (
          <div key={group} className="space-y-3">
            <p className="text-[12px] font-semibold text-muted-foreground">{AUDIENCE_LABELS[group]}</p>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {groupReports.map((report) => (
                <Link key={report.href} href={report.href} className="group">
                  <Card className="h-full rounded-[1.4rem] border-border transition group-hover:border-signal-cyan-line group-hover:shadow-md">
                    <CardHeader className="space-y-2 p-5">
                      <CardTitle className="text-base">{report.title}</CardTitle>
                      <CardDescription className="text-sm leading-6">{report.description}</CardDescription>
                    </CardHeader>
                    <CardContent className="px-5 pb-5 pt-0">
                      <span className="text-[12px] font-semibold text-signal-cyan-ink">Open report</span>
                    </CardContent>
                  </Card>
                </Link>
              ))}
            </div>
          </div>
        )
      })}
    </section>
  )
}

/**
 * All reports (30 Nov 2026, plan section 11): one searchable list of every report this person may open,
 * grouped by area, any of them starred into My shortcuts. It replaces the 17 report links of the old sidebar;
 * the list itself is the sidebar model (lib/nav-model.json), so the sidebar, search and this page agree.
 */
export function AllReportsCatalog() {
  const { reports, isStarred } = useNav()
  const [query, setQuery] = useState("")
  const needle = query.trim().toLowerCase()
  const shown = useMemo(
    () => reports.filter((report) => !needle || [report.name, report.desc, reportAreaLabel(report.area), ...report.tabs.map((tab) => tab.name)].join(" ").toLowerCase().includes(needle)),
    [reports, needle],
  )
  const areas = WORKSPACES.map((workspace) => workspace.key).filter((area) => shown.some((report) => report.area === area))
  const starred = reports.filter((report) => isStarred(report.href))
  return (
    <section className="space-y-5" data-testid="all-reports">
      <PageHeader
        title="All reports"
        description="Every report you may open, grouped by area. Search, or star a report to put it in My shortcuts. Each workspace home also lists its own reports."
      />
      {reports.length ? (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex h-10 w-full max-w-md items-center gap-2 rounded-xl border border-input bg-card px-3 text-[13px] focus-within:ring-2 focus-within:ring-ring">
              <Search size={15} className="shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="sr-only">Search reports</span>
              <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search reports" className="min-w-0 flex-1 border-0 bg-transparent outline-none" data-testid="all-reports:search" />
            </label>
            <p className="text-xs text-muted-foreground">{shown.length} of {reports.length} report{reports.length === 1 ? "" : "s"}{starred.length ? ` · ${starred.length} starred` : ""}</p>
          </div>
          {areas.map((area) => (
            <div key={area} className="space-y-2">
              <h2 className="text-[13px] font-semibold text-muted-foreground">{reportAreaLabel(area)}</h2>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                {shown.filter((report) => report.area === area).map((report) => <ReportCard key={report.key} report={report} />)}
              </div>
            </div>
          ))}
          {!shown.length ? <p className="rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted-foreground">No report matches “{query}”.</p> : null}
        </>
      ) : (
        <p className="rounded-xl border border-dashed border-border p-6 text-center text-sm text-muted-foreground">No reports are open to your role.</p>
      )}
    </section>
  )
}

export function ReportCard({ report }: { report: VisibleReport }) {
  return (
    <div className="flex h-full flex-col gap-2 rounded-xl border border-border bg-card p-4 transition hover:border-signal-cyan-line" data-testid={`report-card:${report.key}`}>
      <div className="flex items-start gap-2">
        <Link href={report.href} className="min-w-0 flex-1 text-[14px] font-semibold hover:text-primary">{report.name}</Link>
        <ShortcutStar href={report.href} label={report.name} className="-mr-1.5 -mt-1.5" />
      </div>
      <p className="text-[13px] leading-5 text-muted-foreground">{report.desc}</p>
      {report.tabs.length ? (
        <div className="mt-auto flex flex-wrap gap-1.5 pt-1">
          {report.tabs.map((tab) => <Link key={tab.href} href={tab.href} className="rounded-full border border-border px-2.5 py-1 text-[12px] text-muted-foreground hover:border-signal-cyan-line hover:text-foreground">{tab.name}</Link>)}
        </div>
      ) : null}
    </div>
  )
}
