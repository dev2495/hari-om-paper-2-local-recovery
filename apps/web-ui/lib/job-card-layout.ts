/**
 * Job card layout as a setting (30 Nov 2026, plan section 9). The production service keeps one versioned layout
 * per plant and normalises every save (src/job_card_layout.py); this file has the types, the field labels in
 * English and Hindi, the client preset as the fallback, the row limits and the one-sheet height check (a copy of
 * the server's, so the settings page can warn before saving), and the API calls.
 */
import { api } from "./api"

export type HeaderField =
  | "date" | "customer" | "denier" | "vendor" | "mandrel" | "mandrel_od" | "lot_no" | "size" | "weight" | "cs"
  | "colour" | "qty" | "bamboo_count" | "pcs_per_bamboo" | "order_no" | "due_date" | "spec_no" | "machine" | "blank"
export type BoxSize = "S" | "M" | "L" | "XL"
export type BoxAlign = "LEFT" | "CENTER" | "RIGHT"
export type BoxWrite = "NONE" | "SMALL" | "LARGE"
/** One header box. Text options (client 8 Dec 2026) are stored only when they differ from the default. */
export type HeaderBox = { field: HeaderField; label?: string; size?: BoxSize; align?: BoxAlign; bold?: boolean; write?: BoxWrite }
export type BackBlock =
  | "size_strip" | "paper" | "wet_dry" | "adhesive" | "parchment" | "notch_packing" | "drawing" | "dispatch" | "bamboo_allowance"
export type JobCardLayoutConfig = {
  schema: number
  header: HeaderBox[]
  reading_ranges: "BLANK" | "PRINT"
  combination: "EMPTY" | "RECIPE" | "RECIPE_ADHESIVE"
  rows: { winder: number; oven: number; process: number }
  run_rows: { winder: number; process: number }
  dispatch: "FRONT" | "BACK" | "OFF"
  stage_close: boolean
  back_blocks: Record<BackBlock, boolean>
  language: "EN_HI" | "EN"
}
export type JobCardLayoutVersion = {
  plant_id: string
  version: number
  preset_key?: string | null
  config: JobCardLayoutConfig
  note?: string | null
  created_by?: string | null
  created_by_name?: string | null
  created_at?: string | null
  stored: boolean
  summary?: string
}
export type LayoutPreset = { key: string; name: string; config: JobCardLayoutConfig }
export type LayoutPageData = {
  scope_all: boolean
  read_only: boolean
  plant_id?: string
  live?: JobCardLayoutVersion
  plants?: JobCardLayoutVersion[]
  presets: LayoutPreset[]
  header_fields: HeaderField[]
  row_limits: Record<"winder" | "oven" | "process", [number, number]>
}

export const HEADER_FIELD_LABELS: Record<HeaderField, { en: string; hi: string }> = {
  date: { en: "Date", hi: "तारीख" },
  customer: { en: "Customer", hi: "कस्टमर" },
  denier: { en: "Denier", hi: "डेनियर" },
  vendor: { en: "Vendor", hi: "वेंडर" },
  mandrel: { en: "Mandrel", hi: "मैंड्रिल" },
  mandrel_od: { en: "Mandrel OD", hi: "मैंड्रिल साइज़" },
  lot_no: { en: "Lot No.", hi: "लॉट नंबर" },
  size: { en: "Size", hi: "साइज़" },
  weight: { en: "Weight", hi: "वज़न" },
  cs: { en: "C.S", hi: "सी.एस." },
  colour: { en: "Colour", hi: "रंग" },
  qty: { en: "Qty", hi: "क्वांटिटी" },
  bamboo_count: { en: "No. of bamboos", hi: "बैम्बू की संख्या" },
  pcs_per_bamboo: { en: "Pcs / Bamboo", hi: "पीस / बैम्बू" },
  order_no: { en: "Order no.", hi: "ऑर्डर नंबर" },
  due_date: { en: "Due date", hi: "ड्यू डेट" },
  spec_no: { en: "Spec no.", hi: "स्पेक नंबर" },
  machine: { en: "Machine", hi: "मशीन" },
  blank: { en: "Blank box", hi: "" },
}
export const HEADER_FIELD_ORDER = Object.keys(HEADER_FIELD_LABELS) as HeaderField[]

export const BACK_BLOCK_LABELS: Record<BackBlock, string> = {
  size_strip: "Size strip",
  paper: "Paper",
  wet_dry: "Wet/dry ID-OD",
  adhesive: "Adhesive",
  parchment: "Parchment",
  notch_packing: "Notch & packing",
  drawing: "Drawing",
  dispatch: "Dispatch",
  bamboo_allowance: "Bamboo allowance",
}
export const BACK_BLOCK_ORDER = Object.keys(BACK_BLOCK_LABELS) as BackBlock[]

export const ROW_LIMITS = { winder: [2, 8], oven: [2, 6], process: [2, 8] } as const

// Header box text options, the same as production-service job_card_layout.
export const BOX_SIZE_PT: Record<BoxSize, number> = { S: 9, M: 11, L: 13, XL: 16 }
export const BOX_WRITE_MM: Record<BoxWrite, number> = { NONE: 0, SMALL: 8, LARGE: 14 }
const BOX_SIZE_EXTRA_MM: Record<BoxSize, number> = { S: 0, M: 0, L: 1, XL: 2.5 }
const HEADER_SPARE_MM = 4
/** The lot box keeps room to write by hand unless the layout says otherwise. */
export const defaultWrite = (field: HeaderField): BoxWrite => (field === "lot_no" ? "SMALL" : "NONE")
export const boxSize = (box: HeaderBox): BoxSize => (box.size && BOX_SIZE_PT[box.size] ? box.size : "M")
export const boxAlign = (box: HeaderBox): BoxAlign => (box.align === "CENTER" || box.align === "RIGHT" ? box.align : "LEFT")
export const boxWrite = (box: HeaderBox): BoxWrite => (box.write && box.write in BOX_WRITE_MM ? box.write : defaultWrite(box.field))
export const boxBold = (box: HeaderBox) => box.bold !== false
/** Keeps only the options that differ from the default, like the server does. */
export function cleanBox(box: HeaderBox): HeaderBox {
  const out: HeaderBox = { field: box.field }
  if (box.label && box.label.trim()) out.label = box.label.slice(0, LABEL_MAX)
  if (boxSize(box) !== "M") out.size = boxSize(box)
  if (boxAlign(box) !== "LEFT") out.align = boxAlign(box)
  if (!boxBold(box)) out.bold = false
  if (boxWrite(box) !== defaultWrite(box.field)) out.write = boxWrite(box)
  return out
}
function headerExtraMm(config: JobCardLayoutConfig) {
  let extra = 0
  for (const start of [0, 6]) {
    let rowExtra = 0
    for (const box of config.header.slice(start, start + 6)) {
      rowExtra = Math.max(rowExtra, Math.max(0, (BOX_WRITE_MM[boxWrite(box)] ? BOX_WRITE_MM[boxWrite(box)] + 0.8 : 0) - HEADER_SPARE_MM) + BOX_SIZE_EXTRA_MM[boxSize(box)])
    }
    extra += rowExtra
  }
  return extra
}
export const LABEL_MAX = 30

/** The client preset ("Client design (Nov 2026)"): what a plant prints until it saves a layout. */
export const CLIENT_LAYOUT: JobCardLayoutConfig = {
  schema: 1,
  header: (["date", "customer", "denier", "vendor", "mandrel", "lot_no", "size", "weight", "cs", "colour", "qty", "bamboo_count"] as HeaderField[]).map((field) => ({ field })),
  reading_ranges: "BLANK",
  combination: "EMPTY",
  rows: { winder: 5, oven: 3, process: 5 },
  run_rows: { winder: 3, process: 2 },
  dispatch: "BACK",
  stage_close: true,
  back_blocks: { size_strip: true, paper: true, wet_dry: true, adhesive: true, parchment: true, notch_packing: true, drawing: true, dispatch: true, bamboo_allowance: false },
  language: "EN_HI",
}

// Front height in mm, the same model as production-service job_card_layout.front_height_mm.
const FRONT_BUDGET_MM = 287 / 0.9
export function frontHeightMm(config: JobCardLayoutConfig) {
  let total = 134.5 + headerExtraMm(config)
  if (config.reading_ranges === "PRINT") total += 12.4
  if (config.dispatch === "FRONT") total += 35.8
  if (!config.stage_close) total -= 7
  total += 7 * config.rows.winder + 7.2 * config.rows.oven + 8.2 * config.rows.process
  total += 7.6 * ((config.run_rows?.winder || 0) + (config.run_rows?.process || 0))
  return Math.round(total * 10) / 10
}
export function fitsOneSheet(config: JobCardLayoutConfig) {
  return frontHeightMm(config) <= FRONT_BUDGET_MM
}
/** The highest reading-row count each stage can take with the other choices as they are. */
export function maxRowsFor(config: JobCardLayoutConfig, stage: "winder" | "oven" | "process") {
  let best: number = ROW_LIMITS[stage][0]
  for (let rows = ROW_LIMITS[stage][0]; rows <= ROW_LIMITS[stage][1]; rows += 1) {
    if (fitsOneSheet({ ...config, rows: { ...config.rows, [stage]: rows } })) best = rows
  }
  return best
}

/** A config the print can always read: missing parts from the client preset (the server stores normalised ones). */
export function withDefaults(config: Partial<JobCardLayoutConfig> | null | undefined): JobCardLayoutConfig {
  const value = config || {}
  const header = Array.from({ length: 12 }, (_, index) => {
    const box = Array.isArray(value.header) ? value.header[index] : undefined
    return box && HEADER_FIELD_LABELS[box.field as HeaderField] ? cleanBox({ ...box, field: box.field as HeaderField, ...(box.label ? { label: String(box.label) } : {}) }) : CLIENT_LAYOUT.header[index]
  })
  return {
    ...CLIENT_LAYOUT,
    ...value,
    header,
    rows: { ...CLIENT_LAYOUT.rows, ...(value.rows || {}) },
    run_rows: { ...CLIENT_LAYOUT.run_rows, ...(value.run_rows || {}) },
    back_blocks: { ...CLIENT_LAYOUT.back_blocks, ...(value.back_blocks || {}), dispatch: (value.dispatch || CLIENT_LAYOUT.dispatch) === "BACK" },
  } as JobCardLayoutConfig
}

/** The settings page hands its unsaved draft to the print page through the browser (Preview PDF). */
export const draftStorageKey = (plantId: string) => `hariom_jc_layout_draft:${plantId}`
export function writeLayoutDraft(plantId: string, config: JobCardLayoutConfig, baseVersion: number) {
  try { window.localStorage.setItem(draftStorageKey(plantId), JSON.stringify({ config, baseVersion, savedAt: Date.now() })) } catch { /* optional */ }
}
export function readLayoutDraft(plantId: string): { config: JobCardLayoutConfig; baseVersion: number } | null {
  try {
    const raw = window.localStorage.getItem(draftStorageKey(plantId))
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed?.config ? { config: withDefaults(parsed.config), baseVersion: Number(parsed.baseVersion || 1) } : null
  } catch {
    return null
  }
}

const plantHeader = (plantId?: string) => (plantId ? { headers: { "X-Plant-ID": plantId } } : undefined)
export const jobCardLayoutApi = {
  get: (plantId?: string) => api.get<LayoutPageData>("/api/production/job-card-layout", plantHeader(plantId)).then((r) => r.data),
  versions: (plantId?: string) =>
    api.get<{ plant_id: string; live_version: number; versions: JobCardLayoutVersion[] }>("/api/production/job-card-layout/versions", plantHeader(plantId)).then((r) => r.data),
  save: (body: { config: JobCardLayoutConfig; base_version: number; preset_key?: string | null; note?: string }, plantId?: string) =>
    api.post<{ live: JobCardLayoutVersion; notes: string[] }>("/api/production/job-card-layout", body, plantHeader(plantId)).then((r) => r.data),
  printFacts: (jobCardId: string, plantId?: string) =>
    api.get<JobCardPrintFacts>(`/api/production/job-cards/${encodeURIComponent(jobCardId)}/print-facts`, plantHeader(plantId)).then((r) => r.data),
}

export type MoistureBand = { min: number | null; max: number | null; mid: number | null; source: string } | null
export type JobCardPrintFacts = {
  job_card_id: string
  plant_id: string
  header: {
    date: string; customer: string; denier: string; vendor: string; vendor_source: string | null; mandrel: string; mandrel_code: string
    mandrel_od_mm: number | null; mandrel_od: string; lot_no: string; job_card_no: string; size: string; weight_g: number | null
    cs_kgf: number | null; colour: string; qty_pcs: number | null; bamboo_count: number | null; pcs_per_bamboo: number | null
    order_no: string; due_date: string; spec_no: string; machine_id: string
  }
  back: {
    size_strip: { mandrel: string; id_mm: number | null; od_mm: number | null; length_mm: number | null; dry_weight_g: number | null; cs_kgf: number | null; thickness_mm: number | null; moisture_loss_pct: number | null; pcs_per_bamboo: number | null }
    paper: {
      rows: Array<{ paper_id: string; code: string; variety: string; gsm: number | null; ply_bond: number | null; bulk: number | null; plies: number | null; weight_g: number | null }>
      paper_count: number; total_plies: number | null; total_gsm: number | null; total_weight_g: number | null; notes: string[]
    }
    wet_dry: {
      wet: { id_mm: number | null; od_mm: number | null; moisture: MoistureBand }
      dry: { id_mm: number | null; od_mm: number | null; moisture: MoistureBand }
      moisture_loss_pct: number | null; dry_weight_g: number | null; wet_weight_g: number | null
    }
    adhesive: { rows: Array<{ code: string; name: string; ratio_pct: number | null; weight_g: number | null }>; total_ratio_pct: number | null; total_weight_g: number | null }
    parchment: { colour: string; bamboo_length_mm: number | null; tube_length_mm: number | null; dry_basis_g: number | null }
    tooling: { notch_type: string; blade: string; holder: string; direction: string; notch_tool: string; distance_mm: number | null; depth_mm: number | null; v_flat: string; punch: string }
    packing: { box: string; qty_per_box: number | null; plastic: string; plastic_per_box: number | null; plastic_weight_per_box_kg: number | null; fadda: string; fadda_per_box: number | null; bopp: boolean | null }
    drawing: { notch_type: string; direction: string; distance_mm: number | null; depth_mm: number | null; tube_length_mm: number | null; od_mm: number | null }
    weight_table: { wet: { weight_g: number | null; moisture: MoistureBand; cs_kgf: number | null }; dry: { weight_g: number | null; moisture: MoistureBand; cs_kgf: number | null } }
    bamboo_allowance: { usable_length_mm: number | null; finished_length_mm: number | null; trim_length_mm: number | null; finished_wet_g: number | null; finished_dry_g: number | null; trim_wet_g: number | null; trim_dry_g: number | null }
    footer: { spec_no: string; version: string; date: string; last_updated: string; status: string; job_card_no: string }
  }
  front_totals: { paper_g: number | null; adhesive_g: number | null }
  notes: string[]
  layout: JobCardLayoutVersion
}
