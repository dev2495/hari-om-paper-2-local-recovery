"use client"
import { QRCodeSVG } from "qrcode.react"

import { PlantReelLabel, usePlantLabelContext } from "@/components/inventory/plant-reel-label"
import { isPlantReelFacts } from "@/lib/reel-label"
import { buildScanUrl } from "@/lib/app-url"
import { unitWord } from "@/lib/stock-format"

/** "Reel", "Coil" or "Batch": the physical form in words, never the REEL code. */
const formWord = (value?: string | null) => { const text = String(value || "Batch").toLowerCase(); return text.charAt(0).toUpperCase() + text.slice(1) }

// Each QR is a /scan link around the lot's saved identity (client 2026-10-27): the phone camera opens the
// issue desk or incoming QC by role; in-app scan boxes read it and the older plain labels alike.

const indianDate = (value?: string | null) => {
  const date = value ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value) : null
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : value || ""
}

/** Reel / coil label (owner decision 6, 1 Nov 2026): exactly the plant's own layout plus the QR. */
function ReelLabelCard({ lot, heading, mill }: { lot: any; heading: string; mill: string }) {
  const label = lot.label || {}
  return <PlantReelLabel facts={label.facts} qrValue={label.qr_value || lot.at_no} heading={heading} mill={mill} />
}

/** Coils in a parchment lot (client 4 Dec 2026): one label per coil, all with the lot's QR. */
export const coilCountOf = (lot: any) => {
  const value = Number(lot?.coil_count ?? lot?.label?.coil_count ?? lot?.label?.metadata?.coil_count ?? 0)
  return lot?.entity_type === "BATCH" && Number.isFinite(value) && value > 1 ? Math.min(Math.floor(value), 500) : 0
}

/** Labels a set of lots prints: one per reel / coil / barrel, and one per coil of a parchment lot. */
export const labelCountOf = (lots: any[]) => lots.reduce((sum, lot) => sum + (coilCountOf(lot) || 1), 0)

export function LotLabels({ lots }: { lots: any[] }) {
  const context = usePlantLabelContext()
  const cards = lots.flatMap((lot) => { const total = coilCountOf(lot); return total ? Array.from({ length: total }, (_, i) => ({ ...lot, _coil: i + 1, _coils: total, _key: `${lot.id}-${i + 1}` })) : [{ ...lot, _key: lot.id }] })
  return <div className="label-print-grid grid gap-4 md:grid-cols-2 xl:grid-cols-3" data-testid="grn-lot-labels">{cards.map((lot) => {
    if (lot.entity_type !== "BATCH" && isPlantReelFacts(lot.label?.facts)) {
      return <ReelLabelCard key={lot._key} lot={lot} heading={context.heading} mill={context.millOf(lot.label.facts)} />
    }
    const isBarrel = Boolean(lot.is_barrel || lot.label?.is_barrel || String(lot.label?.item_type || "").toUpperCase() === "ADHESIVE")
    const containerLabel = lot.container_label || lot.label?.container_label || lot.label?.metadata?.container_label
    const barrelIndex = lot.barrel_index ?? lot.label?.barrel_index ?? lot.label?.metadata?.barrel_index
    const barrelCount = lot.barrel_count ?? lot.label?.barrel_count ?? lot.label?.metadata?.barrel_count
    return (
      <article key={lot._key} className="break-inside-avoid rounded-lg border border-border bg-card p-4 text-foreground">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-widest">
              {context.heading || "AMIGO"} · {isBarrel ? "ADHESIVE BARREL · WHOLE ISSUE ONLY" : "MATERIAL LOT"}
            </p>
            <p className="mt-1.5 break-all font-mono text-lg font-extrabold tracking-tight">{lot.at_no || lot.label?.amigo_no}</p>
            <p className="mt-1 text-xs font-medium">{lot.label?.item_code} · {lot.label?.item_name}</p>
            {lot._coil ? <p data-testid="lot-label-coil" className="mt-1 text-xs font-bold">Coil {lot._coil} of {lot._coils}</p> : null}
            {isBarrel && (containerLabel || barrelCount) ? (
              <p className="mt-1 text-xs text-muted-foreground">
                {containerLabel || "Barrel"}{barrelIndex && barrelCount ? ` · Barrel ${barrelIndex} of ${barrelCount}` : ""}
              </p>
            ) : null}
          </div>
          {lot.label?.qr_value || lot.at_no ? <QRCodeSVG value={buildScanUrl(lot.label?.qr_value || lot.at_no)} size={112} level="M" className="shrink-0" /> : null}
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
          <p>Vendor <strong>{lot.label?.supplier_name || lot.source_reel_no || lot.label?.batch_no || "—"}</strong></p>
          <p>{isBarrel ? "Billed net" : formWord(lot.physical_form)} · <strong>{Number(lot.quantity ?? lot.net_weight_kg).toLocaleString("en-IN")} {unitWord(lot.uom || "KG")}</strong></p>
          {lot.entity_type !== "BATCH" ? <p>Width <strong>{lot.width_mm || lot.label?.width_mm || lot.label?.metadata?.width_mm} mm</strong></p> : null}
          <p>{indianDate(lot.label?.inward_date)}</p>
          <p className="col-span-2">PO <strong>{lot.label?.po_no || "Manual receipt"}</strong>{lot.label?.grn_no ? <> · Inward <strong>{lot.label.grn_no}</strong></> : null}</p>
        </div>
      </article>
    )
  })}</div>
}
