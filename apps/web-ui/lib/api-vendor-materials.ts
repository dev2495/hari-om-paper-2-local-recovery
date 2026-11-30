/**
 * Materials a vendor supplies (30 Nov 2026, plan section 3; decision 4) and the GRN print (section 4).
 *
 * Links live in the masters service; the BFF adds the last rate and last received date from the vendor's GRN
 * lines ("Last: ₹46.50/kg on 12 Nov · GRN P/26/011"). Everything goes through the BFF.
 */
import { api } from "@/lib/api"

export type VendorMaterialLink = {
  id: string
  supplier_id: string
  item_code: string
  item_id?: string | null
  item_name?: string | null
  material_type?: string | null
  /** The vendor's own name for it, e.g. "KRAFT 230 NS". */
  vendor_item_name?: string | null
  /** HAND (Masters › Vendors), HISTORY (day-one seed) or PROMPT ("Link and use" on a form). */
  source: "HAND" | "HISTORY" | "PROMPT" | string
  added_by?: string | null
  added_at?: string | null
}

/** What the vendor's GRN lines say about one material (read only). */
export type VendorMaterialFacts = {
  item_id?: string | null
  item_code?: string | null
  item_name?: string | null
  uom?: string | null
  last_rate?: number | null
  last_rate_date?: string | null
  last_rate_grn_no?: string | null
  last_received_date?: string | null
  last_received_grn_no?: string | null
  receipts?: number | null
}

export type VendorMaterialRow = VendorMaterialLink & VendorMaterialFacts

export type VendorMaterials = {
  supplier_id: string
  items: VendorMaterialRow[]
  count: number
  /** Materials received from this vendor that are not linked yet (offered on the vendor page). */
  received_not_linked: VendorMaterialFacts[]
  /** False when the GRN lines could not be read; the links still show, without last rates. */
  facts_loaded: boolean
}

export type LinkMaterialInput = { item_code: string; item_id?: string; item_name?: string; material_type?: string; vendor_item_name?: string }

export type GrnPrintMode = "GRN" | "GRN_LABELS"

export type GrnPrintRow = {
  id: string
  mode: GrnPrintMode
  mode_label: string
  printed_by: string
  printed_by_name: string
  printed_at: string | null
  grn_count: number
  with_other_grns: number
}

export const vendorMaterialsApi = {
  list: (vendorId: string) => api.get<VendorMaterials>(`/api/master/vendors/${vendorId}/materials`).then((response) => response.data),
  link: (vendorId: string, items: LinkMaterialInput[], source: "HAND" | "PROMPT" = "HAND") =>
    api.post(`/api/master/vendors/${vendorId}/materials`, { items, source }).then((response) => response.data),
  rename: (vendorId: string, linkId: string, vendorItemName: string) =>
    api.patch(`/api/master/vendors/${vendorId}/materials/${linkId}`, { vendor_item_name: vendorItemName.trim() || null }).then((response) => response.data),
  unlink: (vendorId: string, linkId: string) => api.delete(`/api/master/vendors/${vendorId}/materials/${linkId}`).then((response) => response.data),
}

export const grnPrintApi = {
  /** One GRN as a PDF blob (each print is logged on the GRN). */
  one: (receiptId: string, mode: GrnPrintMode, reason?: { code?: string; note?: string }) =>
    api.get(`/api/purchase/v2/receipts/${receiptId}/pdf`, {
      params: { mode, ...(reason?.code ? { reprint_reason_code: reason.code, reprint_reason_note: reason.note?.trim() || undefined } : {}) },
      responseType: "blob", timeout: 90000,
    }).then((response) => response.data as Blob),
  /** Ticked GRNs in one PDF, one GRN per page. */
  selected: (receiptIds: string[], mode: GrnPrintMode = "GRN") =>
    api.get("/api/purchase/v2/grn-print/pdf", { params: { ids: receiptIds.join(","), mode }, responseType: "blob", timeout: 120000 })
      .then((response) => response.data as Blob),
  history: (receiptId: string) => api.get<{ items: GrnPrintRow[]; count: number }>(`/api/purchase/v2/receipts/${receiptId}/prints`).then((response) => response.data),
}

/** The server's words from a failed blob request (a JSON error comes back as a Blob). */
export async function blobErrorText(error: any): Promise<string> {
  const data = error?.response?.data
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text())
      const detail = parsed?.detail
      if (typeof detail === "string") return detail
      if (detail && typeof detail === "object") return String(detail.message || detail.detail || "The print failed")
    } catch {
      return "The print failed. Try again."
    }
  }
  const detail = data?.detail
  return typeof detail === "string" ? detail : error?.message || "The print failed. Try again."
}
