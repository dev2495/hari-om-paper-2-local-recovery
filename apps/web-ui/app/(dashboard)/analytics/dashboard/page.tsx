"use client"

// 30 Nov 2026 Reports R1: Operating dashboard (/analytics/dashboard) is absorbed (plan section 11). This address opens the page that
// answers the same question now, per lib/nav-model.json reportRedirects (period and plant kept).
import { ReportRedirect } from "@/components/reports/owner/role-redirect"

export default function AbsorbedReportPage() {
  return <ReportRedirect from="/analytics/dashboard" />
}
