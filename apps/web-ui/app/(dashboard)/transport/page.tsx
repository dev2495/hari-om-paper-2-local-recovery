"use client"

import { useEffect } from "react"
import { useRouter } from "next/navigation"

// /transport opens the transport desk (Trips).
export default function TransportIndex() {
  const router = useRouter()
  useEffect(() => { router.replace("/transport/trips") }, [router])
  return <div className="p-6 text-muted-foreground">Opening trips…</div>
}
