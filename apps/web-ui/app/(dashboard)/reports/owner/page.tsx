"use client"

// 30 Nov 2026 Reports R1: the Owner daily pack on the report frame. Owner, Admin and the plant head (decision 3);
// the Owner's first page after signing in (decision 1). Intelligence, the operating dashboard and Plants
// (#plants) open here. The body is components/reports/owner/owner-pack.tsx.
import { ReportBoundary } from "@/components/reports/frame"
import { OwnerPack } from "@/components/reports/owner/owner-pack"
import { RoleGate } from "@/components/workspace/role-gate"

export default function OwnerReportsPage() {
  return (
    <RoleGate allow={["Owner", "Admin", "PlantManager"]}>
      <ReportBoundary>
        <OwnerPack />
      </ReportBoundary>
    </RoleGate>
  )
}
