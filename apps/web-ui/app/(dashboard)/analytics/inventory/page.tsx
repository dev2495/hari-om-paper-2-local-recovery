// 30 Nov 2026 Reports R4: Inventory intelligence → Stock overview, Fast and slow movers (decision 5). The old address opens the new page, keeping the period and plant.
import { redirect } from "next/navigation"

import { reportRedirectTarget } from "@/lib/nav-model"

type Props = { searchParams?: Promise<Record<string, string | string[] | undefined>> }

export default async function Page({ searchParams }: Props) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries((await searchParams) || {})) {
    if (Array.isArray(value)) value.forEach((item) => query.append(key, item))
    else if (value !== undefined) query.set(key, value)
  }
  redirect(reportRedirectTarget("/analytics/inventory", null, query.toString()) || "/inventory#movers")
}
