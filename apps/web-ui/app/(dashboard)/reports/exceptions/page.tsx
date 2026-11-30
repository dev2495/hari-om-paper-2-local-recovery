"use client"

// 30 Nov 2026 Reports R1: Exceptions, one page on the report frame (/analytics/exceptions opens here too).
import { ReportBoundary } from "@/components/reports/frame"
import { ExceptionsReport } from "@/components/reports/owner/exceptions-report"
import { RoleGate } from "@/components/workspace/role-gate"

export default function ExceptionReportsPage() {
  return (
    <RoleGate allow={["PlantManager", "Planner", "Store", "Dispatch", "Sales", "QC"]}>
      <ReportBoundary>
        <ExceptionsReport />
      </ReportBoundary>
    </RoleGate>
  )
}
