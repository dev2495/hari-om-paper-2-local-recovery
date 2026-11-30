import { redirect } from "next/navigation"

import { reportRedirectTarget } from "@/lib/nav-model"

// 30 Nov 2026 Reports R3 (Floor): Planning performance is part of Plan vs actual now (decision 4). The old
// address opens Plan vs actual, keeping the period and plant in the address.
type Search = Promise<Record<string, string | string[] | undefined>>

export default async function PlanningPerformanceRedirect({ searchParams }: { searchParams: Search }) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(await searchParams)) {
    for (const item of Array.isArray(value) ? value : value === undefined ? [] : [value]) params.append(key, item)
  }
  redirect(reportRedirectTarget("/reports/planning", null, params.toString()) || "/reports/plan-vs-actual")
}
