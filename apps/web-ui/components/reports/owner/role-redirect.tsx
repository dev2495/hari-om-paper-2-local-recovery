"use client"

// 30 Nov 2026 Reports R1: the page of an absorbed report address. Sends the person on to the page that answers
// the same question now (lib/nav-model.json reportRedirects, via reportRedirectTarget): Owner, Admin and the
// plant head to the Owner daily pack, other roles to All reports (decision 3). Period, plant and the other
// query parameters are kept; a #part (#plants) is kept last.
import { useEffect } from "react"
import { useRouter } from "next/navigation"

import { Skeleton } from "@/components/reports/frame"
import { useAuth } from "@/context/AuthContext"
import { reportRedirectTarget } from "@/lib/nav-model"

export function ReportRedirect({ from, fallback = "/workspace/reports" }: { from: string; fallback?: string }) {
  const router = useRouter()
  const { user, activeRole, isLoading } = useAuth()
  useEffect(() => {
    if (isLoading) return
    const roles = new Set([user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[])
    const search = typeof window === "undefined" ? "" : window.location.search
    router.replace(reportRedirectTarget(from, user ? roles : null, search) || fallback)
  }, [activeRole, fallback, from, isLoading, router, user])
  return (
    <div role="status" aria-live="polite" className="space-y-3" data-testid="report-redirect" data-from={from}>
      <p className="text-[13px] text-muted-foreground">Opening the report that answers this now…</p>
      <Skeleton className="h-16 w-full max-w-xl rounded-xl" />
    </div>
  )
}
