"use client"

// 30 Nov 2026 Reports R0: the one period hook of every report page. The period lives in the address
// (?period=this-month, or ?period=custom&from=2026-11-01&to=2026-11-30) so a link or a bookmark opens the
// same view; other query parameters (tab, customer, plant) are kept when it changes.
//
// The page that calls it must sit inside <Suspense> (Next needs that for useSearchParams); <ReportPage> does
// not add one, use <ReportBoundary> from components/reports/frame.
import { useCallback, useMemo } from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import { rangeWords, todayIst } from "@/components/reports/frame/format"
import { DEFAULT_PRESET, granularityFor, resolvePeriod, type PeriodPreset, type ResolvedPeriod } from "@/components/reports/frame/period"

export type ReportPeriod = ResolvedPeriod & {
  /** "1–30 Nov 2026". */
  label: string
  /** "1–31 Oct 2026". */
  compareRangeLabel: string
  /** Bars per day / week / month for this length. */
  granularity: "day" | "week" | "month"
  /** Query for the analytics reports: {start_date, end_date, granularity}. */
  params: { start_date: string; end_date: string; granularity: "day" | "week" | "month" }
  /** Today in IST ("2026-11-30"), for "Now" figures and the Today strip. */
  today: string
  setPeriod: (preset: PeriodPreset, range?: { from: string; to: string }) => void
}

export function useReportPeriod(options?: { defaultPreset?: PeriodPreset }): ReportPeriod {
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const defaultPreset = options?.defaultPreset || DEFAULT_PRESET
  const period = search?.get("period") || null
  const from = search?.get("from") || null
  const to = search?.get("to") || null
  const today = todayIst()

  const resolved = useMemo(() => resolvePeriod({ period, from, to }, defaultPreset, today), [period, from, to, defaultPreset, today])

  const setPeriod = useCallback(
    (preset: PeriodPreset, range?: { from: string; to: string }) => {
      const next = new URLSearchParams(search?.toString() || "")
      next.delete("from")
      next.delete("to")
      if (preset === "custom" && range) {
        next.set("period", "custom")
        next.set("from", range.from)
        next.set("to", range.to)
      } else if (preset === defaultPreset) {
        next.delete("period")
      } else {
        next.set("period", preset)
      }
      const query = next.toString()
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false })
    },
    [search, router, pathname, defaultPreset],
  )

  return useMemo(() => {
    const granularity = granularityFor(resolved.from, resolved.to)
    return {
      ...resolved,
      label: rangeWords(resolved.from, resolved.to),
      compareRangeLabel: rangeWords(resolved.compareFrom, resolved.compareTo),
      granularity,
      params: { start_date: resolved.from, end_date: resolved.to, granularity },
      today,
      setPeriod,
    }
  }, [resolved, today, setPeriod])
}

/** The period part of a link to another report, so the next page opens on the same dates (always explicit:
 *  the next page may have another default). */
export function periodQuery(period: Pick<ReportPeriod, "preset" | "from" | "to">): string {
  if (period.preset === "custom") return `period=custom&from=${period.from}&to=${period.to}`
  return `period=${period.preset}`
}
