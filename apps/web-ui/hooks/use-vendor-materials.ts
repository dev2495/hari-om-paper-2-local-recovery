"use client"

import { useMemo } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { useAuth } from "@/context/AuthContext"
import { vendorMaterialsApi, type LinkMaterialInput, type VendorMaterialFacts, type VendorMaterialRow } from "@/lib/api-vendor-materials"

const ROOT = "vendor-materials"

/** Decision 4 (30 Nov 2026): "Show all materials" and the link prompt are for these roles. */
export const LINK_MATERIAL_ROLES = ["Owner", "Admin", "Store", "Planner", "PlantManager"] as const

export function useCanLinkMaterials(): boolean {
  const { user, activeRole } = useAuth()
  const roles = [user?.role, activeRole, ...((user as any)?.roles || [])].map((role) => String(role || ""))
  return roles.some((role) => (LINK_MATERIAL_ROLES as readonly string[]).includes(role))
}

export function useVendorMaterials(vendorId?: string | null) {
  const { activePlant } = useAuth()
  return useQuery({
    queryKey: [ROOT, activePlant, vendorId],
    enabled: Boolean(vendorId) && Boolean(activePlant),
    staleTime: 60_000,
    queryFn: () => vendorMaterialsApi.list(String(vendorId)),
  })
}

function useRefresh() {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: [ROOT] })
}

export function useLinkVendorMaterials() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ vendorId, items, source = "HAND" }: { vendorId: string; items: LinkMaterialInput[]; source?: "HAND" | "PROMPT" }) =>
      vendorMaterialsApi.link(vendorId, items, source),
    onSuccess: refresh,
  })
}

export function useUnlinkVendorMaterial() {
  const refresh = useRefresh()
  return useMutation({ mutationFn: ({ vendorId, linkId }: { vendorId: string; linkId: string }) => vendorMaterialsApi.unlink(vendorId, linkId), onSuccess: refresh })
}

export function useRenameVendorMaterial() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ vendorId, linkId, name }: { vendorId: string; linkId: string; name: string }) => vendorMaterialsApi.rename(vendorId, linkId, name),
    onSuccess: refresh,
  })
}

/** A stock item as the inventory service lists it (only the fields used here). */
export type StockItem = { id: string; item_code: string; name: string; type?: string; uom?: string; material_group?: string | null; qc_nominals?: Record<string, unknown> | null; active?: string; is_active?: boolean }

export function linkInput(item: StockItem): LinkMaterialInput {
  return { item_code: item.item_code, item_id: String(item.id), item_name: item.name, material_type: String(item.type || "") || undefined }
}

/**
 * What a form needs to narrow its material list to the picked vendor: which items are linked, the last rate of
 * each item from this vendor, whether the vendor has links at all, and whether this login may show all / link.
 */
export function useVendorMaterialScope(vendorId?: string | null) {
  const query = useVendorMaterials(vendorId)
  const canLink = useCanLinkMaterials()
  const link = useLinkVendorMaterials()
  return useMemo(() => {
    const rows: VendorMaterialRow[] = query.data?.items || []
    const linkedIds = new Set(rows.map((row) => String(row.item_id || "")).filter(Boolean))
    const linkedCodes = new Set(rows.map((row) => String(row.item_code || "").toUpperCase()))
    const facts = new Map<string, VendorMaterialFacts>()
    for (const row of [...(query.data?.received_not_linked || []), ...rows]) {
      if (row.item_id) facts.set(String(row.item_id), row)
    }
    const isLinked = (item?: StockItem | null) => Boolean(item && (linkedIds.has(String(item.id)) || linkedCodes.has(String(item.item_code || "").toUpperCase())))
    return {
      vendorId: vendorId || "",
      ready: Boolean(vendorId) && query.isSuccess,
      loading: Boolean(vendorId) && query.isLoading,
      failed: Boolean(vendorId) && query.isError,
      hasLinks: rows.length > 0,
      count: rows.length,
      isLinked,
      factsFor: (itemId?: string | null) => (itemId ? facts.get(String(itemId)) : undefined),
      canLink,
      linking: link.isPending,
      linkItem: (item: StockItem) => link.mutateAsync({ vendorId: String(vendorId), items: [linkInput(item)], source: "PROMPT" }),
    }
  }, [query.data, query.isSuccess, query.isLoading, query.isError, vendorId, canLink, link])
}

export type VendorMaterialScope = ReturnType<typeof useVendorMaterialScope>

/** The material families of the vendor page filter (plan section 3). */
export const MATERIAL_FAMILIES = ["Paper", "Parchment", "Adhesive", "Packaging", "Other"] as const
export type MaterialFamily = (typeof MATERIAL_FAMILIES)[number]

export function materialFamily(type?: string | null): MaterialFamily {
  switch (String(type || "").toUpperCase()) {
    case "RAW_PAPER": return "Paper"
    case "PARCHMENT": return "Parchment"
    case "ADHESIVE": return "Adhesive"
    case "PACKAGING": return "Packaging"
    default: return "Other"
  }
}

/** Bought materials only: never finished goods or WIP, never switched off. */
export function buyableItems(data: unknown): StockItem[] {
  const list = Array.isArray(data) ? (data as StockItem[]) : []
  return list.filter((item) => !["FINISHED_GOOD", "WIP"].includes(String(item.type || "").toUpperCase()) && String(item.active ?? "true") !== "false" && item.is_active !== false)
}

/** The grade's GSM number from the paper master ("230"), or "". */
export function itemGsm(item?: StockItem | null): string {
  const raw = (item?.qc_nominals as any)?.gsm
  const number = Number(raw)
  if (!raw && raw !== 0) return ""
  return Number.isFinite(number) && number > 0 ? String(Math.round(number * 10) / 10) : ""
}

/** "KRAFT-230-100BF · 230 GSM", or "ADH-TL4 · TL4 adhesive" when it is not paper. */
export function materialLabel(item: StockItem): string {
  const gsm = materialFamily(item.type) === "Paper" ? itemGsm(item) : ""
  if (gsm) return `${item.item_code} · ${gsm} GSM`
  return item.name && item.name !== item.item_code ? `${item.item_code} · ${item.name}` : item.item_code
}

/** Paper grades for "Add a whole grade": the paper master's variety and GSM, with every material of it. */
export function paperGrades(items: StockItem[]): Array<{ key: string; label: string; items: StockItem[] }> {
  const grades = new Map<string, { key: string; label: string; items: StockItem[] }>()
  for (const item of items) {
    if (materialFamily(item.type) !== "Paper") continue
    const gsm = itemGsm(item)
    const variety = String(item.material_group || "").replace(/\s+\d+(\.\d+)?\s*(GSM)?$/i, "").trim() || "Paper"
    if (!gsm && !item.material_group) continue
    const key = `${variety.toUpperCase()}|${gsm}`
    const label = gsm ? `${variety} ${gsm} GSM` : variety
    const grade = grades.get(key) || { key, label, items: [] }
    grade.items.push(item)
    grades.set(key, grade)
  }
  return [...grades.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }))
}
