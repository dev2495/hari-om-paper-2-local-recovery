"use client"

import { OpenOrderForm } from "@/components/procurement/open-orders/open-order-form"
import { RoleGate } from "@/components/workspace/role-gate"

// Raising an open PO is for the Store, Planner, plant head and Owner (Admin passes); the Owner approves it.
export default function NewOpenOrderPage() {
  return <RoleGate allow={["PlantManager", "Planner", "Store"]}><OpenOrderForm /></RoleGate>
}
