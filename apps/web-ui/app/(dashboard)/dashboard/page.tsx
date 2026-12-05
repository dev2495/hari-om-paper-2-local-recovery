"use client"

import { useEffect } from "react"
import { useRouter } from "next/navigation"

import { RoleLanding } from "@/components/workspace/role-landing"
import { useAuth } from "@/context/AuthContext"
import { landingPathForRole, resolveLandingRole } from "@/lib/workspace"

export default function DashboardPage() {
  const router = useRouter()
  const { user, activeRole } = useAuth()
  const landingRole = resolveLandingRole(activeRole ? [activeRole] : user?.roles || (user?.role ? [user.role] : []))

  useEffect(() => {
    // 30 Nov 2026 Reports R1 (decision 1): the Owner signs in to the Owner daily pack; "My desk" (/dashboard)
    // still opens the Owner's desk (approvals, inbox, the pack's KPIs).
    if (landingRole === "Owner") router.replace("/landing/owner")
    else if (landingRole === "Admin" || landingRole === "QC" || landingRole === "Watchman") {
      router.replace(landingPathForRole(landingRole))
    }
  }, [landingRole, router])

  // 5 Dec 2026: roles that move on to their own landing do not draw (and load) this desk first.
  if (landingRole === "Owner" || landingRole === "Admin" || landingRole === "QC" || landingRole === "Watchman") return null
  return <RoleLanding landingRole={landingRole} />
}
