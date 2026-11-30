// 30 Nov: Stock balances, Excel of the rows on screen (the filters applied), one unit column per row.
import type { RegisterRow } from "@/hooks/use-stock-register"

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

const LOW_WORD = { CRITICAL: "Below safety stock", WARNING: "Below reorder" } as const

export async function exportBalances(rows: RegisterRow[], opts: { title: string; filterLine: string; plantName: (id: string) => string; showPlant: boolean; fileStem: string }) {
  const ExcelJS = await import("exceljs")
  const workbook = new ExcelJS.Workbook()
  const sheet = workbook.addWorksheet("Stock balances")
  sheet.addRow([opts.title]).font = { bold: true, size: 13 }
  sheet.addRow([opts.filterLine])
  sheet.addRow([])
  const columns: Array<{ head: string; width: number; value: (r: RegisterRow) => string | number | null; fmt?: string }> = [
    ...(opts.showPlant ? [{ head: "Plant", width: 14, value: (r: RegisterRow) => opts.plantName(r.plant_id) }] : []),
    { head: "Code", width: 18, value: (r) => r.item_code },
    { head: "Material", width: 40, value: (r) => r.name },
    { head: "Grade", width: 18, value: (r) => r.grade || "" },
    { head: "GSM", width: 8, value: (r) => r.gsm ?? null, fmt: "0" },
    { head: "Type", width: 15, value: (r) => r.type_label },
    { head: "Unit", width: 7, value: (r) => r.unit },
    { head: "On hand", width: 13, value: (r) => r.on_hand, fmt: "#,##0.0" },
    { head: "Usable / available", width: 15, value: (r) => r.usable, fmt: "#,##0.0" },
    { head: "Reserved", width: 12, value: (r) => r.reserved, fmt: "#,##0.0" },
    { head: "QC pending", width: 12, value: (r) => r.qc_pending, fmt: "#,##0.0" },
    { head: "On hold", width: 12, value: (r) => r.hold, fmt: "#,##0.0" },
    { head: "Value ₹", width: 15, value: (r) => (r.value_inr > 0 ? r.value_inr : null), fmt: "#,##0.00" },
    { head: "Rate ₹ per unit", width: 13, value: (r) => r.unit_rate, fmt: "#,##0.00" },
    { head: "No-cost qty", width: 12, value: (r) => (r.no_cost_qty > 0 ? r.no_cost_qty : null), fmt: "#,##0.0" },
    { head: "Reels", width: 8, value: (r) => r.reels || null, fmt: "0" },
    { head: "Coils / rolls", width: 10, value: (r) => r.coils || null, fmt: "0" },
    { head: "Lots / boxes", width: 10, value: (r) => r.lots || null, fmt: "0" },
    { head: "Reorder level", width: 13, value: (r) => r.reorder_level, fmt: "#,##0.0" },
    { head: "Low stock", width: 18, value: (r) => (r.low ? LOW_WORD[r.low] : "") },
    { head: "Use a day (30 days)", width: 14, value: (r) => (r.use_per_day > 0 ? r.use_per_day : null), fmt: "#,##0.0" },
    { head: "Days of cover", width: 12, value: (r) => r.cover_days, fmt: "0.0" },
    {
      head: "Last movement",
      width: 14,
      value: (r) => (r.last_movement_at ? new Date(r.last_movement_at).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" }) : ""),
    },
  ]
  sheet.addRow(columns.map((c) => c.head)).font = { bold: true }
  for (const row of rows) sheet.addRow(columns.map((c) => c.value(row)))
  columns.forEach((c, index) => {
    const col = sheet.getColumn(index + 1)
    col.width = c.width
    if (c.fmt) col.numFmt = c.fmt
  })
  sheet.views = [{ state: "frozen", ySplit: 4 }]
  sheet.addRow([])
  sheet.addRow(["Quantities are in each row's own unit; kg and pcs are never added together."])
  const buffer = await workbook.xlsx.writeBuffer()
  save(new Blob([buffer], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), `${opts.fileStem}.xlsx`)
}
