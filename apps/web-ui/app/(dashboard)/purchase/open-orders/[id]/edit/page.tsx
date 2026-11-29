"use client"

import { useParams } from "next/navigation"

import { OpenOrderForm } from "@/components/procurement/open-orders/open-order-form"
import { RoleGate } from "@/components/workspace/role-gate"

// Only a draft (new, or returned by the Owner) is edited here; saving sends it to the Owner again.
export default function EditOpenOrderPage() {
  const params = useParams<{ id: string }>()
  return <RoleGate allow={["PlantManager", "Planner", "Store"]}><OpenOrderForm orderId={params.id} /></RoleGate>
}
