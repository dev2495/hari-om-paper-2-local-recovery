"use client"

// 30 Nov 2026 Reports R0: the page frame of every report. Plain header (breadcrumb, title, one line of what
// the page answers; no coloured hero box), the period picker and Excel / Print on the right, then the period
// line ("Nov = 1–30 Nov 2026, compared with Oct · Now = as it stands at 18:42 · Updated 18:42 ↻"). In print:
// no navigation, no buttons, the plant, period and time printed at the top.
import { Suspense, type ReactNode } from "react"
import Link from "next/link"
import { FileSpreadsheet, Printer, RotateCw } from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import type { ReportPeriod } from "@/hooks/use-report-period"
import { usePlants } from "@/hooks/use-system"
import { displayPlantScope } from "@/lib/plant-scope"
import { cn } from "@/lib/utils"

import { dateWords, timeIst } from "./format"
import { Skeleton } from "./motion"
import { PeriodPicker } from "./period-picker"
import type { PeriodPreset } from "./period"
import { ScopeTag } from "./scope-tag"

export type Crumb = { label: string; href?: string }

/** The plant the report is for: its name, and whether All plants is picked. */
export function useReportPlant(): { plantId: string | null; plantName: string; allPlants: boolean; plantNameOf: (id: string) => string } {
  const { activePlant } = useAuth()
  const plants = usePlants()
  const plantNameOf = (id: string) =>
    (plants.data || []).find((plant: any) => String(plant.id).toLowerCase() === String(id).toLowerCase())?.name || displayPlantScope(id, "Plant")
  const allPlants = String(activePlant || "").toUpperCase() === "ALL"
  return { plantId: allPlants ? null : activePlant || null, plantName: allPlants ? "All plants" : activePlant ? plantNameOf(activePlant) : "", allPlants, plantNameOf }
}

/** The Suspense boundary a report page needs around anything that reads the address (useReportPeriod). */
export function ReportBoundary({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="space-y-3" role="status" aria-label="Loading the report">
          <Skeleton className="h-16 w-full max-w-xl rounded-xl" />
          <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">{Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-[104px] rounded-xl" />)}</div>
          <Skeleton className="h-64 w-full rounded-xl" />
        </div>
      }
    >
      {children}
    </Suspense>
  )
}

function ToolButton({ onClick, label, icon, disabled, title }: { onClick: () => void; label: string; icon: ReactNode; disabled?: boolean; title?: string }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} title={title} className="erp-btn-secondary inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] font-semibold max-sm:min-h-11">
      {icon}
      {label}
    </button>
  )
}

export function ReportPage({
  title,
  purpose,
  breadcrumb = [{ label: "Reports", href: "/workspace/reports" }],
  plant,
  period,
  periodPresets,
  calculatedAt,
  onRefresh,
  refreshing,
  onExcel,
  excelBusy,
  onPrint,
  actions,
  hasNowFigures = true,
  compare = true,
  testId,
  className,
  children,
}: {
  title: string
  /** One line: what the page answers ("What we booked, what we sent, and what is late."). */
  purpose: string
  /** The crumbs before the title (the title is added last). */
  breadcrumb?: Crumb[]
  /** Plant words for the crumb and print ("Plant A", "All plants"); useReportPlant().plantName. */
  plant?: string
  /** The page's period (useReportPeriod()). Leave out for a page with no period (right-now figures only). */
  period?: ReportPeriod
  periodPresets?: PeriodPreset[]
  /** Server meta.calculated_at. */
  calculatedAt?: string | null
  onRefresh?: () => void
  refreshing?: boolean
  /** Excel of the table on screen (exportReportExcel). Leave out: no Excel button. */
  onExcel?: () => void
  excelBusy?: boolean
  /** Print (default: the browser's print of this page, A4). Pass false-y with `actions` to replace it. */
  onPrint?: (() => void) | null
  /** More buttons (PDF, Email pack) after Excel and Print. */
  actions?: ReactNode
  /** Say what "Now" means on the period line (default on). */
  hasNowFigures?: boolean
  /** The page's figures are compared with the period before (default on). Off: the period line does not say "compared with …". */
  compare?: boolean
  testId?: string
  className?: string
  children: ReactNode
}) {
  const updated = calculatedAt ? timeIst(calculatedAt) : ""
  const print = onPrint === null ? null : onPrint || (() => window.print())
  return (
    <div className={cn("rf-page space-y-3.5", className)} data-testid={testId}>
      <p className="rf-print-only text-[11px] text-muted-foreground">
        Hari Om ERP · {title}
        {plant ? ` · ${plant}` : ""}
        {period ? ` · ${period.label}` : ""}
        {calculatedAt ? ` · figures of ${dateWords(calculatedAt)}, ${updated} IST` : ""}
      </p>
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-[1_1_420px]">
          <nav aria-label="Breadcrumb" className="rf-print-hide text-[12px] text-muted-foreground">
            {breadcrumb.map((crumb, index) => (
              <span key={`${crumb.label}-${index}`}>
                {crumb.href ? <Link href={crumb.href} className="hover:text-foreground hover:underline">{crumb.label}</Link> : crumb.label}
                {" › "}
              </span>
            ))}
            <b className="font-semibold text-foreground">{title}</b>
            {plant ? ` · ${plant}` : ""}
          </nav>
          <h1 className="text-[23px] font-semibold tracking-tight">{title}</h1>
          <p className="max-w-[680px] text-[13px] text-muted-foreground max-sm:line-clamp-2">{purpose}</p>
        </div>
        <div className="rf-print-hide ml-auto flex max-w-full flex-wrap items-center justify-end gap-2">
          {period ? <PeriodPicker period={period} presets={periodPresets} /> : null}
          {onExcel ? <ToolButton onClick={onExcel} disabled={excelBusy} label={excelBusy ? "Making…" : "Excel"} icon={<FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />} title="Excel of the tables on this page, for this period and plant" /> : null}
          {print ? <ToolButton onClick={print} label="Print" icon={<Printer className="h-3.5 w-3.5" aria-hidden="true" />} title="Print this page on A4" /> : null}
          {actions}
        </div>
      </header>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12.5px] text-muted-foreground">
        {period ? (
          <span>
            <ScopeTag scope="period" label={period.tag} className="mr-1.5 align-[1px]" />= period: <b className="font-semibold text-foreground">{period.label}</b>{compare ? `, compared with ${period.compareRangeLabel}` : ""}
          </span>
        ) : null}
        {hasNowFigures ? (
          <span>
            <ScopeTag scope="now" className="mr-1.5 align-[1px]" />= as it stands{updated ? ` at ${updated}` : " now"}
          </span>
        ) : null}
        <span className="rf-print-hide ml-auto inline-flex items-center gap-2">
          {refreshing ? <span className="animate-pulse">{updated ? "Updating…" : "Loading…"}</span> : updated ? <span>Updated {updated}</span> : null}
          {onRefresh ? (
            <button type="button" onClick={onRefresh} disabled={refreshing} aria-label="Refresh the figures" className="erp-btn-secondary inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 text-[12.5px] max-sm:min-h-11">
              <RotateCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} aria-hidden="true" />
              Refresh
            </button>
          ) : null}
        </span>
      </div>
      {children}
    </div>
  )
}
