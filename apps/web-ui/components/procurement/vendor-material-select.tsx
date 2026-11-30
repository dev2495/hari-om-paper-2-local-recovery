"use client"

/**
 * The material list of a PO, an open PO or a manual GRN, narrowed to the picked vendor (30 Nov 2026, plan
 * section 3; decision 4).
 *
 * - The vendor's linked materials first ("AKSHAT PAPERS supplies · 12"), and at the bottom "Show all materials
 *   (348)" for Owner, Admin, Store, Planner and Plant head.
 * - Picking a material the vendor is not linked to asks "Link Kraft 230 to AKSHAT PAPERS?" with Link and use
 *   (the default) or Use once.
 * - A line whose material the vendor does not supply (the vendor was changed after) turns amber and is kept.
 * - A vendor with no links shows every material with an amber hint.
 * - Under the rate: "Last: ₹46.50/kg on 12 Nov · GRN P/26/011" from this vendor's received GRN lines.
 */
import Link from "next/link"
import { useState } from "react"
import { AlertTriangle, Link2 } from "lucide-react"

import { Modal } from "@/components/master/master-cockpit"
import { shortDate } from "@/components/procurement/rm-calendar/format"
import { materialLabel, type StockItem, type VendorMaterialScope } from "@/hooks/use-vendor-materials"
import { cn } from "@/lib/utils"

const SHOW_ALL = "__show_all_materials__"

type Props = {
  scope: VendorMaterialScope
  /** Every material this form may offer (already without finished goods). */
  items: StockItem[]
  vendorName?: string | null
  value: string
  onChange: (itemId: string, item: StockItem | undefined) => void
  className?: string
  ariaLabel: string
  placeholder: string
  disabled?: boolean
  required?: boolean
  optionLabel?: (item: StockItem) => string
  testId?: string
}

/** The vendor's name as the list heading uses it: "AKSHAT PAPERS LTD." -> "AKSHAT PAPERS LTD.". */
const vendorWord = (name?: string | null) => String(name || "this vendor").trim()

export function VendorMaterialSelect({ scope, items, vendorName, value, onChange, className, ariaLabel, placeholder, disabled, required, optionLabel = materialLabel, testId }: Props) {
  const [showAll, setShowAll] = useState(false)
  const [asking, setAsking] = useState<StockItem | null>(null)
  const [error, setError] = useState("")
  const narrowing = Boolean(scope.vendorId) && scope.ready && scope.hasLinks
  const linked = narrowing ? items.filter((item) => scope.isLinked(item)) : items
  const others = narrowing ? items.filter((item) => !scope.isLinked(item)) : []
  const selected = items.find((item) => String(item.id) === value)
  // A chosen material outside the vendor's list stays visible so the select keeps showing it.
  const keepSelected = narrowing && !showAll && selected && !scope.isLinked(selected) ? [selected] : []
  const offerShowAll = narrowing && !showAll && scope.canLink && others.length > 0

  function pick(itemId: string) {
    setError("")
    if (itemId === SHOW_ALL) {
      setShowAll(true)
      return
    }
    const item = items.find((row) => String(row.id) === itemId)
    if (item && scope.vendorId && scope.ready && scope.canLink && !scope.isLinked(item)) {
      setAsking(item)
      return
    }
    onChange(itemId, item)
  }

  async function answer(linkIt: boolean) {
    const item = asking
    setAsking(null)
    if (!item) return
    onChange(String(item.id), item)
    if (!linkIt) return
    try {
      await scope.linkItem(item)
    } catch (caught: any) {
      setError(typeof caught?.response?.data?.detail === "string" ? caught.response.data.detail : "The material is used on this line but could not be linked to the vendor. Link it in Masters › Vendors.")
    }
  }

  return (
    <>
      <select className={className} value={value} disabled={disabled} required={required} aria-label={ariaLabel} data-testid={testId}
        onChange={(event) => pick(event.target.value)}>
        <option value="">{placeholder}</option>
        {narrowing ? (
          <>
            <optgroup label={`${vendorWord(vendorName)} supplies · ${linked.length}`}>
              {linked.map((item) => <option key={item.id} value={item.id}>{optionLabel(item)}</option>)}
            </optgroup>
            {keepSelected.map((item) => <option key={item.id} value={item.id}>{optionLabel(item)} (not linked)</option>)}
            {showAll && others.length ? (
              <optgroup label={`Other materials · ${others.length}`}>
                {others.map((item) => <option key={item.id} value={item.id}>{optionLabel(item)}</option>)}
              </optgroup>
            ) : null}
            {offerShowAll ? <option value={SHOW_ALL}>Show all materials ({items.length})</option> : null}
          </>
        ) : items.map((item) => <option key={item.id} value={item.id}>{optionLabel(item)}</option>)}
      </select>
      {error ? <span role="alert" className="mt-1 block text-[12px] leading-4 text-signal-rose-ink">{error}</span> : null}
      <Modal open={Boolean(asking)} onClose={() => setAsking(null)} eyebrow="Material not linked" size="sm"
        title={asking ? `Link ${materialLabel(asking)} to ${vendorWord(vendorName)}?` : ""}
        footer={<>
          <button type="button" className="erp-btn-secondary max-sm:h-11" onClick={() => answer(false)} data-testid="vendor-material-use-once">Use once</button>
          {/* Link and use is the default: it has the focus, so Enter picks it. */}
          <button type="button" className="erp-btn-primary max-sm:h-11" onClick={() => answer(true)} autoFocus data-testid="vendor-material-link-and-use">
            <Link2 className="h-4 w-4" aria-hidden="true" />Link and use
          </button>
        </>}>
        <p className="text-[13px] leading-5 text-foreground">
          {vendorWord(vendorName)} is not linked to {asking?.item_code} yet. <strong>Link and use</strong> adds it to the vendor&rsquo;s list, so it shows
          first next time. <strong>Use once</strong> puts it on this line only.
        </p>
      </Modal>
    </>
  )
}

/** Amber line under a material the picked vendor does not supply (kept on the line, never removed). */
export function NotSuppliedHint({ scope, item, vendorName }: { scope: VendorMaterialScope; item?: StockItem | null; vendorName?: string | null }) {
  const [error, setError] = useState("")
  if (!item || !scope.vendorId || !scope.ready || !scope.hasLinks || scope.isLinked(item)) return null
  return (
    <span className="mt-1 flex flex-wrap items-center gap-x-1.5 text-[12px] font-medium leading-4 text-signal-amber-ink" data-testid="vendor-material-not-supplied">
      <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      Not supplied by {vendorWord(vendorName)}
      {scope.canLink ? <>
        <span aria-hidden="true">·</span>
        <button type="button" className="inline-flex min-h-11 items-center font-semibold underline underline-offset-2 hover:text-foreground disabled:opacity-60 sm:min-h-0"
          disabled={scope.linking} onClick={() => scope.linkItem(item).then(() => setError(""), () => setError("Could not link; try again."))}>Link</button>
      </> : null}
      {error ? <span role="alert" className="text-signal-rose-ink">{error}</span> : null}
    </span>
  )
}

/** Amber line when the picked vendor has no materials linked yet (the list then shows everything). */
export function NoLinksHint({ scope, className }: { scope: VendorMaterialScope; className?: string }) {
  if (!scope.vendorId) return null
  if (scope.failed) return <p className={cn("text-[12.5px] text-muted-foreground", className)}>The vendor&rsquo;s materials could not be loaded, so every material is listed.</p>
  if (!scope.ready || scope.hasLinks) return null
  return (
    <p className={cn("flex items-start gap-1.5 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[12.5px] leading-5 text-signal-amber-ink", className)} data-testid="vendor-material-no-links">
      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>No materials linked to this vendor yet. Link them in <Link className="font-semibold underline underline-offset-2" href="/masters/vendors">Masters › Vendors</Link>.</span>
    </p>
  )
}

/** "₹46.50/kg": rupees with 2 decimals (more only when the rate has them), per unit in words. */
export function rateWithUnit(rate: number, uom?: string | null): string {
  const places = (String(rate).split(".")[1] || "").length
  const money = rate.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: Math.max(2, Math.min(4, places)) })
  const unit = String(uom || "KG").toUpperCase() === "PCS" ? "piece" : String(uom || "kg").toLowerCase() === "l" ? "litre" : String(uom || "kg").toLowerCase()
  return `₹${money}/${unit}`
}

/** "Last: ₹46.50/kg on 12 Nov · GRN P/26/011" under the rate, from this vendor's received GRN lines. */
export function LastRateHint({ scope, itemId }: { scope: VendorMaterialScope; itemId?: string | null }) {
  const facts = scope.factsFor(itemId)
  if (!facts?.last_rate) return null
  return (
    <span className="mt-1 block text-[12px] leading-4 text-muted-foreground" data-testid="vendor-material-last-rate">
      Last: {rateWithUnit(Number(facts.last_rate), facts.uom)} on {shortDate(facts.last_rate_date)}{facts.last_rate_grn_no ? ` · GRN ${facts.last_rate_grn_no}` : ""}
    </span>
  )
}
