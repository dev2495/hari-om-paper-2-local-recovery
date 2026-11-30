// 30 Nov 2026 Reports R0: Excel of the table on screen, with the period and plant in the file name and on top
// of the sheet (exceljs is already in the app; loaded only when someone presses Excel).

export type ExcelColumn<T> = {
  head: string
  width?: number
  value: (row: T) => string | number | null | undefined
  /** Excel number format: "#,##0" (pcs, kg), "#,##0.00" (₹), "0.0%"… */
  fmt?: string
}

export type ExcelSheet<T> = { name: string; columns: Array<ExcelColumn<T>>; rows: T[] }

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement("a")
  anchor.href = url
  anchor.download = name
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "report"

/** "sales-plant-a-2026-11-01-to-2026-11-30.xlsx". */
export function excelFileName(report: string, plant: string, from: string, to: string) {
  return `${slug(report)}-${slug(plant)}-${from}${to && to !== from ? `-to-${to}` : ""}.xlsx`
}

/**
 * One workbook, one sheet per table. The first rows say the report, the plant, the period and when it was
 * made, so a printed or mailed sheet still says what it is.
 */
export async function exportReportExcel(opts: {
  report: string
  plant: string
  from: string
  to: string
  /** "1–30 Nov 2026". */
  periodLabel: string
  sheets: Array<ExcelSheet<any>>
}) {
  const ExcelJS = await import("exceljs")
  const workbook = new ExcelJS.Workbook()
  const made = new Date().toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false })
  for (const sheetSpec of opts.sheets) {
    const sheet = workbook.addWorksheet(sheetSpec.name.slice(0, 31))
    sheet.addRow([`${opts.report} · ${sheetSpec.name}`]).font = { bold: true, size: 13 }
    sheet.addRow([`${opts.plant} · ${opts.periodLabel} · made ${made} IST`])
    sheet.addRow([])
    const header = sheet.addRow(sheetSpec.columns.map((column) => column.head))
    header.font = { bold: true }
    header.eachCell((cell) => {
      cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FFF1F3F6" } }
    })
    sheetSpec.columns.forEach((column, index) => {
      const col = sheet.getColumn(index + 1)
      col.width = column.width || Math.max(10, column.head.length + 2)
      if (column.fmt) col.numFmt = column.fmt
    })
    for (const row of sheetSpec.rows) sheet.addRow(sheetSpec.columns.map((column) => column.value(row) ?? null))
    sheet.views = [{ state: "frozen", ySplit: 4 }]
  }
  const buffer = await workbook.xlsx.writeBuffer()
  save(new Blob([buffer], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), excelFileName(opts.report, opts.plant, opts.from, opts.to))
}
