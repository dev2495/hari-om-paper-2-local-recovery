"use client"

import Link from "next/link"
import { ArrowRight, CheckCircle2, CircleDashed, Hash, PackageCheck, Rocket, Scale } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import { useOpeningSetupStatus } from "./api"
import { cn } from "@/lib/utils"

/**
 * Prominent top-of-dashboard card shown to Owner & Admin until they explicitly click
 * "Mark 1-time opening setup complete" on the Opening Stock page.
 */
export function OpeningSetupBanner() {
  const { activePlant, user, activeRole } = useAuth()
  const roles = new Set([user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[])
  const isOwnerOrAdmin = roles.has("Owner") || roles.has("Admin")
  const single = Boolean(activePlant && activePlant !== "ALL")
  const query = useOpeningSetupStatus()

  if (!isOwnerOrAdmin) return null
  if (!single) {
    return (
      <section className="rounded-2xl border border-indigo-200/90 bg-gradient-to-r from-indigo-50/90 via-card to-emerald-50/70 p-4 shadow-sm dark:border-indigo-900/60 dark:from-indigo-950/35 dark:to-emerald-950/20">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <Rocket className="h-5 w-5" />
            </span>
            <div>
              <p className="text-xs font-bold uppercase tracking-wider text-indigo-700 dark:text-indigo-300">
                1-Time Go-Live Setup
              </p>
              <h2 className="text-base font-bold text-foreground">Opening Stock &amp; Number Series Setup</h2>
              <p className="text-xs text-muted-foreground">
                Pick a plant from the top switcher to enter 1-time opening stock for Paper Reels, Adhesive Barrels,
                Parchment, Packing, Spares &amp; Tools.
              </p>
            </div>
          </div>
          <Link href="/inventory/opening-stock" className="erp-btn-primary !h-10 text-xs">
            Open Opening Stock Setup
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </section>
    )
  }

  const status = query.data
  if (!status || status.finalized) return null

  const doneCats = status.categories.filter((c) => c.count > 0).length

  return (
    <section
      data-testid="opening-setup-banner"
      className="rounded-2xl border-2 border-indigo-300/80 bg-gradient-to-br from-indigo-50/90 via-card to-emerald-50/70 p-5 shadow-md dark:border-indigo-900/70 dark:from-indigo-950/40 dark:to-emerald-950/25"
    >
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex items-start gap-3.5">
          <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-indigo-600 text-white shadow-sm">
            <Rocket className="h-5 w-5" />
          </span>
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-indigo-600 px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wider text-white">
                1-Time Go-Live Setup
              </span>
              <span className="text-xs font-semibold text-indigo-900/80 dark:text-indigo-200">
                {doneCats} of {status.categories.length} categories started ·{" "}
                {status.preflight.opening_batches_count} batch{status.preflight.opening_batches_count === 1 ? "" : "es"} posted
              </span>
            </div>
            <h2 className="text-lg font-bold tracking-tight text-foreground">
              Enter Opening Stock to Go Live on TubeOS
            </h2>
            <p className="max-w-2xl text-xs leading-relaxed text-muted-foreground">
              Load your existing Paper Reels, Adhesive Barrels (net kg · whole-barrel), Parchment (colour · vendor kg),
              Packing (Box PCS · Plastic/Fadda KG), Spares &amp; Physical Tools in one clean guided workflow.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link href="/system/number-series" className="erp-btn-secondary !h-10 text-xs">
            <Hash className="h-3.5 w-3.5" />
            Number series
          </Link>
          <Link href="/masters/adhesives" className="erp-btn-secondary !h-10 text-xs">
            <Scale className="h-3.5 w-3.5" />
            Empty barrels ({status.preflight.empty_weights_this_month_count})
          </Link>
          <Link href="/inventory/opening-stock" className="erp-btn-primary !h-10 text-xs shadow-sm">
            <PackageCheck className="h-4 w-4" />
            Open 1-Time Opening Stock
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {/* Category completion chips */}
      <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {status.categories.map((cat) => {
          const done = cat.count > 0
          return (
            <Link
              key={cat.key}
              href={`/inventory/opening-stock?cat=${cat.key}`}
              className={cn(
                "flex items-center gap-2 rounded-xl border px-3 py-2 text-xs transition hover:border-primary/50",
                done
                  ? "border-emerald-300/80 bg-emerald-50/70 text-emerald-950 dark:border-emerald-900/60 dark:bg-emerald-950/30 dark:text-emerald-100"
                  : "border-border bg-background/80 text-muted-foreground",
              )}
            >
              {done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
              ) : (
                <CircleDashed className="h-4 w-4 shrink-0 text-muted-foreground/70" />
              )}
              <div className="min-w-0">
                <p className="truncate font-semibold text-foreground">{cat.label}</p>
                <p className="truncate text-[11px]">
                  {done ? `${cat.count} posted` : `${cat.items} master items`}
                </p>
              </div>
            </Link>
          )
        })}
      </div>
    </section>
  )
}
