"use client"

import Link from "next/link"
import { ArrowRight, Layers, ShieldCheck } from "lucide-react"

import { PageHeader } from "@/components/workspace/page-header"

const workspaceGroups = [
  {
    title: "Master Data",
    icon: Layers,
    eyebrow: "Recovered downstream truth",
    description: "Every dropdown and logic surface used by specifications, sales, planning, and dispatch should be reachable from here.",
    links: [
      { href: "/masters/papers", title: "Paper Master", description: "Maintain GSM, BF, thickness, and paper definitions used in recipe math." },
      { href: "/masters/tube-sizes", title: "Tube Sizes", description: "Restore tube dimensions that seed customer ask, bamboo yield, and manufacturing math." },
      { href: "/masters/mandrels", title: "Mandrels", description: "Manage mandrel setup that drives the manufacturing ID band and winder setup." },
      { href: "/masters/parchments", title: "Parchment Colors", description: "Control parchment families and options used across sales and spec selection." },
      { href: "/masters/adhesives", title: "Adhesives", description: "Keep adhesive chemistry and recipe options aligned with the fixed glue band logic." },
      { href: "/masters/customers", title: "Customers", description: "Customer code, GST, PAN, address, and editable contact rows." },
      { href: "/masters/vendors", title: "Vendors", description: "Actual vendor dropdown used by inward flows, with GST, PAN, address, and contacts." },
      { href: "/masters/contact-directory", title: "Contact Directory", description: "Combined customer and vendor contact lookup from master contact rows." },
      { href: "/masters/packaging", title: "Packaging", description: "Boxes, plastic sheets, fadda, and counts used by packing handoff." },
      { href: "/masters/tools", title: "Tools", description: "Maintain Notch, Blade, Holder, V + Flat, and Punch masters used by spec sheets and job cards." },
      { href: "/masters/transport", title: "Transport", description: "Vehicles (documents, tyres, service interval), drivers, transporters and fuel stations used on the challan and in trips." },
    ],
  },
  {
    title: "Shop-Floor Masters",
    icon: Layers,
    eyebrow: "People · time · reasons",
    description: "The masters that feed honest operational accounting — who's on shift, what days the plant runs, what reasons we use for downtime, scrap, and short-close.",
    links: [
      { href: "/masters/employees", title: "Employees", description: "Operators, supervisors, packers, QC inspectors. Drives per-operator productivity rollups." },
      { href: "/masters/shifts", title: "Shifts", description: "Named work windows per plant. Sets the OEE Availability denominator and night-premium attribution." },
      { href: "/masters/holidays", title: "Plant Calendar", description: "Public holidays, plant shutdowns, maintenance days. OTIF math respects this calendar." },
      { href: "/masters/reason-codes", title: "Reason Codes", description: "Normalized reasons for downtime, scrap, QC reject, short-close, RM issues, returns." },
      { href: "/masters/order-close-reasons", title: "Order close reasons", description: "Reasons for cancelling, short-closing or holding a sales order. Owner and Admin add, rename and deactivate them." },
    ],
  },
  {
    title: "System Setup",
    icon: ShieldCheck,
    eyebrow: "Plant-level governance",
    description: "Keep the global scope, user access, plants, and machine registry reachable in the same workspace instead of hiding them in a separate dead-end.",
    links: [
      { href: "/system/users", title: "Users", description: "Role, plant, and permissions management for the recovered operator model." },
      { href: "/system/plants", title: "Plants", description: "Plant code, name, and activation state that feeds the top scope switcher." },
      { href: "/system/machines", title: "Machines", description: "Machine registry and capacity fields used by the planner and production handoff." },
      { href: "/production/reconciliation/limits", title: "Usage limits", description: "Normal wastage %, allowed gap % and minimum gap per material type, used by Month-end close. QC tolerances live in Quality → Material / Process standards." },
      { href: "/system/scheduler", title: "Background jobs", description: "Health of the daily owner pack and the hourly checks: last run, next run and errors." },
    ],
  },
  {
    title: "Operations",
    icon: ShieldCheck,
    eyebrow: "Floor truth — log it, audit it",
    description: "The places where supervisors record what really happened: short-closes with reasons, downtime events, data-entry lag.",
    links: [
      { href: "/operations/control", title: "Operations Control", description: "Short-close a job card with a reason + carry-forward decision. Log downtime events on machines." },
      { href: "/reports/production?tab=entry-delay", title: "Production report", description: "The read side: output by stage, machine use, operators, stopped work and how late output is entered." },
    ],
  },
]

export default function MasterOverviewPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Foundation Workspace"
        title="Masters & setup"
        description="Use this as the clean switchboard for master truth and system setup. The goal is no dead routes, no hidden setup pages, and no need to bounce back through the sidebar just to move between papers, plants, or machines."
      />

      {workspaceGroups.map((group) => {
        const Icon = group.icon
        return (
          <section key={group.title} className="rounded-xl border border-border bg-card/90 p-6 shadow-premium">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
              <div className="max-w-3xl">
                <div className="inline-flex items-center gap-2 rounded-full border border-border bg-muted px-3 py-1 text-[12px] font-semibold text-muted-foreground">
                  <Icon className="h-3.5 w-3.5" />
                  {group.eyebrow}
                </div>
                <h2 className="mt-4 text-2xl font-semibold tracking-tight text-foreground">{group.title}</h2>
                <p className="mt-2 text-sm leading-6 text-muted-foreground">{group.description}</p>
              </div>
            </div>

            <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {group.links.map((item) => (
                <Link key={item.href} href={item.href} className="rounded-[1.5rem] border border-border bg-muted/70 p-5 transition hover:border-border hover:bg-card">
                  <h3 className="text-lg font-semibold text-foreground">{item.title}</h3>
                  <p className="mt-2 text-sm leading-6 text-muted-foreground">{item.description}</p>
                  <div className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-foreground">
                    Open <ArrowRight className="h-4 w-4" />
                  </div>
                </Link>
              ))}
            </div>
          </section>
        )
      })}
    </div>
  )
}
