"use client"

// Stock count by Excel (owner, 3 Dec 2026). Download: every rack of the count with the lots the book expects on
// it right now (live book qty and what is already counted), plus blank rows with dropdowns for stock found that
// the book does not expect. Upload: every row is shown with its difference before anything is saved; Save
// counts them rack by rack through the same scan / loose-stock rules as the handheld.

import { useEffect, useMemo, useRef, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { Download, FileSpreadsheet, Upload } from "lucide-react"

import { Notice, Sheet } from "@/components/inventory/stock-ui"
import { useInventoryItems } from "@/hooks/use-inventory"
import { errorText, plural, stockApi, type CountDetail, type ExpectedLot, type RackView } from "@/lib/api-stock"
import { LIST_ROWS, addDropdown, addLists, codeOf, downloadWorkbook, greyCell, newWorkbook, pickText, readSheet, styleHeader } from "@/lib/excel-io"
import { cn } from "@/lib/utils"

const SHEET = "Count"
const unitWord = (uom: string) => ({ KG: "kg", PCS: "pcs", L: "litre" } as Record<string, string>)[String(uom || "").toUpperCase()] || String(uom || "").toLowerCase()
const norm = (text: string) => String(text || "").toUpperCase().replace(/[\s._\-/]+/g, "")
type Item = { id: string; item_code: string; name: string; uom: string; type: string }

async function expectedByRack(count: CountDetail): Promise<Map<string, ExpectedLot[]>> {
  const out = new Map<string, ExpectedLot[]>()
  for (const rack of count.racks) {
    try { out.set(rack.key, (await stockApi.rack(count.id, rack.key)).expected || []) } catch { out.set(rack.key, []) }
  }
  return out
}

async function downloadCountTemplate(count: CountDetail, items: Item[]) {
  const expected = await expectedByRack(count)
  const workbook = await newWorkbook()
  const sheet = workbook.addWorksheet(SHEET)
  const ranges = addLists(workbook, {
    Racks: count.racks.map((rack) => pickText(rack.label, rack.name !== rack.label ? rack.name : "")),
    Materials: items.map((item) => pickText(item.item_code, item.name)),
  })
  sheet.columns = [
    { header: "Rack (pick)", key: "rack", width: 26 },
    { header: "Lot / AIT no.", key: "code", width: 18 },
    { header: "Material", key: "item", width: 42 },
    { header: "Unit", key: "unit", width: 8 },
    { header: "Book qty now", key: "book", width: 14 },
    { header: "Counted so far", key: "sofar", width: 14 },
    { header: "Counted qty (type)", key: "counted", width: 16 },
    { header: "Note", key: "note", width: 28 },
    { header: "Lot ref (do not change)", key: "ref", width: 10, hidden: true },
  ]
  styleHeader(sheet, {
    2: "The number on the lot's label. Blank = loose stock without a label (pick the material).",
    5: "What the book says is on this rack now (live when downloaded).",
    7: "What you counted. Blank = not counted on this upload (a lot never counted shows as not found when the rack is done).",
  })
  let row = 2
  for (const rack of count.racks) {
    for (const lot of expected.get(rack.key) || []) {
      sheet.getRow(row).values = [pickText(rack.label, rack.name !== rack.label ? rack.name : ""), lot.code, pickText(lot.item_code || "", lot.item_name), unitWord(lot.uom), lot.qty, lot.counted_qty ?? null, null, null, `${lot.entity_type}:${lot.id}`]
      ;[4, 5, 6].forEach((col) => greyCell(sheet, row, col))
      row += 1
    }
  }
  const last = Math.max(row + 200, LIST_ROWS + 1)
  addDropdown(sheet, 1, ranges.Racks, last, true)
  addDropdown(sheet, 3, ranges.Materials, last)
  const help = workbook.addWorksheet("How to fill")
  help.getColumn(1).width = 110
  ;[
    `${count.count_no} · ${count.kind_word} · book quantities as on ${new Date().toLocaleString("en-IN")}`,
    "",
    "1. Each row is a lot the book expects on that rack. Type what you counted in 'Counted qty'.",
    "2. Found something the book does not expect? Add a row: pick the rack, type its lot number (or leave it blank and pick the material for loose stock), and the qty.",
    "3. Upload on the count page › Upload counts. Every row is shown with its difference before it is saved.",
    "4. Then mark each rack done on the count page; lots never counted show as not found.",
  ].forEach((line, index) => { help.getCell(index + 1, 1).value = line })
  help.getRow(1).font = { bold: true, size: 13 }
  await downloadWorkbook(workbook, `${count.count_no.replace(/[^A-Za-z0-9-]+/g, "-")}-count-sheet.xlsx`)
}

type PlanRow = {
  index: number
  rack?: RackView
  rackText: string
  code: string
  /** What is sent to the scan: the exact lot (QR form) when the sheet row came from the download. */
  scanCode: string
  item?: Item
  itemText: string
  counted: number | null
  book: number | null
  uom: string
  note: string
  problem: string
  action: "LOT" | "LOOSE" | ""
}

function planRows(cells: string[][], count: CountDetail, items: Item[], expected: Map<string, ExpectedLot[]>): { rows: PlanRow[]; skipped: number } {
  const racks = new Map(count.racks.map((rack) => [norm(rack.label), rack]))
  // AIT numbers restart each financial year, so a code can fit more than one lot: the downloaded rows carry
  // the lot's own id; a typed row matches by code on its rack first.
  const byId = new Map<string, { lot: ExpectedLot; rack: string }>()
  const byCode = new Map<string, Array<{ lot: ExpectedLot; rack: string }>>()
  expected.forEach((lots, rack) => lots.forEach((lot) => {
    byId.set(`${lot.entity_type}:${lot.id}`, { lot, rack })
    byCode.set(norm(lot.code), [...(byCode.get(norm(lot.code)) || []), { lot, rack }])
  }))
  let skipped = 0
  const rows: PlanRow[] = []
  cells.forEach((row, i) => {
    const [rackCell = "", codeCell = "", itemCell = "", , , , countedCell = "", noteCell = "", refCell = ""] = row
    if (!countedCell.trim()) { skipped += 1; return }
    const counted = Number(countedCell.replace(/[,\s]/g, "").replace(/(kg|pcs|nos|l)$/i, ""))
    const rack = racks.get(norm(codeOf(rackCell)))
    const code = codeOf(codeCell)
    const fits = code ? byCode.get(norm(code)) || [] : []
    const onRack = fits.filter((fit) => fit.rack === rack?.key)
    const fromSheet = refCell ? byId.get(refCell.trim()) : undefined
    const known = fromSheet && norm(fromSheet.lot.code) === norm(code) ? fromSheet : onRack.length === 1 ? onRack[0] : fits.length === 1 ? fits[0] : undefined
    const ambiguous = Boolean(code) && !known && (onRack.length > 1 || fits.length > 1)
    const wanted = norm(codeOf(itemCell))
    const item = items.find((it) => norm(it.item_code) === wanted) || (wanted ? items.filter((it) => norm(it.name) === norm(itemCell)).at(0) : undefined)
    let problem = ""
    if (!Number.isFinite(counted) || counted < 0) problem = `Counted qty "${countedCell}" is not a number.`
    else if (!rack) problem = rackCell ? `Rack "${rackCell}" is not part of this count.` : "Pick the rack."
    else if (rack.status === "DONE") problem = `${rack.label} is marked done: re-open it on the count page to count more.`
    else if (ambiguous) problem = `${code} fits ${onRack.length || fits.length} lots (numbers restart each year): use the row from the downloaded sheet.`
    else if (!code && !item) problem = itemCell ? `"${itemCell}" is not a material of this plant.` : "Type the lot number or pick the material."
    else if (!code && counted <= 0) problem = "Loose stock needs a qty above 0."
    rows.push({
      index: i + 2, rack, rackText: rackCell, code, scanCode: known ? `HARIOM|${known.lot.entity_type}|${count.plant_id}|${known.lot.id}|${known.lot.code}` : code, item, itemText: itemCell, counted: Number.isFinite(counted) ? counted : null,
      book: known && known.rack === rack?.key ? Number(known.lot.qty) : known ? 0 : null, uom: known?.lot.uom || item?.uom || "",
      note: noteCell, problem, action: problem ? "" : code ? "LOT" : "LOOSE",
    })
  })
  return { rows, skipped }
}

export function CountExcelButtons({ count }: { count: CountDetail }) {
  const itemsQuery = useInventoryItems()
  const items: Item[] = useMemo(() => (Array.isArray(itemsQuery.data) ? itemsQuery.data : [])
    .filter((row: any) => !["FINISHED_GOOD", "TOOL"].includes(String(row.type)) && String(row.active ?? "true") !== "false")
    .map((row: any) => ({ id: String(row.id), item_code: String(row.item_code || ""), name: String(row.name || ""), uom: String(row.uom || "KG"), type: String(row.type || "") }))
    .sort((a, b) => a.name.localeCompare(b.name)), [itemsQuery.data])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [file, setFile] = useState<File | null>(null)
  const input = useRef<HTMLInputElement | null>(null)
  const canUpload = count.status === "DRAFT" && count.can.count
  const download = async () => {
    setBusy(true); setError("")
    try { await downloadCountTemplate(count, items) } catch (err) { setError(errorText(err, "The count sheet could not be made.")) } finally { setBusy(false) }
  }
  return (
    <>
      <button type="button" className="erp-btn-secondary !h-11" onClick={() => void download()} disabled={busy || itemsQuery.isLoading} data-testid="count-excel-download" title={error || "Every rack with the lots the book expects now"}>
        <Download className="h-4 w-4" aria-hidden="true" />{busy ? "Making…" : "Count sheet (Excel)"}
      </button>
      {canUpload ? (
        <>
          <button type="button" className="erp-btn-secondary !h-11" onClick={() => input.current?.click()} data-testid="count-excel-upload">
            <Upload className="h-4 w-4" aria-hidden="true" />Upload counts
          </button>
          <input ref={input} type="file" accept=".xlsx" className="hidden" onChange={(event) => { const picked = event.target.files?.[0]; event.target.value = ""; if (picked) setFile(picked) }} />
        </>
      ) : null}
      {error ? <span className="basis-full text-[12px] font-semibold text-signal-rose-ink">{error}</span> : null}
      <CountUploadSheet file={file} onClose={() => setFile(null)} count={count} items={items} />
    </>
  )
}

function CountUploadSheet({ file, onClose, count, items }: { file: File | null; onClose: () => void; count: CountDetail; items: Item[] }) {
  const client = useQueryClient()
  const [plan, setPlan] = useState<{ rows: PlanRow[]; skipped: number } | null>(null)
  const [error, setError] = useState("")
  const [saving, setSaving] = useState(false)
  const [done, setDone] = useState<Record<number, { ok: boolean; text: string }>>({})
  useEffect(() => {
    setPlan(null); setError(""); setDone({})
    if (!file) return
    ;(async () => {
      try {
        const [{ rows }, expected] = await Promise.all([readSheet(file, SHEET), expectedByRack(count)])
        setPlan(planRows(rows, count, items, expected))
      } catch (err: any) { setError(err?.message ? `The file could not be read: ${err.message}` : "The file could not be read. Save it as .xlsx and try again.") }
    })()
  }, [file]) // eslint-disable-line react-hooks/exhaustive-deps
  const ready = (plan?.rows || []).filter((row) => row.action && !done[row.index]?.ok)
  const bad = (plan?.rows || []).filter((row) => row.problem).length
  const saved = Object.values(done).filter((row) => row.ok).length
  const failed = Object.values(done).filter((row) => !row.ok).length
  const save = async () => {
    setSaving(true)
    for (const row of ready) {
      const ref = `xl-${count.id.slice(0, 8)}-${row.rack!.key}-${row.code || row.item!.id}-${row.counted}`.slice(0, 120)
      try {
        const result = row.action === "LOT"
          ? await stockApi.scan(count.id, { rack: row.rack!.key, code: row.scanCode, counted_qty: row.counted ?? 0, client_ref: ref, note: row.note || undefined })
          : await stockApi.addLoose(count.id, { rack: row.rack!.key, item_id: row.item!.id, counted_qty: row.counted ?? 0, client_ref: ref, note: row.note || undefined })
        setDone((current) => ({ ...current, [row.index]: { ok: true, text: result.result?.title || "Counted" } }))
      } catch (err) {
        setDone((current) => ({ ...current, [row.index]: { ok: false, text: errorText(err, "Not saved") } }))
      }
    }
    setSaving(false)
    void client.invalidateQueries({ queryKey: ["stock"] })
  }
  return (
    <Sheet open={Boolean(file)} onOpenChange={(open) => { if (!open && !saving) onClose() }} wide title={`Upload counts · ${file?.name || ""}`} testId="count-upload"
      description="Each counted row with the book qty and the difference. Nothing is saved until you press Save; rows in red are left out."
      footer={<>
        <button type="button" className="erp-btn-secondary !h-11" onClick={onClose} disabled={saving}>{saved ? "Close" : "Cancel"}</button>
        <button type="button" className="erp-btn-primary !h-11" onClick={() => void save()} disabled={saving || !ready.length} data-testid="count-upload-save">
          {saving ? `Saving… ${saved + failed}/${saved + failed + ready.length}` : ready.length ? `Save ${plural(ready.length, "count")}` : "Nothing left to save"}
        </button>
      </>}>
      <div className="space-y-3">
        {error ? <Notice tone="rose">{error}</Notice> : !plan ? <Notice tone="blue">Reading the file and the live book…</Notice> : (
          <Notice tone={bad || failed ? "amber" : saved ? "emerald" : "blue"} testId="count-upload-summary">
            <FileSpreadsheet className="mr-1 inline h-4 w-4" aria-hidden="true" />
            {plural(plan.rows.length, "counted row")}{plan.skipped ? ` (${plural(plan.skipped, "row")} without a count skipped)` : ""}.
            {bad ? ` ${plural(bad, "row")} in red cannot be saved.` : ""}
            {saved ? ` ${plural(saved, "count")} saved.` : ""}{failed ? ` ${plural(failed, "row")} refused by the server: see the row.` : ""}
            {saved && !ready.length ? " Now mark the racks done on the count page." : ""}
          </Notice>
        )}
        {plan?.rows.length ? (
          <div className="max-h-[55vh] overflow-auto rounded-lg border border-border">
            <table className="w-full min-w-[720px] text-[12.5px]">
              <thead className="sticky top-0 bg-muted text-left text-muted-foreground">
                <tr><th className="px-2 py-1.5">Row</th><th className="px-2 py-1.5">Rack</th><th className="px-2 py-1.5">Lot / material</th><th className="px-2 py-1.5 text-right">Book</th><th className="px-2 py-1.5 text-right">Counted</th><th className="px-2 py-1.5 text-right">Difference</th><th className="px-2 py-1.5">Result</th></tr>
              </thead>
              <tbody>
                {plan.rows.map((row) => {
                  const diff = row.book != null && row.counted != null ? row.counted - row.book : null
                  const result = done[row.index]
                  return (
                    <tr key={row.index} className={cn("border-t border-border", (row.problem || (result && !result.ok)) && "bg-signal-rose-soft/50")} data-testid="count-upload-row">
                      <td className="px-2 py-1.5 tabular-nums text-muted-foreground">{row.index}</td>
                      <td className="px-2 py-1.5">{row.rack?.label || <span className="text-signal-rose-ink">{row.rackText || "—"}</span>}</td>
                      <td className="px-2 py-1.5">{row.code ? <b className="font-mono font-semibold">{row.code}</b> : null}{row.item ? <span className="block text-[11px] text-muted-foreground">{row.item.name}</span> : row.code ? null : <span className="text-signal-rose-ink">{row.itemText || "—"}</span>}</td>
                      <td className="px-2 py-1.5 text-right tabular-nums">{row.book == null ? (row.code ? "not on this rack" : "loose") : `${row.book} ${unitWord(row.uom)}`}</td>
                      <td className="px-2 py-1.5 text-right font-semibold tabular-nums">{row.counted ?? "—"}</td>
                      <td className={cn("px-2 py-1.5 text-right tabular-nums", diff != null && Math.abs(diff) > 0.0005 && (diff < 0 ? "text-signal-rose-ink" : "text-signal-emerald-ink"))}>{diff == null ? "—" : `${diff > 0 ? "+" : ""}${Math.round(diff * 1000) / 1000}`}</td>
                      <td className="px-2 py-1.5">{row.problem ? <span className="text-signal-rose-ink">{row.problem}</span> : result ? <span className={result.ok ? "text-signal-emerald-ink" : "text-signal-rose-ink"}>{result.text}</span> : <span className="text-muted-foreground">{row.action === "LOT" ? "Will count this lot" : "Will add loose stock"}</span>}</td>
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
