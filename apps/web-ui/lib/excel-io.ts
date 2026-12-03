/**
 * Excel templates in and out (3 Dec 2026): opening stock and stock counts. A template carries the plant's
 * masters on a hidden "Lists" sheet, so the entry columns have dropdowns, and a visible "Masters" sheet to
 * look things up. Reading back takes the first sheet's cells as plain text, whatever Excel stored (numbers,
 * formulas, rich text, hyperlinks, dates).
 */
import type { Workbook, Worksheet } from "exceljs"

export const LIST_ROWS = 500

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement("a")
  anchor.href = url
  anchor.download = name
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export async function newWorkbook(): Promise<Workbook> {
  const ExcelJS = await import("exceljs")
  const workbook = new ExcelJS.Workbook()
  workbook.creator = "Hari Om ERP"
  workbook.created = new Date()
  return workbook
}

export async function downloadWorkbook(workbook: Workbook, name: string) {
  const buffer = await workbook.xlsx.writeBuffer()
  saveBlob(new Blob([buffer], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), name)
}

/** "CODE — Name": what a dropdown shows; codeOf() reads the code back. */
export const pickText = (code: string, name?: string | null) => (name && name !== code ? `${code} — ${name}` : code)
export const codeOf = (text: string) => String(text || "").split(" — ")[0].trim()

const columnLetter = (index: number) => {
  let out = ""
  let n = index
  while (n > 0) { const m = (n - 1) % 26; out = String.fromCharCode(65 + m) + out; n = Math.floor((n - m) / 26) }
  return out
}

/** A hidden sheet with one column per list; returns the range formula of each list for data validation. */
export function addLists(workbook: Workbook, lists: Record<string, string[]>): Record<string, string> {
  const sheet = workbook.addWorksheet("Lists", { state: "hidden" })
  const ranges: Record<string, string> = {}
  Object.entries(lists).forEach(([name, values], index) => {
    const col = columnLetter(index + 1)
    sheet.getCell(`${col}1`).value = name
    const clean = values.length ? values : ["(none)"]
    clean.forEach((value, row) => { sheet.getCell(`${col}${row + 2}`).value = value })
    ranges[name] = `Lists!$${col}$2:$${col}$${clean.length + 1}`
  })
  return ranges
}

/** A dropdown on rows 2..last of a column (Excel warns on other values but still lets the user type). */
export function addDropdown(sheet: Worksheet, column: number, range: string, last = LIST_ROWS + 1, strict = false) {
  for (let row = 2; row <= last; row += 1) {
    sheet.getCell(row, column).dataValidation = {
      type: "list", allowBlank: true, formulae: [range],
      showErrorMessage: true, errorStyle: strict ? "stop" : "warning",
      errorTitle: "Not in the list", error: "Pick from the list, or check the spelling.",
    }
  }
}

/** Header row: bold, filled, frozen, with a note per column. */
export function styleHeader(sheet: Worksheet, notes: Record<number, string> = {}) {
  const header = sheet.getRow(1)
  header.font = { bold: true, color: { argb: "FFFFFFFF" } }
  header.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF0F766E" } }
  header.alignment = { vertical: "middle", wrapText: true }
  header.height = 30
  Object.entries(notes).forEach(([col, note]) => { sheet.getCell(1, Number(col)).note = note })
  sheet.views = [{ state: "frozen", ySplit: 1 }]
}

/** A read-only looking cell (grey): book figures the user should not type over. */
export function greyCell(sheet: Worksheet, row: number, col: number) {
  const cell = sheet.getCell(row, col)
  cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FFF1F5F9" } }
  cell.font = { color: { argb: "FF475569" } }
}

export function cellText(value: unknown): string {
  if (value == null) return ""
  if (value instanceof Date) return value.toISOString().slice(0, 10)
  if (typeof value === "object") {
    const v = value as any
    if (Array.isArray(v.richText)) return v.richText.map((part: any) => part.text).join("").trim()
    if ("result" in v) return cellText(v.result)
    if ("text" in v) return String(v.text ?? "").trim()
    if ("error" in v) return ""
  }
  return String(value).trim()
}

/** Rows of a sheet as text cells (1-based columns → 0-based array), header row left out, blank rows dropped. */
export async function readSheet(file: File, preferred?: string): Promise<{ sheet: string; rows: string[][] }> {
  const ExcelJS = await import("exceljs")
  const workbook = new ExcelJS.Workbook()
  await workbook.xlsx.load(await file.arrayBuffer())
  const sheet = (preferred && workbook.getWorksheet(preferred)) || workbook.worksheets.find((ws) => ws.state !== "hidden" && ws.state !== "veryHidden") || workbook.worksheets[0]
  if (!sheet) return { sheet: "", rows: [] }
  const rows: string[][] = []
  sheet.eachRow({ includeEmpty: false }, (row, number) => {
    if (number === 1) return
    const cells: string[] = []
    for (let col = 1; col <= Math.max(row.cellCount, 12); col += 1) cells.push(cellText(row.getCell(col).value))
    if (cells.some(Boolean)) rows.push(cells)
  })
  return { sheet: sheet.name, rows }
}
