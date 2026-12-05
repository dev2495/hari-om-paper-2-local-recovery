"use client"

// Opening stock by Excel (owner, 3 Dec 2026): a template with every material, rack and vendor of the plant as
// dropdowns (bulk materials already listed, one row each), and an upload that shows every row matched or in red
// before it joins the batch. The batch then goes through the usual server check and review before posting.

import { useEffect, useMemo, useRef, useState } from "react"
import { Download, FileSpreadsheet, Upload } from "lucide-react"

import { Notice, Sheet } from "@/components/inventory/stock-ui"
import { useSuppliers } from "@/hooks/use-master-data"
import { plural } from "@/lib/api-stock"
import { LIST_ROWS, addDropdown, addLists, codeOf, downloadWorkbook, greyCell, newWorkbook, pickText, readSheet, styleHeader } from "@/lib/excel-io"
import { cn } from "@/lib/utils"

import { carriesSerial, kindOf, matchProblems, parsePaste, rowProblems, type DraftRow, type ItemOption, type PlaceOption } from "./rows"

const SHEET = "Opening stock"
const TYPE_WORD: Record<string, string> = { RAW_PAPER: "Paper", ADHESIVE: "Adhesive", PARCHMENT: "Parchment", PACKAGING: "Packing", OTHER: "Spares & consumables", TOOL: "Tool", CONSUMABLE: "Consumable" }
const unitWord = (uom: string) => ({ KG: "kg", PCS: "pcs", L: "litre" } as Record<string, string>)[String(uom || "").toUpperCase()] || String(uom || "").toLowerCase()

export async function downloadOpeningTemplate(items: ItemOption[], places: PlaceOption[], vendors: string[], plantLabel: string, day: string) {
  const workbook = await newWorkbook()
  const sheet = workbook.addWorksheet(SHEET)
  const itemPicks = items.map((item) => pickText(item.item_code, item.name))
  const placePicks = places.filter((place) => place.active).map((place) => pickText(place.code, place.name))
  const ranges = addLists(workbook, { Materials: itemPicks, Types: ["Reel", "Coil", "Bulk"], Locations: placePicks, Vendors: vendors })
  sheet.columns = [
    { header: "Material (pick)", key: "item", width: 46 },
    { header: "Reel / Coil / Bulk", key: "type", width: 14 },
    { header: "Weight kg / Qty", key: "qty", width: 16 },
    { header: "Location (blank = RM store)", key: "place", width: 30 },
    { header: "Old mark", key: "mark", width: 14 },
    { header: "Vendor", key: "vendor", width: 26 },
    { header: "Rate ₹ per unit", key: "rate", width: 14 },
    { header: "Series / AIT no. (paper / glue / parchment)", key: "serial", width: 24 },
    { header: "Coils (parchment)", key: "coils", width: 12 },
    { header: "Unit", key: "unit", width: 8 },
    { header: "Category", key: "cat", width: 20 },
  ]
  styleHeader(sheet, {
    1: "Pick from the list. One row per reel / barrel / parchment batch; one row per other bulk lot.",
    2: "Paper: Reel (goes to slitting) or Coil (straight to the winder). Bulk for adhesive, parchment, packing, spares and tools.",
    3: "Reels, adhesive & parchment: net weight in kg. Other bulk: quantity in the Unit column. Blank rows are skipped on upload.",
    4: "Blank = the plant's RM store.",
    9: "Parchment only, optional: how many coils are in this lot. When entered, one QR label prints per coil.",
    8: "Paper / adhesive: existing AIT number (e.g. 546 or AIT 00546). Parchment: any manual series/code or blank to auto-assign (default AIT-P 00001). Blank = next new number.",
  })
  // Bulk materials already listed (type the qty, copy a row for a second lot / barrel); reels are added as rows.
  const bulk = items.filter((item) => kindOf(item) === "BULK")
  bulk.forEach((item, index) => {
    const row = index + 2
    sheet.getRow(row).values = [pickText(item.item_code, item.name), "Bulk", null, null, null, null, item.unit_cost ?? null, null, null, unitWord(item.uom), TYPE_WORD[item.type] || item.type]
    greyCell(sheet, row, 10)
    greyCell(sheet, row, 11)
  })
  const last = Math.max(LIST_ROWS, bulk.length + 300) + 1
  addDropdown(sheet, 1, ranges.Materials, last)
  addDropdown(sheet, 2, ranges.Types, last, true)
  addDropdown(sheet, 4, ranges.Locations, last)
  addDropdown(sheet, 6, ranges.Vendors, last)

  const masters = workbook.addWorksheet("Masters")
  masters.columns = [
    { header: "Code", key: "code", width: 22 }, { header: "Name", key: "name", width: 40 }, { header: "Category", key: "cat", width: 20 },
    { header: "Entered as", key: "kind", width: 12 }, { header: "Unit", key: "unit", width: 8 }, { header: "Last rate ₹", key: "rate", width: 12 },
  ]
  styleHeader(masters)
  items.forEach((item) => masters.addRow({ code: item.item_code, name: item.name, cat: TYPE_WORD[item.type] || item.type, kind: kindOf(item) === "REEL" ? "Reel or Coil" : "Bulk", unit: unitWord(item.uom), rate: item.unit_cost ?? null }))
  masters.addRow({})
  masters.addRow({ code: "Locations" }).font = { bold: true }
  places.filter((place) => place.active).forEach((place) => masters.addRow({ code: place.code, name: place.name }))

  const help = workbook.addWorksheet("How to fill")
  help.getColumn(1).width = 110
  ;[
    `Opening stock template · ${plantLabel} · stock as on ${day}`,
    "",
    "1. Bulk materials (adhesive, parchment, packing, spares) are already listed: type the quantity. Leave a row's quantity blank to skip it.",
    "2. Paper: add one row per roll, type Reel (goes to slitting) or Coil (straight to the winder), net weight in kg, AIT no. (if labelled, e.g. 6243 or AIT 06243), and old mark.",
    "3. Adhesive barrels: one row per barrel (copy the row) with net kg and barrel AIT no. (e.g. 546 or AIT 00546, blank = next number). Prints 1 QR per barrel.",
    "4. Parchment lots: one row = one batch in kg per Colour + Vendor (copy the row for multiple batches). Enter any existing manual series/number in column H or leave blank for the plant's Parchment series (default AIT-P 00001). Optional: the number of coils in column I prints 1 QR label per coil.",
    "5. Location blank = RM store. Rate blank = the material's last rate.",
    "6. Upload the file on Opening stock › Upload Excel. Every row is shown matched or in red before anything is saved,",
    "   then the server checks the batch and you post it once (all rows or none).",
  ].forEach((line, index) => { help.getCell(index + 1, 1).value = line })
  help.getRow(1).font = { bold: true, size: 13 }
  // Open on the entry sheet.
  workbook.views = [{ x: 0, y: 0, width: 20000, height: 12000, firstSheet: 0, activeTab: 0, visibility: "visible" }]
  await downloadWorkbook(workbook, `opening-stock-template-${day}.xlsx`)
}

/** The rows of an uploaded template (or any sheet with the same columns), matched like a paste. */
export function rowsFromSheet(cells: string[][], items: ItemOption[], places: PlaceOption[]): { rows: DraftRow[]; skipped: number } {
  let skipped = 0
  const lines: string[] = []
  for (const row of cells) {
    const [item = "", type = "", qty = "", place = "", mark = "", vendor = "", rate = "", serial = "", coils = ""] = row
    if (!qty.trim()) { skipped += 1; continue }
    const clean = (text: string) => text.replace(/[\t\n]/g, " ")
    lines.push([codeOf(item), type, qty, codeOf(place), mark, vendor, rate, serial, coils].map(clean).join("\t"))
  }
  return { rows: parsePaste(lines.join("\n"), items, places), skipped }
}

export function OpeningExcelButtons({ items, places, plantLabel, day, loading, onUpload }: {
  items: ItemOption[]; places: PlaceOption[]; plantLabel: string; day: string; loading: boolean; onUpload: (file: File) => void
}) {
  const suppliers = useSuppliers()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const input = useRef<HTMLInputElement | null>(null)
  const vendors = useMemo(() => Array.from(new Set((Array.isArray(suppliers.data) ? suppliers.data : [])
    .filter((row: any) => row?.active !== false)
    .map((row: any) => String(row.name || row.supplier_name || "").trim()).filter(Boolean))).sort(), [suppliers.data])
  const download = async () => {
    setBusy(true); setError("")
    try { await downloadOpeningTemplate(items, places, vendors, plantLabel, day) } catch (err: any) { setError(err?.message || "The template could not be made.") } finally { setBusy(false) }
  }
  return (
    <>
      <button type="button" className="erp-btn-secondary !h-11" onClick={() => void download()} disabled={busy || loading} data-testid="opening-template-download" title={error || undefined}>
        <Download className="h-4 w-4" aria-hidden="true" />{busy ? "Making…" : "Excel template"}
      </button>
      <button type="button" className="erp-btn-secondary !h-11" onClick={() => input.current?.click()} disabled={loading} data-testid="opening-upload-open">
        <Upload className="h-4 w-4" aria-hidden="true" />Upload Excel
      </button>
      <input ref={input} type="file" accept=".xlsx" className="hidden" data-testid="opening-upload-file"
        onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) onUpload(file) }} />
    </>
  )
}

export function OpeningUploadSheet({ file, onClose, items, places, itemById, onAdd }: {
  file: File | null; onClose: () => void; items: ItemOption[]; places: PlaceOption[]; itemById: Map<string, ItemOption>; onAdd: (rows: DraftRow[], replace: boolean) => void
}) {
  const [cells, setCells] = useState<string[][] | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    setCells(null); setError("")
    if (!file) return
    readSheet(file, SHEET).then((result) => setCells(result.rows)).catch((err) => setError(err?.message ? `The file could not be read: ${err.message}` : "The file could not be read. Save it as .xlsx and try again."))
  }, [file])
  const parsed = useMemo(() => (cells ? rowsFromSheet(cells, items, places) : { rows: [], skipped: 0 }), [cells, items, places])
  const problemsOf = (row: DraftRow) => rowProblems(row, itemById.get(row.item_id)?.uom, itemById.get(row.item_id)?.type)
  const bad = parsed.rows.filter((row) => problemsOf(row).length).length
  const unmatched = parsed.rows.filter((row) => matchProblems(row).length).length
  const placeName = (row: DraftRow) => places.find((place) => place.id === row.location_id)?.code || row.location_text || "RM store"
  return (
    <Sheet open={Boolean(file)} onOpenChange={(open) => { if (!open) onClose() }} wide title={`Upload preview · ${file?.name || ""}`} testId="opening-upload"
      description="Every row of the file, matched to this plant's materials and racks. Rows in red can still be added and fixed on the page; nothing is saved until you post the batch."
      footer={<>
        <button type="button" className="erp-btn-secondary !h-11" onClick={() => onAdd(parsed.rows, true)} disabled={!parsed.rows.length}>Replace rows</button>
        <button type="button" className="erp-btn-primary !h-11" onClick={() => onAdd(parsed.rows, false)} disabled={!parsed.rows.length} data-testid="opening-upload-add">Add {plural(parsed.rows.length, "row")}</button>
      </>}>
      <div className="space-y-3">
        {error ? <Notice tone="rose">{error}</Notice> : !cells ? <Notice tone="blue">Reading the file…</Notice> : (
          <Notice tone={bad ? "amber" : "emerald"} testId="opening-upload-summary">
            <FileSpreadsheet className="mr-1 inline h-4 w-4" aria-hidden="true" />
            {plural(parsed.rows.length, "row")} with a quantity{parsed.skipped ? `; ${plural(parsed.skipped, "row")} without a quantity skipped` : ""}.
            {unmatched ? ` ${plural(unmatched, "row")} with a material or location that matched nothing or several.` : " Every material and location matched."}
            {bad - unmatched > 0 ? ` ${plural(bad - unmatched, "row")} with a quantity or rate to fix.` : ""}
          </Notice>
        )}
        {parsed.rows.length ? (
          <div className="max-h-[55vh] overflow-auto rounded-lg border border-border">
            <table className="w-full min-w-[720px] text-[12.5px]">
              <thead className="sticky top-0 bg-muted text-left text-muted-foreground">
                <tr><th className="px-2 py-1.5">#</th><th className="px-2 py-1.5">Material</th><th className="px-2 py-1.5">Kind</th><th className="px-2 py-1.5 text-right">Qty</th><th className="px-2 py-1.5">Location</th><th className="px-2 py-1.5">Vendor</th><th className="px-2 py-1.5 text-right">Rate</th><th className="px-2 py-1.5">AIT / mark</th><th className="px-2 py-1.5">Check</th></tr>
              </thead>
              <tbody>
                {parsed.rows.map((row, index) => {
                  const item = itemById.get(row.item_id)
                  const problems = problemsOf(row)
                  return (
                    <tr key={row.key} className={cn("border-t border-border", problems.length && "bg-signal-rose-soft/50")} data-testid="opening-upload-row">
                      <td className="px-2 py-1.5 tabular-nums text-muted-foreground">{index + 1}</td>
                      <td className="px-2 py-1.5">{item ? <><b className="font-semibold">{item.name}</b><span className="block text-[11px] text-muted-foreground">{item.item_code}</span></> : <span className="text-signal-rose-ink">{row.item_text || "—"}</span>}</td>
                      <td className="px-2 py-1.5">{row.kind === "REEL" ? (row.form === "COIL" ? "Coil" : row.form === "REEL" ? "Reel" : <span className="text-signal-rose-ink">Reel or coil?</span>) : row.coils ? `Bulk · ${row.coils} coils` : "Bulk"}</td>
                      <td className="px-2 py-1.5 text-right font-semibold tabular-nums">{row.qty} {item ? unitWord(row.kind === "REEL" ? "KG" : item.uom) : ""}</td>
                      <td className="px-2 py-1.5">{placeName(row)}</td>
                      <td className="px-2 py-1.5">{row.vendor_name || "—"}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{row.rate || "—"}</td>
                      <td className="px-2 py-1.5">{[carriesSerial(row, item) ? row.serial : "", row.old_mark].filter(Boolean).join(" · ") || "—"}</td>
                      <td className="px-2 py-1.5">{problems.length ? <span className="text-signal-rose-ink">{problems.map((p) => p.message).join(" ")}</span> : row.note ? <span className="text-signal-amber-ink">{row.note}</span> : <span className="text-signal-emerald-ink">OK</span>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>
    </Sheet>
  )
}
