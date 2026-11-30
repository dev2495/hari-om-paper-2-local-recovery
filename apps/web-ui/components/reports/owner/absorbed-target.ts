// 30 Nov 2026 Reports R1: where an absorbed report address goes when the answer does not depend on the role
// (server side, so the address answers a real redirect: 307 in production). Role-dependent ones (Intelligence,
// the operating dashboard, Plants) go through <ReportRedirect> instead, which knows the person's roles.
import { reportRedirectTarget } from "@/lib/nav-model"

export type SearchParamsInput = Record<string, string | string[] | undefined>

/** The target for these query parameters (kept), with `override` set last (e.g. the tab to open). */
export function absorbedTarget(from: string, input: SearchParamsInput, override?: Record<string, string>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(input || {})) {
    for (const one of Array.isArray(value) ? value : value === undefined ? [] : [value]) search.append(key, one)
  }
  const target = reportRedirectTarget(from, null, search.toString()) || "/workspace/reports"
  if (!override) return target
  const [beforeHash, hash = ""] = target.split("#")
  const [path, query = ""] = beforeHash.split("?")
  const params = new URLSearchParams(query)
  for (const [key, value] of Object.entries(override)) params.set(key, value)
  const text = params.toString()
  return `${path}${text ? `?${text}` : ""}${hash ? `#${hash}` : ""}`
}
