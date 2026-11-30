import { redirect } from "next/navigation"

import { reportRedirectTarget } from "@/lib/nav-model"

// 30 Nov 2026 Reports R2: Sales analytics is merged into the Sales report (decision 4). The old address opens
// /reports/sales with the same query (period, plant), per lib/nav-model.json reportRedirects.
export default async function AnalyticsSalesRedirect({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params || {})) {
    if (Array.isArray(value)) value.forEach((entry) => search.append(key, entry))
    else if (value !== undefined) search.set(key, value)
  }
  redirect(reportRedirectTarget("/analytics/sales", null, search.toString()) || "/reports/sales")
}
