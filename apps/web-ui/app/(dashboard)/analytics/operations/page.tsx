import { redirect } from "next/navigation"

import { absorbedTarget, type SearchParamsInput } from "@/components/reports/owner/absorbed-target"

// 30 Nov 2026 Reports R1: Operations (/analytics/operations) is absorbed into the Production report, machines tab (plan section 11). Same for every
// role, so a server redirect; the period, plant and other query parameters are kept.
export default async function AbsorbedReportPage({ searchParams }: { searchParams: Promise<SearchParamsInput> }) {
  redirect(absorbedTarget("/analytics/operations", await searchParams, { tab: "machines" }))
}
