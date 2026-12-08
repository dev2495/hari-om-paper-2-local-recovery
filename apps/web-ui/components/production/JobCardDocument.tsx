"use client"

import { NotchDiagramPanel } from "@/components/specs/NotchDiagramPanel"
import { JobCardBack } from "@/components/production/print/JobCardBack"
import { BOX_SIZE_PT, BOX_WRITE_MM, CLIENT_LAYOUT, HEADER_FIELD_LABELS, boxAlign, boxBold, boxSize, boxWrite, jobCardLayoutApi, readLayoutDraft, withDefaults, type JobCardLayoutConfig } from "@/lib/job-card-layout"
import Link from "next/link"
import { ArrowLeftRight, CheckCircle2, ExternalLink, Printer, Save, Smartphone } from "lucide-react"
import { QRCodeSVG } from "qrcode.react"
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react"

import { useApp } from "@/context/AppContext"
import { useAuth } from "@/context/AuthContext"
import { usePeopleVersion } from "@/hooks/use-people"
import { personLabel } from "@/lib/people"
import { useIssueToolAsset, useReelIssues, useToolAssets } from "@/hooks/use-inventory"
import { useEmployees, useMandrels, useParchmentVendors, useShifts } from "@/hooks/use-master-data"
import { colourWithoutVendor, vendorNamesOf } from "@/lib/parchment-colour"
import { displayPlantScope } from "@/lib/plant-scope"
import { buildProductionEntryUrl } from "@/lib/app-url"
import { useCardPlantFallback } from "@/hooks/use-card-plant"
import {
  useCompleteStageEntry,
  useCompleteStagesBatch,
  useMachines,
  usePlanningJobCard,
  useSaveStageDraft,
} from "@/hooks/use-production"
import { ContinuousJobCard } from "./ContinuousJobCard"
import { BatchEntrySwitch, OldFormDrafts } from "./BatchEntrySwitch"
import { CardPlanPanel } from "./CardPlanPanel"
import { SeasonPrintLog, compactLimit } from "./SeasonPrintLog"
import { DraftRestoredBar, draftKey, draftKeysFor, readDraft, removeDraft, writeDraft } from "./card/draft"
import { entryApiForPlant } from "@/lib/season-api"
import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { StageQcFields } from "@/components/qc/StageQcFields"
import { describeApiError } from "@/lib/api-error"
import { EMPTY_REASON, ReasonPicker, reasonComplete, reasonProblem, type ReasonValue } from "@/components/reasons"
import { canonicalShift } from "@/lib/shift"
import {
  collectStageQualityChecks,
  formatAllowedRange,
  inspectionFrozenRules,
  inspectionProfileRevision,
  type QcParameterRule,
  type QcStageKey,
} from "@/lib/qc-measurement"

type DocumentMode = "view" | "print" | "supervisor"
type StageName = "SLITTING" | "WINDER" | "OVEN" | "PROCESS" | "PACKING" | "QC" | "DISPATCH"

const STAGES: StageName[] = ["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING", "QC", "DISPATCH"]
// Stages in plain words for the floor ("Winding", "Final QC"), never the codes.
const STAGE_NAME: Record<string, string> = { SLITTING: "Slitting", WINDER: "Winding", OVEN: "Oven", PROCESS: "Process", PACKING: "Packing", QC: "Final QC", DISPATCH: "Dispatch" }
const stageWord = (stage: string) => STAGE_NAME[String(stage || "").toUpperCase()] || String(stage || "")
const PLANNER_GATED_STAGES: StageName[] = ["SLITTING", "WINDER", "OVEN", "PROCESS"]
const STAGES_REQUIRING_SHIFT: StageName[] = ["WINDER", "PROCESS"]
const LATE_ENTRY_THRESHOLD_HOURS = 6
function padTwo(value: number) {
  return String(value).padStart(2, "0")
}

// "2026-09-25T08:30" (datetime-local, plant wall clock) -> ISO with this
// browser's offset, so the backend and books-guard read the card's own time.
function cardTimeToIso(value: any): string | undefined {
  const text = String(value || "").trim()
  if (!text) return undefined
  const parsed = new Date(text)
  if (!Number.isFinite(parsed.getTime())) return undefined
  const offsetMinutes = -parsed.getTimezoneOffset()
  const sign = offsetMinutes >= 0 ? "+" : "-"
  const absolute = Math.abs(offsetMinutes)
  return (
    `${parsed.getFullYear()}-${padTwo(parsed.getMonth() + 1)}-${padTwo(parsed.getDate())}` +
    `T${padTwo(parsed.getHours())}:${padTwo(parsed.getMinutes())}:00` +
    `${sign}${padTwo(Math.floor(absolute / 60))}:${padTwo(absolute % 60)}`
  )
}

// Backend timestamps are naive UTC; card text is local. Parse either safely.
function parseStageTime(value: any, naiveIsUtc = false): Date | null {
  const text = String(value || "").trim()
  if (!text) return null
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(text)
  const parsed = new Date(naiveIsUtc && !hasZone && text.includes("T") ? `${text}Z` : text)
  return Number.isFinite(parsed.getTime()) ? parsed : null
}

function formatStageTime(value: any, naiveIsUtc = false) {
  const parsed = parseStageTime(value, naiveIsUtc)
  if (!parsed) return ""
  return `${padTwo(parsed.getDate())}-${padTwo(parsed.getMonth() + 1)} ${padTwo(parsed.getHours())}:${padTwo(parsed.getMinutes())}`
}

// A plan date (YYYY-MM-DD) in Indian form: "28 Oct 2026".
function indianDay(value: any) {
  const text = String(value || "").slice(0, 10)
  const [y, m, d] = text.split("-").map(Number)
  if (!y || !m || !d) return ""
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })
}

// A stage close on the printed card in Indian form: "28 Oct, 5:50 pm".
function formatCloseTime(value: any) {
  const parsed = parseStageTime(value, true)
  if (!parsed) return ""
  const day = parsed.toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" })
  const time = parsed.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true, timeZone: "Asia/Kolkata" })
  return `${day}, ${time}`
}

function formatMinutes(minutes: any) {
  const value = Number(minutes)
  if (!Number.isFinite(value) || value < 0) return ""
  const rounded = Math.round(value)
  return `${Math.floor(rounded / 60)}h ${padTwo(rounded % 60)}m`
}

function cycleTimeFromCard(start: any, end: any) {
  const startDate = parseStageTime(start)
  const endDate = parseStageTime(end)
  if (!startDate || !endDate || endDate < startDate) return ""
  return formatMinutes((endDate.getTime() - startDate.getTime()) / 60000)
}

function computeHoursLate(endTimeValue: any): number {
  if (!endTimeValue) return 0
  const endDate = new Date(String(endTimeValue))
  if (!Number.isFinite(endDate.getTime())) return 0
  const diffMs = Date.now() - endDate.getTime()
  if (diffMs <= 0) return 0
  return diffMs / (1000 * 60 * 60)
}

type Props = {
  jobCardId?: string
  mode: DocumentMode
  materialPreparationOnly?: boolean
  /** Print with this layout instead of the plant's live one (Settings › Job card layout preview). */
  layoutOverride?: JobCardLayoutConfig
  /** The footer's "Layout v…" for the override, e.g. "3 (draft)". */
  layoutVersionLabel?: string
  /** Only the sheets: no toolbar, no plant notice (the settings page's live preview). */
  previewOnly?: boolean
}

/**
 * The link printed in the card's QR, always a full link the phone camera opens. The server's public
 * address (PUBLIC_APP_ORIGIN, sent as the snapshot's qr_value) wins over the address this browser uses,
 * so a card printed from a PC on an IP or an internal name still opens on every phone. A public address
 * set by hand on this browser still wins. Older snapshots carry a bare path, which is never printed.
 */
function printedEntryUrl(jobCardId: string, snapshotQr: unknown) {
  const fromServer = String(snapshotQr || "").trim()
  let override = ""
  try {
    override = typeof window !== "undefined" ? String(window.localStorage.getItem("hariom_public_app_url") || "").trim() : ""
  } catch {
    override = ""
  }
  if (!override && jobCardId && /^https?:\/\/[^/]+\/production\/entry\//i.test(fromServer) && fromServer.endsWith(`/production/entry/${jobCardId}`)) return fromServer
  return buildProductionEntryUrl(jobCardId)
}

function formatNumber(value: any, digits = 2) {
  if (value === null || value === undefined || value === "") return "-"
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  if (Number.isInteger(number)) return String(number)
  return number.toFixed(digits).replace(/\.?0+$/, "")
}

const printValue = formatNumber

// The sales order number people know (SO/26/10/208). sales_order_ref is only a short id hash
// (SO-2B773238), so it is the last fallback.
function salesOrderNoOf(card: any, header: any = {}) {
  return card?.sales_order?.order_no || card?.spec_snapshot?.sales_order_order_no || header?.sales_order_no || card?.sales_order_ref || ""
}

function formatYesNo(value: any) {
  const normalized = String(value ?? "").trim().toLowerCase()
  if (["true", "1", "yes", "y"].includes(normalized)) return "Yes"
  if (["false", "0", "no", "n"].includes(normalized)) return "No"
  return value ? String(value) : ""
}

function statusChipClass(status: string) {
  switch ((status || "").toUpperCase()) {
    case "COMPLETED":
      return "bg-signal-emerald-soft text-signal-emerald-ink border-signal-emerald-line"
    case "ASSIGNED":
      return "bg-signal-cyan-soft text-signal-cyan-ink border-signal-cyan-line"
    case "RUNNING":
      return "bg-signal-amber-soft text-signal-amber-ink border-signal-amber-line"
    default:
      return "bg-muted text-muted-foreground border-border"
  }
}

function blankWinderEntry() {
  return {
    winder_no: "",
    operator_name: "",
    supervisor_sign: "",
    qc_sign: "",
    start_time: "",
    end_time: "",
    cycle_time: "",
    shift_code: "",
    winding_meters_produced: "",
    accepted_winding_meters: "",
    reject_winding_meters: "",
    bamboo_count_produced: "",
    accepted_bamboo_count: "",
    reject_bamboo_count: "",
    reject_reason_code: "",
    dimension_readings: Array.from({ length: 4 }, () => ({
      height: "",
      id: "",
      od: "",
      weight: "",
      cs: "",
    })),
    qc_readings: {},
    qc_reasons: {},
    qc_sample_id: "",
  }
}

function blankSlittingEntry() {
  return {
    slitter_no: "",
    operator_name: "",
    supervisor_sign: "",
    qc_sign: "",
    start_time: "",
    end_time: "",
    cycle_time: "",
    shift_code: "",
    parent_reel_id: "",
    child_reel_ids_text: "",
    slit_output_weight_kg: "",
    trim_wastage_weight_kg: "",
  }
}

function blankOvenEntry() {
  return {
    oven_no: "",
    operator_name: "",
    supervisor_sign: "",
    qc_sign: "",
    start_time: "",
    end_time: "",
    cycle_time: "",
    shift_code: "",
    bamboo_count_in: "",
    bamboo_count_out: "",
    pre_oven_weight_kg: "",
    post_oven_weight_kg: "",
    moisture_before: "",
    moisture_after: "",
    pre_weight: "",
    post_weight: "",
    pre_moisture: "",
    post_moisture: "",
    qc_readings: {},
    qc_reasons: {},
    qc_sample_id: "",
    // The second weighed sample (at least 2 readings per check).
    qc_readings_2: {},
    qc_reasons_2: {},
    qc_sample_id_2: "",
  }
}

function blankProcessEntry() {
  return {
    process_line_no: "",
    operator_name: "",
    supervisor_sign: "",
    qc_sign: "",
    start_time: "",
    end_time: "",
    cycle_time: "",
    shift_code: "",
    produced_qty: "",
    process_qty: "",
    reject_qty: "",
    reject_reason: "",
    final_measurements: {
      id: "",
      od: "",
      height: "",
      weight: "",
      cs: "",
      notch_distance: "",
      notch_depth: "",
      moisture: "",
    },
    qc_readings: {},
    qc_reasons: {},
    qc_sample_id: "",
    // The second measured sample (at least 2 readings per check).
    qc_readings_2: {},
    qc_reasons_2: {},
    qc_sample_id_2: "",
  }
}

function blankPackingEntry() {
  return {
    packing_type: "",
    qty_per_bundle: "",
    total_packed_qty: "",
    fg_item_id: "",
    dispatch_date: "",
    dispatched_qty: "",
    pending_qty: "",
    supervisor_sign: "",
  }
}

function blankQcEntry() {
  return {
    inspector_name: "",
    qc_sign: "",
    sample_size: "",
    accepted_qty: "",
    hold_qty: "",
    disposition: "",
    release_reference: "",
  }
}

// Old-form Final QC (client 2026-10-28): the QC section takes the final specification readings itself —
// 2 samples of every limit on the card (I.D., O.D., length, weight, C.S.) — so the QC stage can close from
// the card (it used to fail "Final QC requires full spec readings" with nowhere to type them).
const FINAL_QC_FIELDS = [
  { code: "id", label: "I.D.", unit: "mm", lo: "id_min_mm", hi: "id_max_mm" },
  { code: "od", label: "O.D.", unit: "mm", lo: "od_min_mm", hi: "od_max_mm" },
  { code: "length", label: "Length", unit: "mm", lo: "length_min_mm", hi: "length_max_mm" },
  { code: "weight", label: "Weight", unit: "g", lo: "weight_min_g", hi: "weight_max_g" },
  { code: "cs", label: "C.S.", unit: "N", lo: "cs_min_n", hi: "cs_max_n" },
] as const
const FINAL_QC_SAMPLES = 2
function finalQcLimits(snapshot: any) {
  return FINAL_QC_FIELDS.map((f) => ({ ...f, min: snapshot?.[f.lo] ?? null, max: snapshot?.[f.hi] ?? null })).filter((f) => f.min != null || f.max != null)
}
function finalQcSamples(entry: any): Array<{ sample_id: string; readings: Record<string, string> }> {
  const rows = Array.isArray(entry?.final_samples) ? entry.final_samples : []
  return Array.from({ length: Math.max(FINAL_QC_SAMPLES, rows.length) }, (_, index) => ({ sample_id: rows[index]?.sample_id || `FQ-${index + 1}`, readings: { ...(rows[index]?.readings || {}) } }))
}

const OPTIONAL_QC_CODES = new Set(["pre_moisture", "post_moisture", "moisture"])
/**
 * Old-form Oven QC: two weighed samples, each before and after the oven (at least 2 readings per check, the
 * batch-entry rule, client 2026-10-18). Sample 1 is the card's own Oven readings; sample 2 is qc_readings_2.
 */
function ovenQcSamples(entry: any) {
  const first = collectStageQualityChecks("OVEN", entry)
  const firstId = String(first.sample_id || first.samples[0]?.sample_id || "OVEN-1")
  const secondId = String(entry?.qc_sample_id_2 || "").trim() || `${firstId}-2`
  const second = collectStageQualityChecks("OVEN", { qc_readings: entry?.qc_readings_2 || {}, qc_reasons: entry?.qc_reasons_2 || {}, qc_sample_id: secondId })
  // collectStageQualityChecks reads only the weights and moisture for Oven; checks such as C.S. that the card's
  // Oven QC also carries were dropped, so they are added from what was typed for each sample.
  const withOtherChecks = (checks: ReturnType<typeof collectStageQualityChecks>, typed: Record<string, any>, sampleId: string) => {
    const extra = Object.fromEntries(
      Object.entries(typed || {}).filter(([code, value]) => !["pre_weight", "post_weight", "pre_moisture", "post_moisture"].includes(code) && value !== "" && value != null && Number.isFinite(Number(value))).map(([code, value]) => [code, Number(value)]),
    )
    if (!Object.keys(extra).length) return checks.samples
    if (!checks.samples.length) return [{ sample_id: sampleId, readings: extra }]
    return checks.samples.map((sample, index) => (index === 0 ? { ...sample, readings: { ...sample.readings, ...extra } } : sample))
  }
  const firstSamples = withOtherChecks(first, entry?.qc_readings || {}, firstId)
  const secondSamples = withOtherChecks(second, entry?.qc_readings_2 || {}, secondId)
  return {
    first,
    samples: [...firstSamples, ...secondSamples],
    reasons: { ...(second.reasons || {}), ...(first.reasons || {}) },
    hasReadings: first.hasReadings || second.hasReadings || firstSamples.length + secondSamples.length > 0,
  }
}
/**
 * Old-form Process QC: two measured samples (at least 2 readings per check, as on batch-entry cards). Sample 1 is
 * the card's own Process readings (I.D. and O.D. included); sample 2 is qc_readings_2.
 */
function processQcSamples(entry: any) {
  const first = collectStageQualityChecks("PROCESS", entry)
  const firstId = String(first.sample_id || first.samples[0]?.sample_id || "P1")
  const secondId = String(entry?.qc_sample_id_2 || "").trim() || `${firstId}-2`
  const second = collectStageQualityChecks("PROCESS", { qc_readings: entry?.qc_readings_2 || {}, qc_reasons: entry?.qc_reasons_2 || {}, qc_sample_id: secondId })
  return {
    first,
    samples: [...first.samples, ...second.samples],
    reasons: { ...(second.reasons || {}), ...(first.reasons || {}) },
    hasReadings: first.hasReadings || second.hasReadings,
  }
}

/** Every QC sample an old-form stage save sends. */
function stageQcSamples(stage: "WINDER" | "OVEN" | "PROCESS", entry: any): Array<{ sample_id: string; readings: Record<string, any> }> {
  if (stage === "OVEN") return ovenQcSamples(entry).samples
  if (stage === "PROCESS") return processQcSamples(entry).samples
  return collectStageQualityChecks("WINDER", entry).samples
}

/** Required checks with fewer than 2 readings: this save's samples plus the stage's earlier inspections (QC page). */
function stageReadingsShort(stage: "WINDER" | "OVEN" | "PROCESS", profile: any, entry: any, inspections: any[]) {
  const rules: any[] = (profile?.stages?.[stage]?.parameters || []).filter((r: any) => (r.applicable === undefined || Boolean(r.applicable)) && !OPTIONAL_QC_CODES.has(String(r.code || r.parameter)))
  if (!rules.length) return []
  const seen = new Map<string, Set<string>>(rules.map((r: any) => [String(r.code || r.parameter), new Set<string>()]))
  const absorb = (key: string, readings: Record<string, any>) => seen.forEach((keys, code) => (readings?.[code] != null && String(readings[code]).trim() !== "" ? keys.add(key) : undefined))
  stageQcSamples(stage, entry).forEach((sample, index) => absorb(sample.sample_id ? `s:${String(sample.sample_id).trim().toUpperCase()}` : `r:${index}`, sample.readings))
  inspections
    .filter((row: any) => String(row?.stage_type || "").toUpperCase() === stage && row?.evaluation?.workflow_status !== "SUPERSEDED")
    .forEach((row: any) => absorb(row.sample_id ? `s:${String(row.sample_id).trim().toUpperCase()}` : `i:${row.id}`, row.readings || {}))
  return rules
    .map((r: any) => ({ label: String(r.label || r.code), have: seen.get(String(r.code || r.parameter))?.size || 0 }))
    .filter((row) => row.have < 2)
}

function blankDispatchEntry() {
  return {
    dispatch_request_id: "",
    dispatch_line_ref: "",
    dispatch_qty: "",
    vehicle_no: "",
    dispatch_date: "",
  }
}

function normalizeStageEntry(stage: StageName, entry: any) {
  const source = entry && typeof entry === "object" ? entry : {}
  if (stage === "SLITTING") {
    return { ...blankSlittingEntry(), ...source }
  }
  if (stage === "WINDER") {
    const base = blankWinderEntry()
    const rows = Array.isArray(source.dimension_readings) ? source.dimension_readings : []
    return {
      ...base,
      ...source,
      dimension_readings: Array.from({ length: Math.max(4, rows.length || 0) }, (_, index) => {
        const row = rows[index] || {}
        return {
          ...base.dimension_readings[0],
          ...row,
          height: row.height ?? row.length ?? "",
        }
      }),
      qc_readings: source.qc_readings || {},
      qc_reasons: source.qc_reasons || {},
    }
  }
  if (stage === "OVEN") {
    return {
      ...blankOvenEntry(),
      ...source,
      pre_weight: source.pre_weight ?? "",
      post_weight: source.post_weight ?? "",
      pre_moisture: source.pre_moisture ?? source.moisture_before ?? "",
      post_moisture: source.post_moisture ?? source.moisture_after ?? "",
      pre_oven_weight_kg: source.pre_oven_weight_kg ?? "",
      post_oven_weight_kg: source.post_oven_weight_kg ?? "",
      qc_readings: source.qc_readings || {},
      qc_reasons: source.qc_reasons || {},
    }
  }
  if (stage === "PROCESS") {
    const measurements = source.final_measurements || {}
    return {
      ...blankProcessEntry(),
      ...source,
      final_measurements: {
        ...blankProcessEntry().final_measurements,
        ...measurements,
        height: measurements.height ?? measurements.length ?? "",
      },
      qc_readings: source.qc_readings || {},
      qc_reasons: source.qc_reasons || {},
    }
  }
  if (stage === "QC") {
    return { ...blankQcEntry(), ...source }
  }
  if (stage === "DISPATCH") {
    return { ...blankDispatchEntry(), ...source }
  }
  return { ...blankPackingEntry(), ...source }
}

function firstMachineId(stages: any[]) {
  return stages.find((stage) => stage.machine_id)?.machine_id || null
}

function firstOpenSegment(segments: any[], stage: StageName) {
  const rows = segments
    .filter((segment: any) => segment.stage_type === stage && segment.status !== "COMPLETED" && segment.status !== "CANCELLED")
    .sort((a: any, b: any) => Number(a.segment_no || 1) - Number(b.segment_no || 1) || Number(a.sequence_no || 1) - Number(b.sequence_no || 1))
  return rows[0] || null
}

function stageMachineField(stage: StageName): string | null {
  if (stage === "SLITTING") return "slitter_no"
  if (stage === "WINDER") return "winder_no"
  if (stage === "OVEN") return "oven_no"
  if (stage === "PROCESS") return "process_line_no"
  return null
}

function parseStageForms(card: any, machineLabelMap: Map<string, string>, defaultShift: string = "") {
  const rows = Array.isArray(card?.stages) ? card.stages : []
  const segments = Array.isArray(card?.stage_segments) ? card.stage_segments : []
  const forms: Record<string, any> = {}
  for (const stageName of STAGES) {
    const row = rows.find((candidate: any) => candidate.stage_type === stageName)
    const segment = firstOpenSegment(segments, stageName)
    const machineField = stageMachineField(stageName)
    const machineId = row?.machine_id || segment?.machine_id
    const machineLabel =
      machineId ? machineLabelMap.get(String(machineId)) || String(machineId).slice(0, 8) : ""
    const normalizedEntry = normalizeStageEntry(stageName, row?.entry_snapshot)
    const baseEntry = machineField && !normalizedEntry[machineField]
      ? { ...normalizedEntry, [machineField]: machineLabel }
      : { ...normalizedEntry }
    if (!baseEntry.shift_code) {
      const inheritedShift = row?.shift_code || segment?.shift_code || defaultShift || ""
      if (inheritedShift) {
        baseEntry.shift_code = String(inheritedShift)
      }
    }
    forms[stageName] = {
      segment_id: segment?.id || null,
      remarks: row?.remarks || "",
      override_reason: row?.actuals_snapshot?.override_reason || "",
      override: { code: row?.actuals_snapshot?.override_reason_code || "", note: row?.actuals_snapshot?.override_reason_note || "" },
      reel_issue_ids: Array.isArray(row?.reel_issue_ids) ? row.reel_issue_ids : [],
      entry_snapshot: baseEntry,
    }
  }
  return forms
}

function useMachineLabelMap() {
  const machinesQuery = useMachines()
  return useMemo(() => {
    const rows = Array.isArray(machinesQuery.data) ? machinesQuery.data : []
    return new Map(rows.map((row: any) => [String(row.id), row.name || row.code || row.id]))
  }, [machinesQuery.data])
}

function stageStatus(stages: any[], stage: StageName) {
  return stages.find((row: any) => row.stage_type === stage)?.status || "PLANNED"
}

function LabeledValue({
  label,
  value,
  className = "",
}: {
  label: string
  value: any
  className?: string
}) {
  return (
    <div className={`rounded-xl border border-border bg-card/90 px-3 py-3 shadow-sm ${className}`}>
      <div className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">{label}</div>
      <div className="mt-1 min-h-5 text-sm font-semibold text-foreground">{value || "-"}</div>
    </div>
  )
}

function StageMetric({
  label,
  value,
  detail,
  tone = "default",
}: {
  label: string
  value: any
  detail?: string
  tone?: "default" | "dark" | "soft"
}) {
  const toneClass =
    tone === "dark"
      ? "border-slate-900 bg-slate-950 text-white"
      : tone === "soft"
        ? "border-signal-cyan-line bg-signal-cyan-soft text-foreground"
        : "border-border bg-card text-foreground"
  const labelClass = tone === "dark" ? "text-white/70" : "text-muted-foreground"
  const detailClass = tone === "dark" ? "text-white/75" : "text-muted-foreground"
  return (
    <div className={`rounded-[1.2rem] border px-4 py-3 shadow-sm ${toneClass}`}>
      <div className={`text-[10px] font-semibold uppercase tracking-[0.16em] ${labelClass}`}>{label}</div>
      <div className="mt-2 text-lg font-semibold">{value || "-"}</div>
      {detail ? <div className={`mt-1 text-xs ${detailClass}`}>{detail}</div> : null}
    </div>
  )
}

function TextInput({
  value,
  onChange,
  type = "text",
  placeholder,
  rule,
  testId,
}: {
  value: any
  onChange: (value: string) => void
  type?: "text" | "number" | "date" | "datetime-local"
  placeholder?: string
  rule?: QcParameterRule | null
  testId?: string
}) {
  const band = readingBand(rule, value)
  const tone =
    band === "out"
      ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink"
      : band === "in"
        ? "border-signal-emerald-line bg-signal-emerald-soft/60 text-foreground"
        : "border-border bg-card/95 text-foreground"
  const hint = rule ? formatAllowedRange(rule) : ""
  return (
    <input
      type={type}
      value={value ?? ""}
      placeholder={placeholder ?? (rule && rule.applicable !== false && (rule.min != null || rule.max != null) ? rangePlaceholder(rule) : undefined)}
      title={hint || undefined}
      aria-invalid={band === "out" ? true : undefined}
      data-testid={testId}
      data-band={band}
      onChange={(event) => onChange(event.target.value)}
      className={`h-11 w-full rounded-2xl border px-3 text-sm font-medium shadow-sm ${tone}`}
    />
  )
}

/** "in" / "out" of the frozen allowed range, or "" when blank / no range. Display only — the server decides verdicts. */
function readingBand(rule: QcParameterRule | null | undefined, value: any): "" | "in" | "out" {
  if (!rule || rule.applicable === false || (rule.min == null && rule.max == null)) return ""
  const text = String(value ?? "").trim()
  if (!text) return ""
  const number = Number(text)
  if (!Number.isFinite(number)) return "out"
  if (rule.min != null && (rule.inclusive_min === false ? number <= Number(rule.min) : number < Number(rule.min))) return "out"
  if (rule.max != null && (rule.inclusive_max === false ? number >= Number(rule.max) : number > Number(rule.max))) return "out"
  return "in"
}

function rangePlaceholder(rule: QcParameterRule) {
  const unit = rule.unit ? ` ${rule.unit}` : ""
  if (rule.min != null && rule.max != null) return `${rule.min}–${rule.max}${unit}`
  if (rule.min != null) return `≥ ${rule.min}${unit}`
  return `≤ ${rule.max}${unit}`
}

function MatrixBlock({
  title,
  ranges,
}: {
  title: string
  ranges: any
}) {
  const rows = [
    { key: "id", label: "ID" },
    { key: "od", label: "OD" },
    { key: "length", label: "Length" },
    { key: "tube_weight", label: "Tube Weight" },
    { key: "cs", label: "CS" },
    { key: "moisture", label: "Moisture" },
    { key: "thickness", label: "Thickness" },
  ]

  return (
    <section className="border border-slate-800">
      <div className="border-b border-slate-800 bg-muted px-3 py-2 text-sm font-bold uppercase tracking-wide text-foreground">
        {title}
      </div>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="bg-muted text-left">
            <th className="border border-border px-2 py-2">Parameter</th>
            <th className="border border-border px-2 py-2">Avg</th>
            <th className="border border-border px-2 py-2">Min</th>
            <th className="border border-border px-2 py-2">Max</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const current = ranges?.[row.key] || {}
            return (
              <tr key={row.key}>
                <td className="border border-border px-2 py-2 font-semibold">{row.label}</td>
                <td className="border border-border px-2 py-2">{formatNumber(current.avg)}</td>
                <td className="border border-border px-2 py-2">{formatNumber(current.min)}</td>
                <td className="border border-border px-2 py-2">{formatNumber(current.max)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

export default function JobCardDocument({ jobCardId, mode, materialPreparationOnly = false, layoutOverride, layoutVersionLabel, previewOnly = false }: Props) {
  const { showToast } = useApp()
  const { user } = useAuth()
  // Re-render when the people directory arrives, so stage closes print names instead of logins.
  usePeopleVersion()
  const jobCardQuery = usePlanningJobCard(jobCardId)
  // Print: a card from another plant is found in the user's other plants and printed there.
  const printPlant = useCardPlantFallback(jobCardId, jobCardQuery, mode === "print")
  const allMachinesQuery = useMachines()
  const saveDraftMutation = useSaveStageDraft()
  const completeStageMutation = useCompleteStageEntry()
  const completeBatchMutation = useCompleteStagesBatch()
  const [wholeCard, setWholeCard] = useState(false)
  // Saving several stages at once (stage-outputs/batch) is for a plant supervisor, Admin or Owner; an Operator
  // fills one stage at a time, so the whole-card switch is not offered to them (it was refused with 403).
  // Denier is typed at release; Planner, plant supervisor, Owner and Admin can fill or fix it later from the print page.
  const canEditDenier = [user?.role, ...(user?.roles || [])].some((role) => ["Owner", "Admin", "Planner", "PlantManager"].includes(String(role)))
  const canSaveWholeCard = [user?.role, ...(user?.roles || [])].some((role) => ["Owner", "Admin", "PlantManager"].includes(String(role)))
  const [batchRequestId, setBatchRequestId] = useState<string | null>(null)
  const machineLabelMap = useMachineLabelMap()
  const mandrelsQuery = useMandrels()
  // The parchment colour prints as the master saved it, without its vendor (matched by name, 29 Nov 2026).
  const parchmentVendorsQuery = useParchmentVendors({ include_inactive: true })
  const parchmentVendorNames = useMemo(() => vendorNamesOf(parchmentVendorsQuery.data), [parchmentVendorsQuery.data])
  const colourName = (value: any) => colourWithoutVendor(value, parchmentVendorNames)
  const shiftsQuery = useShifts()
  const employeesQuery = useEmployees()
  const [stageForms, setStageForms] = useState<Record<string, any>>({})
  // Completing an old-form stage below plan (owner decisions 1 and 4): the server's message per stage, shown on
  // the form with a STAGE_SHORT_CLOSE reason picker until the stage saves.
  const [shortAsk, setShortAsk] = useState<Record<string, string>>({})
  // Optional third page with per-parameter QC evidence; the standard print is front + spec back.
  const [includeQcSheet, setIncludeQcSheet] = useState(false)
  useEffect(() => {
    if (typeof window !== "undefined" && new URLSearchParams(window.location.search).get("qc") === "1") setIncludeQcSheet(true)
  }, [])
  const [toolSelection, setToolSelection] = useState<Record<string, string>>({})
  const toolAssetsQuery = useToolAssets({ limit: 1000 })
  const issueToolMutation = useIssueToolAsset()
  const activeEmployees = useMemo(() => {
    const rows = Array.isArray(employeesQuery.data) ? employeesQuery.data : []
    return rows.filter((row: any) => row && (row.id ?? null) !== null && row.is_active !== false && row.active !== false)
  }, [employeesQuery.data])
  const employeesLoadFailed = Boolean(employeesQuery.isError)
  const userDefaultShift = (user as any)?.default_shift || ""
  // Production runs two shifts (SHIFT_A / SHIFT_B). Masters shift names ("A — Day 08:00–20:00")
  // label them; a master code like "A" never reaches the server as is (client 2026-10-25).
  const shiftOptions = useMemo(() => {
    const rows = Array.isArray(shiftsQuery.data) ? shiftsQuery.data : []
    return (["SHIFT_A", "SHIFT_B"] as const).map((code) => {
      const master = rows.find((row: any) => canonicalShift(row?.code || row?.shift_code) === code)
      const hours = master?.start_time && master?.end_time ? ` ${master.start_time}–${master.end_time}` : ""
      return { code, name: master ? `${master.name || master.code}${hours}` : code === "SHIFT_A" ? "Shift A" : "Shift B" }
    })
  }, [shiftsQuery.data])

  const card = jobCardQuery.data
  const documentSnapshot = card?.document_snapshot || {}
  const stages = Array.isArray(card?.stages) ? card.stages : []
  const stageSegments = Array.isArray(card?.stage_segments) ? card.stage_segments : []
  const winderStage = stages.find((stage: any) => stage.stage_type === "WINDER")
  const activeHoldCount = (card?.quality_holds || []).filter((hold: any) => String(hold?.status || "").toUpperCase() === "HOLD").length
  const carryForward = card?.carry_forward_suggestion || { suggested: false, remaining_qty: 0 }
  const incompleteUpstreamStages = ["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING", "QC"].filter((stage) => {
    if (stage === "SLITTING" && !card?.requires_slitting) return false
    const status = stageStatus(stages, stage as StageName)
    return status !== "COMPLETED"
  })
  const dispatchGateBlocked = incompleteUpstreamStages.length > 0 || activeHoldCount > 0
  const restrictedPhysicalStage =
    stages.find((stage: any) => {
      const actuals = stage?.actuals_snapshot || {}
      return (
        Boolean(actuals.quality_review_pending) ||
        String(actuals.stock_status || "").toUpperCase() === "QC_HOLD"
      )
    }) ||
    (activeHoldCount > 0
      ? stages.find((stage: any) => stage?.output_qty != null && Number(stage.output_qty) > 0)
      : undefined)
  const wipQty = Math.max(
    0,
    Number(documentSnapshot?.material_truth?.planned_output_qty || card?.planned_qty || 0) -
      Number(documentSnapshot?.material_truth?.dispatched_qty || 0),
  )

  const reelIssuesQuery = useReelIssues(
    mode === "supervisor"
      ? {
          status: "OPEN",
          issue_section: "WINDER_SECTION",
          limit: 30,
        }
      : undefined,
  )

  const mandrelLabelMap = useMemo(() => {
    const rows = Array.isArray(mandrelsQuery.data) ? mandrelsQuery.data : []
    return new Map(
      rows.map((row: any) => [
        row.id,
        row.mandrel_code ||
          row.code ||
          row.name ||
          (row.outer_diameter_mm ? formatNumber(row.outer_diameter_mm) : row.id),
      ]),
    )
  }, [mandrelsQuery.data])
  // Mandrel OD in mm from the master (client 2026-11-23: the job card shows the mandrel size, not its code).
  const mandrelOdMap = useMemo(() => {
    const rows = Array.isArray(mandrelsQuery.data) ? mandrelsQuery.data : []
    return new Map(rows.filter((row: any) => Number(row.outer_diameter_mm) > 0).map((row: any) => [String(row.id), Number(row.outer_diameter_mm)]))
  }, [mandrelsQuery.data])

  // Old-form drafts on the device (client 2026-10-28: "auto draft save at the time of job card filling"): what
  // is typed in a stage is kept per card and stage until that stage is saved, and comes back after a reload,
  // a closed tab or a refresh of the card ("Draft restored from 4:52 pm · Discard"). Never sent by itself.
  const keepDrafts = mode === "supervisor" && Boolean(card?.id) && card?.spec_snapshot?.entry_model !== "V2"
  const formBaseline = useRef<Record<string, string>>({})
  const latestForms = useRef<Record<string, any>>({})
  latestForms.current = stageForms
  const draftTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const draftShownFor = useRef<string | null>(null)
  const [oldDraftAt, setOldDraftAt] = useState<number | null>(null)
  const writeOldDrafts = useCallback(() => {
    if (!keepDrafts) return
    for (const stage of STAGES) {
      const key = draftKey("oldform", card?.id, stage)
      const form = latestForms.current[stage]
      if (!form || formBaseline.current[stage] === undefined) continue
      if (stageStatus(card?.stages || [], stage) === "COMPLETED") removeDraft(key)
      else if (JSON.stringify(form) !== formBaseline.current[stage]) writeDraft(key, form)
      else removeDraft(key)
    }
  }, [keepDrafts, card])
  const flushOldDrafts = useCallback(() => {
    if (!draftTimer.current) return
    clearTimeout(draftTimer.current)
    draftTimer.current = null
    writeOldDrafts()
  }, [writeOldDrafts])
  /** A stage saved on the server: its device draft is done with. */
  const forgetOldDraft = (stage: StageName) => {
    flushOldDrafts()
    removeDraft(draftKey("oldform", card?.id, stage))
    formBaseline.current[stage] = JSON.stringify(latestForms.current[stage])
  }

  useEffect(() => {
    if (card) {
      flushOldDrafts()
      const parsed = parseStageForms(card, machineLabelMap, userDefaultShift)
      formBaseline.current = Object.fromEntries(STAGES.map((stage) => [stage, JSON.stringify(parsed[stage])]))
      let restoredAt: number | null = null
      if (keepDrafts) {
        for (const stage of STAGES) {
          const key = draftKey("oldform", card.id, stage)
          if (stageStatus(card.stages || [], stage) === "COMPLETED") {
            removeDraft(key)
            continue
          }
          const saved = readDraft<any>(key)
          if (saved?.value) {
            parsed[stage] = saved.value
            restoredAt = Math.max(restoredAt || 0, saved.savedAt)
          }
        }
      }
      setStageForms(parsed)
      // The bar shows when the card opens with a draft; a later refresh keeps typed values without a new bar.
      if (draftShownFor.current !== String(card.id)) {
        draftShownFor.current = String(card.id)
        setOldDraftAt(restoredAt)
      } else if (!restoredAt) setOldDraftAt(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card, machineLabelMap, userDefaultShift])
  useEffect(() => {
    if (!keepDrafts) return
    if (draftTimer.current) clearTimeout(draftTimer.current)
    draftTimer.current = setTimeout(() => {
      draftTimer.current = null
      writeOldDrafts()
    }, 300)
  }, [stageForms, keepDrafts, writeOldDrafts])
  useEffect(() => {
    const hidden = () => {
      if (document.visibilityState === "hidden") flushOldDrafts()
    }
    window.addEventListener("pagehide", flushOldDrafts)
    document.addEventListener("visibilitychange", hidden)
    return () => {
      window.removeEventListener("pagehide", flushOldDrafts)
      document.removeEventListener("visibilitychange", hidden)
      flushOldDrafts()
    }
  }, [flushOldDrafts])
  const discardOldDrafts = () => {
    if (draftTimer.current) clearTimeout(draftTimer.current)
    draftTimer.current = null
    for (const key of draftKeysFor("oldform", card?.id)) removeDraft(key)
    if (card) {
      const parsed = parseStageForms(card, machineLabelMap, userDefaultShift)
      formBaseline.current = Object.fromEntries(STAGES.map((stage) => [stage, JSON.stringify(parsed[stage])]))
      setStageForms(parsed)
    }
    setOldDraftAt(null)
  }

  const availableReelIssues = useMemo(() => {
    const rows = Array.isArray(reelIssuesQuery.data) ? reelIssuesQuery.data : []
    return rows
  }, [reelIssuesQuery.data])

  const lineMachineId = documentSnapshot?.header?.line_machine_id || firstMachineId(stages)
  const lineMachineLabel =
    documentSnapshot?.header?.line_machine_label ||
    (lineMachineId ? machineLabelMap.get(String(lineMachineId)) : null) ||
    "-"
  const mandrelId = documentSnapshot?.header?.mandrel_id || documentSnapshot?.setup_tooling?.mandrel
  const mandrelLabel =
    documentSnapshot?.header?.mandrel_label ||
    documentSnapshot?.setup_tooling?.mandrel_label ||
    (mandrelId ? mandrelLabelMap.get(mandrelId) : null) ||
    "-"
  // "125.55 mm": the master OD, else read from the code, where P is the decimal point ("OD125P55-L1600" → 125.55).
  const mandrelSize = (() => {
    const fromMaster = mandrelId ? mandrelOdMap.get(String(mandrelId)) : undefined
    if (fromMaster) return `${Number(fromMaster.toFixed(3))} mm`
    const match = String(mandrelLabel || "").match(/OD\s*(\d+)(?:P(\d+))?/i)
    if (match) return `${Number(`${match[1]}.${match[2] || 0}`)} mm`
    return mandrelLabel
  })()
  const currentStage = (materialPreparationOnly ? "SLITTING" : card?.current_stage || "WINDER") as StageName
  const seasonalCard = card?.spec_snapshot?.entry_model === "V2" && !materialPreparationOnly
  // Seasonal cards: the printed card rows are the saved batch entries (one row per run, one reading row per sample).
  const seasonEntriesQuery = useQuery({
    queryKey: ["continuous-entries-print", card?.id],
    queryFn: async () => {
      const api = entryApiForPlant(String(card?.plant_id || ""))
      const all: any[] = []
      let offset = 0
      let total = 1
      while (offset < total && offset < 500) {
        const { data } = await api.list(String(card?.id), undefined, offset, 100)
        all.push(...(data?.entries || []))
        total = Number(data?.total || 0)
        offset += 100
      }
      return all.filter((e: any) => e.status === "SUBMITTED").sort((a: any, b: any) => a.entry_no - b.entry_no)
    },
    enabled: Boolean(seasonalCard && card?.id && mode === "print"),
  })
  const seasonEntries: any[] = seasonEntriesQuery.data || []
  // The printed card's facts (header, the back's paper weights from the release BOM, moisture bands) and the
  // plant's live job card layout (30 Nov 2026, plan sections 7–9).
  const printFactsQuery = useQuery({
    queryKey: ["job-card-print-facts", card?.id, card?.plant_id],
    queryFn: () => jobCardLayoutApi.printFacts(String(card?.id), String(card?.plant_id || "") || undefined),
    enabled: Boolean(card?.id && mode === "print"),
    staleTime: 30_000,
  })
  const printFacts = printFactsQuery.data
  // "Preview PDF" on the settings page opens this page with ?layout=draft: the unsaved draft from this browser.
  const [layoutDraft, setLayoutDraft] = useState<{ config: JobCardLayoutConfig; baseVersion: number } | null>(null)
  useEffect(() => {
    if (mode !== "print" || layoutOverride || !card?.plant_id || typeof window === "undefined") return
    if (new URLSearchParams(window.location.search).get("layout") !== "draft") return
    setLayoutDraft(readLayoutDraft(String(card.plant_id)))
  }, [mode, layoutOverride, card?.plant_id])
  const printLayout: JobCardLayoutConfig = withDefaults(layoutOverride || layoutDraft?.config || printFacts?.layout?.config || CLIENT_LAYOUT)
  const printLayoutVersion = layoutVersionLabel || (layoutDraft ? `${layoutDraft.baseVersion + 1} (draft, not saved)` : String(printFacts?.layout?.version || 1))
  const v2Rows = (stage: string) => seasonEntries.filter((e: any) => e.stage === stage && e.kind !== "QC_ONLY")
  const tidy = (value: any) => (typeof value === "number" || (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) ? String(Number(Number(value).toFixed(3))) : value)
  const v2Samples = (stage: string) => seasonEntries.filter((e: any) => e.stage === stage).flatMap((e: any) => (e.samples || []).map((sample: any) => ({ ...Object.fromEntries(Object.entries(sample.readings || {}).map(([k, v]) => [k, tidy(v)])), entry_no: e.entry_no })))
  const v2People = (stage: string) => {
    const rows = v2Rows(stage)
    const names = (key: (e: any) => any) => Array.from(new Set(rows.map(key).filter(Boolean))).join(", ")
    return { operator: names((e) => e.operator_name), helper: names((e) => e.details?.helper_name) }
  }
  const v2Machine = (stage: string) => { const row = v2Rows(stage).find((e: any) => e.machine_id); return row ? machineLabelMap.get(String(row.machine_id)) || "" : "" }
  // Readings outside their limit, per sample, so the printed card marks them.
  const v2Fails = (stage: string) =>
    seasonEntries
      .filter((e: any) => e.stage === stage)
      .flatMap((e: any) => (e.samples || []).map((sample: any) => new Set((e.evaluation?.results || []).filter((r: any) => r.sample_id === sample.sample_id && r.verdict === "FAIL").map((r: any) => r.parameter))))
  // Page 3 (production & QC log) prints by default once the card has entries.
  const [includeLogChoice, setIncludeLogChoice] = useState<boolean | null>(null)
  const includeLog = includeLogChoice ?? seasonEntries.length > 0
  // Print preview: pages are real A4 portrait (210 mm, client 2026-10-25); on narrow screens the stack is zoomed to fit.
  const paperHostRef = useRef<HTMLDivElement | null>(null)
  const [paperZoom, setPaperZoom] = useState(1)
  useEffect(() => {
    const host = paperHostRef.current
    if (mode !== "print" || !host || typeof ResizeObserver === "undefined") return
    const pagePx = (210 * 96) / 25.4
    const update = () => setPaperZoom(Math.min(1, Math.max(0.3, host.clientWidth / pagePx)))
    update()
    const observer = new ResizeObserver(update)
    observer.observe(host)
    return () => observer.disconnect()
  }, [mode, card?.id])
  // The front must stay one A4 page: if long names or notes push it past the page, scale it to fit.
  const frontFitRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const inner = frontFitRef.current
    const box = inner?.parentElement
    if (mode !== "print" || !inner || !box || typeof ResizeObserver === "undefined") return
    const fit = () => {
      inner.style.transform = ""
      inner.style.width = ""
      const natural = inner.offsetHeight
      const room = box.clientHeight
      const scale = natural > room + 1 ? Math.max(0.6, room / natural) : 1
      inner.dataset.fit = scale.toFixed(3)
      if (scale < 1) {
        inner.style.transform = `scale(${scale})`
        inner.style.width = `${100 / scale}%`
      }
    }
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(inner)
    window.addEventListener("beforeprint", fit)
    return () => {
      observer.disconnect()
      window.removeEventListener("beforeprint", fit)
    }
  }, [mode, card?.id, seasonEntries.length])
  const plannerGateReady = Boolean(card?.planner_gate_ready ?? true)
  const currentStageSegments = stageSegments.filter((segment: any) => segment.stage_type === currentStage && segment.status !== "COMPLETED" && segment.status !== "CANCELLED")
  const selectedSegmentId = stageForms[currentStage]?.segment_id || card?.active_segment_id || currentStageSegments[0]?.id || null
  const activeSegment = currentStageSegments.find((segment: any) => segment.id === selectedSegmentId) || currentStageSegments[0] || null
  const clientSpec = documentSnapshot?.client_spec || {}
  const manufacturingSpec = documentSnapshot?.manufacturing_spec || {}
  const recipeSummary = documentSnapshot?.recipe_summary || {}
  const recipeRows = Array.isArray(recipeSummary?.rows) ? recipeSummary.rows : []
  const adhesiveComponents = Array.isArray(recipeSummary?.adhesive_components) ? recipeSummary.adhesive_components : []
  const toolingUsage = Array.isArray(documentSnapshot?.setup_tooling?.tooling_usage)
    ? documentSnapshot.setup_tooling.tooling_usage
    : Array.isArray(card?.spec_snapshot?.tooling_usage)
      ? card.spec_snapshot.tooling_usage
      : []
  // Same sheet reference the spec sheet shows: mandrel code + I.D. x O.D. x length.
  const sizeForReference = String(documentSnapshot?.header?.product_size_label || card?.spec_snapshot?.sales_order_line_size_label || "")
    .replace(/mm/gi, "")
    .trim()
    .split(/\s*[xX×]\s*/)
    .filter(Boolean)
    .map((part) => (Number.isFinite(Number(part)) ? Number(part).toFixed(0) : part))
  const derivedSpecReference =
    mandrelLabel && mandrelLabel !== "-" && sizeForReference.length === 3 ? `${mandrelLabel}-${sizeForReference.join("X")}` : ""
  const specReference =
    documentSnapshot?.header?.spec_reference ||
    documentSnapshot?.setup_tooling?.spec_reference ||
    card?.spec_snapshot?.spec_reference ||
    derivedSpecReference ||
    "-"
  const targetBambooCount = Number(documentSnapshot?.header?.target_bamboo_count || 0)
  const pcsPerBamboo = Number(documentSnapshot?.header?.pcs_per_bamboo || 0)
  const selectedBambooLength = Number(documentSnapshot?.header?.selected_bamboo_length_mm || 0)
  const usableBambooLength = Number(documentSnapshot?.header?.usable_length_mm || manufacturingSpec?.usable_length_mm || 0)
  const trimLossMm = Number(documentSnapshot?.header?.trim_loss_mm || manufacturingSpec?.trim_loss_mm || 0)
  const selectedBambooLengthM = selectedBambooLength > 0 ? selectedBambooLength / 1000 : 0
  const bambooToMeters = (value: any) => {
    const bamboo = Number(value || 0)
    if (!Number.isFinite(bamboo) || bamboo <= 0) return 0
    return selectedBambooLengthM > 0 ? bamboo * selectedBambooLengthM : bamboo
  }
  const metersToBamboo = (metersValue: any, bambooFallback?: any) => {
    const meters = Number(metersValue || 0)
    if (Number.isFinite(meters) && meters > 0 && selectedBambooLengthM > 0) {
      return Number((meters / selectedBambooLengthM).toFixed(4))
    }
    const fallback = Number(bambooFallback || 0)
    return Number.isFinite(fallback) && fallback > 0 ? fallback : 0
  }
  /** Winder output is entered as a bamboo quantity; metres are only derived for legacy readers. */
  const winderQty = (bambooValue: any, metersValue: any) => {
    const bamboo = Number(bambooValue)
    if (bambooValue !== "" && bambooValue != null && Number.isFinite(bamboo)) return bamboo
    const derived = metersToBamboo(metersValue)
    return derived > 0 ? derived : null
  }
  const normalizeWinderEntryForSubmit = (entry: any) => {
    const produced = winderQty(entry.bamboo_count_produced, entry.winding_meters_produced)
    const accepted = winderQty(entry.accepted_bamboo_count, entry.accepted_winding_meters)
    // Rejected is always produced − accepted (client rule), never typed.
    const reject = produced != null && accepted != null ? Math.max(0, Number((produced - accepted).toFixed(4))) : null
    const meters = (value: number | null) => (value != null && value > 0 ? bambooToMeters(value) : "")
    return {
      ...entry,
      bamboo_count_produced: produced ?? "",
      accepted_bamboo_count: accepted ?? "",
      reject_bamboo_count: reject ?? "",
      winding_meters_produced: meters(produced),
      accepted_winding_meters: meters(accepted),
      reject_winding_meters: meters(reject),
    }
  }
  const displayWinderQty = (bambooValue: any, metersValue: any, fallback?: any) => {
    const qty = winderQty(bambooValue, metersValue) ?? (fallback != null && fallback !== "" ? Number(fallback) : null)
    return qty != null && Number.isFinite(qty) && qty > 0 ? formatNumber(qty, 2) : ""
  }
  const parchmentFamily = documentSnapshot?.header?.parchment_family || "-"
  // Same order as the card header's Colour (fixed 2026-10-30: the old form said "-" while the header said RED).
  const parchmentPattern =
    documentSnapshot?.header?.parchment_pattern ||
    documentSnapshot?.header?.color ||
    documentSnapshot?.header?.approved_parchment_color ||
    card?.spec_snapshot?.parchment_color ||
    card?.spec_snapshot?.sales_order_line_parchment_color ||
    "-"
  const parchmentResolution = String(documentSnapshot?.header?.parchment_resolution || card?.spec_snapshot?.parchment_resolution || "").toUpperCase()
  const parchmentConflict = documentSnapshot?.header?.parchment_conflict || card?.spec_snapshot?.parchment_conflict || null
  const approvedParchmentColor = documentSnapshot?.header?.approved_parchment_color || card?.spec_snapshot?.parchment_color || parchmentPattern
  const tubeDryWeightG = Number(
    manufacturingSpec?.tube_dry_weight_g ??
      documentSnapshot?.header?.tube_dry_weight_g ??
      recipeSummary?.predicted_dry_tube_g ??
      0,
  )
  // The card shows the spec's target weight per piece; the recipe's modelled weight only when it disagrees.
  const targetTubeWeightG = Number(clientSpec?.tube_weight?.avg || card?.spec_snapshot?.target_tube_weight || 0)
  const targetWeightText = targetTubeWeightG > 0
    ? `${formatNumber(targetTubeWeightG)} g${tubeDryWeightG > 0 && Math.abs(tubeDryWeightG - targetTubeWeightG) > 2 ? ` (recipe ${formatNumber(tubeDryWeightG)} g)` : ""}`
    : tubeDryWeightG > 0 ? `${formatNumber(tubeDryWeightG)} g (recipe)` : "-"
  const tubeWetWeightG = Number(
    manufacturingSpec?.tube_wet_weight_g ??
      documentSnapshot?.header?.tube_wet_weight_g ??
      recipeSummary?.predicted_wet_tube_g ??
      0,
  )
  const bambooDryWeightG = Number(
    manufacturingSpec?.bamboo_dry_weight_g ??
      documentSnapshot?.header?.bamboo_dry_weight_g ??
      0,
  )
  const bambooWetWeightG = Number(
    manufacturingSpec?.bamboo_wet_weight_g ??
      documentSnapshot?.header?.bamboo_wet_weight_g ??
      recipeSummary?.bamboo_wet_weight_g ??
      0,
  )
  const bambooTrimDryWeightG = Number(
    manufacturingSpec?.bamboo_trim_dry_weight_g ??
      documentSnapshot?.header?.bamboo_trim_dry_weight_g ??
      0,
  )
  const bambooTrimWetWeightG = Number(
    manufacturingSpec?.bamboo_trim_wet_weight_g ??
      documentSnapshot?.header?.bamboo_trim_wet_weight_g ??
      recipeSummary?.bamboo_trim_wet_weight_g ??
      0,
  )
  const wholeBambooDryWeightG = Number(
    manufacturingSpec?.whole_bamboo_dry_weight_g ??
      documentSnapshot?.header?.whole_bamboo_dry_weight_g ??
      bambooDryWeightG + bambooTrimDryWeightG,
  )
  const wholeBambooWetWeightG = Number(
    manufacturingSpec?.whole_bamboo_wet_weight_g ??
      documentSnapshot?.header?.whole_bamboo_wet_weight_g ??
      recipeSummary?.whole_bamboo_wet_weight_g ??
      bambooWetWeightG + bambooTrimWetWeightG,
  )
  const weightPerMmG = Number(
    manufacturingSpec?.weight_per_mm_g ??
      documentSnapshot?.header?.weight_per_mm_g ??
      0,
  )
  // Printed QR: a full link to this card's scan landing, on the public address (see printedEntryUrl).
  const qrValue = printedEntryUrl(String(card?.id || jobCardId || ""), documentSnapshot?.header?.qr_value)
  const assignedWinderMachineId = String(
    documentSnapshot?.header?.assigned_winder_machine_id ||
      documentSnapshot?.header?.winder_machine_id ||
      stageSegments.find((segment: any) => segment.stage_type === "WINDER" && segment.machine_id)?.machine_id ||
      "",
  )
  const selectedWinderLabel =
    (assignedWinderMachineId ? machineLabelMap.get(assignedWinderMachineId) : null) ||
    lineMachineLabel
  const currentMachineLabel =
    (activeSegment?.machine_id ? machineLabelMap.get(activeSegment.machine_id) : null) ||
    selectedWinderLabel
  // "Shift A · 28 Oct 2026", not "SHIFT_A · 2026-10-28".
  const currentShiftLabel = activeSegment?.shift_code || activeSegment?.plan_date
    ? [activeSegment?.shift_code ? String(activeSegment.shift_code).replace(/^SHIFT_/, "Shift ") : "No shift", indianDay(activeSegment?.plan_date) || "no date"].join(" · ")
    : "Not planned yet"
  const primaryStageAssignment = stageAssignment(card?.requires_slitting ? "SLITTING" : "WINDER")
  const parchmentLabel = colourName(
    documentSnapshot?.header?.color ||
    card?.sales_order?.lines?.[0]?.parchment_color ||
    card?.spec_snapshot?.parchment_color ||
    "-")
  const packagingSummary = [documentSnapshot?.setup_tooling?.box, documentSnapshot?.setup_tooling?.qty_per_box ? `${documentSnapshot.setup_tooling.qty_per_box} / box` : null]
    .filter(Boolean)
    .join(" · ")

  function updateStageForm(stage: StageName, updater: (current: any) => any) {
    setStageForms((current) => ({
      ...current,
      [stage]: updater(
        current[stage] || {
          remarks: "",
          override_reason: "",
          reel_issue_ids: [],
          entry_snapshot: normalizeStageEntry(stage, {}),
        },
      ),
    }))
  }

  /** Rejected quantity on an old-form Winder / Oven / Process entry (produced − accepted). */
  function stageRejected(stage: StageName, entry: any): number {
    const value =
      stage === "WINDER"
        ? (() => {
            const produced = winderQty(entry.bamboo_count_produced, entry.winding_meters_produced)
            const accepted = winderQty(entry.accepted_bamboo_count, entry.accepted_winding_meters)
            return produced != null && accepted != null ? Math.max(0, produced - accepted) : 0
          })()
        : stage === "OVEN"
          ? derivedReject(entry.bamboo_count_in, entry.bamboo_count_out)
          : derivedReject(processProduced(entry), entry.process_qty)
    return typeof value === "number" ? value : 0
  }
  /** The rejection reason on the entry: code + note (an entry saved before 1 Nov kept text only, shown as the note). */
  function rejectValue(entry: any): ReasonValue {
    const code = String(entry?.reject_reason_code || "").toUpperCase()
    const note = entry && ("reject_reason_note" in entry || entry.reject_reason_label) ? entry.reject_reason_note || "" : code ? "" : entry?.reject_reason || ""
    return { code: code === "OT" ? "RJ-OTHER" : code, note }
  }
  function updateRejectReason(stage: StageName, next: ReasonValue) {
    updateStageForm(stage, (current) => ({
      ...current,
      entry_snapshot: { ...(current.entry_snapshot || {}), reject_reason_code: next.code, reject_reason_note: next.note },
    }))
  }
  function renderRejectPicker(stage: StageName, entry: any) {
    const rejected = stageRejected(stage, entry)
    if (rejected <= 0) return null
    const value = rejectValue(entry)
    return (
      <ReasonPicker
        category="SCRAP"
        plantId={card?.plant_id ? String(card.plant_id) : undefined}
        value={value}
        onChange={(next) => updateRejectReason(stage, next)}
        showErrors={Boolean(value.code)}
        compact
        label={`Why were ${formatNumber(rejected, 0)} rejected?`}
        testIdPrefix={`v1-reject-${stage}`}
      />
    )
  }

  function updateSnapshotField(stage: StageName, field: string, value: string) {
    updateStageForm(stage, (current) => {
      const next = {
        ...(current.entry_snapshot || {}),
        [field]: value,
      }
      if (field === "start_time" || field === "end_time") {
        // Cycle Time (B-A) is derived from the card times, never typed.
        next.cycle_time = cycleTimeFromCard(next.start_time, next.end_time)
      }
      return { ...current, entry_snapshot: next }
    })
  }

  /** Rejected is always produced − accepted (client rule); "over" when accepted exceeds produced. */
  function derivedReject(producedValue: any, acceptedValue: any): number | "over" | null {
    if (producedValue === "" || producedValue == null || acceptedValue === "" || acceptedValue == null) return null
    const produced = Number(producedValue)
    const accepted = Number(acceptedValue)
    if (!Number.isFinite(produced) || !Number.isFinite(accepted)) return null
    if (accepted > produced + 1e-9) return "over"
    return Number((produced - accepted).toFixed(4))
  }

  function rejectText(producedValue: any, acceptedValue: any) {
    const reject = derivedReject(producedValue, acceptedValue)
    return reject === null ? "—" : reject === "over" ? "Check" : formatNumber(reject, 2)
  }

  /** Process "produced" pieces; older entries only saved accepted + reject, so derive it from those. */
  function processProduced(entry: any) {
    if (entry?.produced_qty !== "" && entry?.produced_qty != null) return entry.produced_qty
    if (entry?.process_qty !== "" && entry?.process_qty != null && entry?.reject_qty !== "" && entry?.reject_qty != null) {
      return String(Number(entry.process_qty) + Number(entry.reject_qty))
    }
    return ""
  }

  function updateProcessQty(field: "produced_qty" | "process_qty", value: string) {
    updateStageForm("PROCESS", (current) => {
      const next: any = { ...(current.entry_snapshot || {}) }
      if (next.produced_qty === "" || next.produced_qty == null) next.produced_qty = processProduced(next)
      next[field] = value
      const reject = derivedReject(next.produced_qty, next.process_qty)
      next.reject_qty = typeof reject === "number" ? String(reject) : ""
      return { ...current, entry_snapshot: next }
    })
  }

  /** Blocks a save whose accepted quantity is more than what was produced. */
  function quantityProblem(stage: StageName, saveMode: "draft" | "complete" = "complete"): string | null {
    const entry: any = stageForms[stage]?.entry_snapshot || {}
    if (stage === "WINDER" && derivedReject(winderQty(entry.bamboo_count_produced, entry.winding_meters_produced), winderQty(entry.accepted_bamboo_count, entry.accepted_winding_meters)) === "over") {
      return "WINDER: accepted quantity cannot be more than produced."
    }
    if (stage === "OVEN" && derivedReject(entry.bamboo_count_in, entry.bamboo_count_out) === "over") {
      return "OVEN: bamboo out cannot be more than bamboo in."
    }
    if (stage === "PROCESS" && derivedReject(processProduced(entry), entry.process_qty) === "over") {
      return "PROCESS: accepted quantity cannot be more than produced."
    }
    if ((stage === "WINDER" || stage === "OVEN" || stage === "PROCESS") && saveMode === "complete") {
      const short = stageReadingsShort(stage, frozenQcProfile(), entry, Array.isArray(card?.quality_inspections) ? card.quality_inspections : [])
      if (short.length) {
        const word = stage === "WINDER" ? "Winder" : stage === "OVEN" ? "Oven" : "Process"
        const next = stage === "WINDER" ? "Fill at least two sample rows" : "Type sample 2 (its own ID)"
        return `${word}: at least 2 readings per check before it closes — ${short.map((row) => `${row.label} ${row.have} of 2`).join(", ")}. ${next}, then save.`
      }
    }
    if ((stage === "WINDER" || stage === "OVEN" || stage === "PROCESS") && saveMode === "complete") {
      // Rejected pieces need a "Floor rejection" code (owner decision 4), as on the batch-entry run; the server refuses the save without one.
      const rejected = stageRejected(stage, entry)
      const problem = rejected > 0 ? reasonProblem(rejectValue(entry)) : null
      if (problem) return `${stageWord(stage)}: ${formatNumber(rejected, 0)} rejected. ${problem.replace("Choose a reason from the list.", "Choose why they were rejected").replace(/\.$/, "")}, then save.`
    }
    if (stage === "QC") {
      const limits = finalQcLimits(card?.spec_snapshot || documentSnapshot || {})
      const samples = finalQcSamples(entry)
      const missing = limits.filter((f) => samples.slice(0, FINAL_QC_SAMPLES).some((sample) => !(Number(sample.readings?.[f.code]) > 0)))
      if (missing.length) return `Final QC: type ${missing.map((f) => f.label).join(", ")} for both samples (the final specification readings).`
    }
    return null
  }

  /** Winder produced/accepted are bamboo quantities; rejected follows as produced − accepted. */
  function updateWinderQty(field: "bamboo_count_produced" | "accepted_bamboo_count", value: string) {
    updateStageForm("WINDER", (current) => {
      const next: any = { ...(current.entry_snapshot || {}), [field]: value }
      const produced = next.bamboo_count_produced === "" || next.bamboo_count_produced == null ? null : Number(next.bamboo_count_produced)
      const accepted = next.accepted_bamboo_count === "" || next.accepted_bamboo_count == null ? null : Number(next.accepted_bamboo_count)
      next.reject_bamboo_count = produced != null && accepted != null && Number.isFinite(produced) && Number.isFinite(accepted) ? String(Math.max(0, produced - accepted)) : ""
      // Typed quantities replace any metres saved by an older draft.
      next.winding_meters_produced = ""
      next.accepted_winding_meters = ""
      next.reject_winding_meters = ""
      return { ...current, entry_snapshot: next }
    })
  }

  function updateNestedSnapshotField(stage: StageName, field: string, nestedField: string, value: string) {
    updateStageForm(stage, (current) => ({
      ...current,
      entry_snapshot: {
        ...(current.entry_snapshot || {}),
        [field]: {
          ...((current.entry_snapshot || {})[field] || {}),
          [nestedField]: value,
        },
      },
    }))
  }

  function updateDimensionReading(index: number, field: string, value: string) {
    updateStageForm("WINDER", (current) => {
      const rows = Array.isArray(current.entry_snapshot?.dimension_readings)
        ? [...current.entry_snapshot.dimension_readings]
        : blankWinderEntry().dimension_readings
      const previous = rows[index]?.[field]
      rows[index] = {
        ...(rows[index] || blankWinderEntry().dimension_readings[0]),
        [field]: value,
      }
      // The first sample row is the stage-QC specimen: mirror it into the QC reading
      // unless the inspector already typed a different QC value, so nothing is keyed twice.
      const qcReadings = { ...((current.entry_snapshot || {}).qc_readings || {}) }
      if (index === 0) {
        const existing = qcReadings[field]
        if (existing == null || String(existing) === "" || String(existing) === String(previous ?? "")) {
          qcReadings[field] = value
        }
      }
      return {
        ...current,
        entry_snapshot: {
          ...(current.entry_snapshot || {}),
          dimension_readings: rows,
          qc_readings: qcReadings,
        },
      }
    })
  }

  function stageRow(stage: StageName) {
    return stages.find((row: any) => row.stage_type === stage) || null
  }

  function stageSegment(stage: StageName) {
    const selectedId = stageForms[stage]?.segment_id
    const rows = stageSegments
      .filter((segment: any) => segment.stage_type === stage && segment.status !== "COMPLETED" && segment.status !== "CANCELLED")
      .sort((a: any, b: any) => Number(a.segment_no || 1) - Number(b.segment_no || 1) || Number(a.sequence_no || 1) - Number(b.sequence_no || 1))
    return rows.find((segment: any) => segment.id === selectedId) || rows[0] || null
  }

  function stageAssignment(stage: StageName) {
    const row = stageRow(stage)
    const segment = stageSegment(stage)
    // Re-queued after a missed slot: entry stays open on the slot it ran in (the save restores it).
    const missed = card?.missed_slot_open && String(card?.last_missed_slot?.stage || "").toUpperCase() === stage ? card.last_missed_slot : null
    const pickedMachine = stageForms[stage]?.entry_snapshot?.machine_pick || ""
    const plannedMachineId = row?.machine_id || segment?.machine_id || missed?.machine_id
    const machineId = plannedMachineId || pickedMachine
    const shiftCode = row?.shift_code || segment?.shift_code || missed?.shift_code
    const planDate = row?.plan_date || segment?.plan_date || missed?.plan_date || ""
    const machineLabel = machineId ? machineLabelMap.get(String(machineId)) || String(machineId).slice(0, 8) : ""
    const shiftLabel = shiftCode ? [String(shiftCode).replace("_", " "), planDate].filter(Boolean).join(" · ") : ""
    const needsPlannerAssignment = ["SLITTING", "WINDER", "OVEN", "PROCESS"].includes(stage)
    // Client rule 2026-10-25: a stage can be entered before the planner places it; the run is flagged.
    const unplanned = needsPlannerAssignment && (!plannedMachineId || !(row?.shift_code || segment?.shift_code || missed?.shift_code))
    const missingRequiredAssignment = false
    return { machineId, machineLabel, shiftCode, shiftLabel, planDate, missingRequiredAssignment, unplanned, plannedMachineId }
  }

  function stageEditable(stage: StageName) {
    const row = stageRow(stage)
    if (stage === "DISPATCH") return false
    if (mode !== "supervisor" || row?.status === "COMPLETED") {
      return false
    }
    return true
  }

  function stageQcInspection(stage: QcStageKey) {
    const rows = Array.isArray(card?.quality_inspections) ? card.quality_inspections : []
    return [...rows]
      .reverse()
      .find((row: any) => String(row?.stage_type || "").toUpperCase() === stage) || null
  }

  function frozenQcProfile() {
    return card?.spec_snapshot?.qc_profile || documentSnapshot?.qc_profile || {}
  }

  function renderStageQc(stage: QcStageKey, options?: { print?: boolean }) {
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    const profile = frozenQcProfile()
    const inspection = stageQcInspection(stage)
    const rules = inspectionFrozenRules(inspection, profile, stage)
    const revision = inspectionProfileRevision(inspection, profile)
    const checkpoint = stage === "WINDER" ? "Winding" : stage === "OVEN" ? "Oven" : "Process"
    const readings = options?.print
      ? Object.fromEntries(
          Object.entries(inspection?.readings || entry.qc_readings || {}).map(([key, value]) => [key, value == null ? "" : String(value)]),
        )
      : entry.qc_readings || {}
    const reasons = options?.print
      ? Object.fromEntries(
          Object.entries(inspection?.reasons || entry.qc_reasons || {}).map(([key, value]) => [key, value == null ? "" : String(value)]),
        )
      : entry.qc_reasons || {}
    // Old-form Oven and Process on screen: two samples (at least 2 readings per check before the stage closes).
    const ovenPair = (stage === "OVEN" || stage === "PROCESS") && !options?.print && (stageEditable(stage) || Object.keys(entry.qc_readings_2 || {}).length > 0)
    const pairKey = stage === "OVEN" ? "oven" : "process"
    const firstSampleDefault = stage === "OVEN" ? "OVEN-1" : "P1"
    return (
      <div
        className="mt-3 rounded-xl border border-signal-cyan-line bg-signal-cyan-soft/50 p-3"
        data-testid={options?.print ? `print-qc-${stage.toLowerCase()}` : `stage-qc-${stage.toLowerCase()}`}
        data-profile-revision={revision == null ? "" : String(revision)}
      >
        <div className="text-xs font-semibold uppercase tracking-wide text-signal-cyan-ink">
          Stage QC · frozen approved ranges · {checkpoint} · Rev {revision ?? "—"}
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground">
          Allowed bands come from the job-card snapshot and signed inspection. Later profile revisions do not relabel this card.
        </p>
        {!options?.print && (card?.spec_snapshot?.missing_qc_setup || card?.spec_snapshot?.missing_profile_marker) ? (
          <div className="mt-2 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-xs text-signal-amber-ink" data-testid={`stage-qc-missing-setup-${stage.toLowerCase()}`}>
            Released without approved stage QC tolerances — checks are blocked.{" "}
            <Link className="font-semibold underline" href={`/quality/stage?job=${encodeURIComponent(String(card?.id || jobCardId || ""))}&stage=${stage}`}>
              Attach approved tolerances
            </Link>
          </div>
        ) : null}
        {ovenPair ? (
          <p className="mt-2 text-[12px] text-foreground" data-testid={`stage-qc-${pairKey}-two-samples`}>
            {stage === "OVEN" ? (
              <>Weigh <b>two samples</b> before and after the oven — at least 2 readings per check before Oven closes.</>
            ) : (
              <>Measure <b>two samples</b> — at least 2 readings per check before Process closes.</>
            )}{" "}
            Moisture is optional. A reading outside its band still saves; it is flagged.
          </p>
        ) : null}
        <div className="mt-3">
          {ovenPair ? <div className="mb-2 text-[12px] font-bold uppercase tracking-wide text-muted-foreground">Sample 1</div> : null}
          <StageQcFields
            rules={rules}
            readings={readings}
            reasons={reasons}
            sampleId={inspection?.sample_id || entry.qc_sample_id}
            paired={stage === "OVEN"}
            editable={options?.print ? false : stageEditable(stage)}
            printLayout={Boolean(options?.print)}
            profileRevision={revision}
            checkpoint={checkpoint}
            onReadingChange={(code, value) => updateNestedSnapshotField(stage, "qc_readings", code, value)}
            onReasonChange={(code, value) => updateNestedSnapshotField(stage, "qc_reasons", code, value)}
            onSampleIdChange={(value) => updateSnapshotField(stage, "qc_sample_id", value)}
          />
        </div>
        {/* The print lists every sample Oven and Process recorded (sample 2 too); Winder rows print in their own table. */}
        {options?.print && stage !== "WINDER"
          ? (Array.isArray(card?.quality_inspections) ? card.quality_inspections : [])
              .filter((row: any) => String(row?.stage_type || "").toUpperCase() === stage && row?.evaluation?.workflow_status !== "SUPERSEDED" && row?.id !== inspection?.id)
              .map((row: any) => (
                <div key={String(row.id)} className="mt-3 border-t border-signal-cyan-line pt-2" data-testid={`print-qc-${stage.toLowerCase()}-sample`}>
                  <StageQcFields
                    rules={rules}
                    readings={Object.fromEntries(Object.entries(row?.readings || {}).map(([key, value]) => [key, value == null ? "" : String(value)]))}
                    reasons={Object.fromEntries(Object.entries(row?.reasons || {}).map(([key, value]) => [key, value == null ? "" : String(value)]))}
                    sampleId={row?.sample_id || ""}
                    paired={stage === "OVEN"}
                    editable={false}
                    printLayout
                    profileRevision={revision}
                    checkpoint={checkpoint}
                    onReadingChange={() => undefined}
                    onReasonChange={() => undefined}
                    onSampleIdChange={() => undefined}
                  />
                </div>
              ))
          : null}
        {ovenPair ? (
          <div className="mt-4 border-t border-signal-cyan-line pt-3" data-testid={`stage-qc-${pairKey}-sample-2`}>
            <div className="mb-2 text-[12px] font-bold uppercase tracking-wide text-muted-foreground">Sample 2</div>
            {/* Plain fields with their own ids, so the labels and test ids never clash with sample 1. */}
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              <label className="block space-y-1">
                <span className="text-[12px] font-semibold text-muted-foreground">Sample / pair ID</span>
                {stageEditable(stage) ? (
                  <>
                    <TextInput value={entry.qc_sample_id_2 || ""} testId={`${pairKey}-s2-sample-id`} onChange={(next) => updateSnapshotField(stage, "qc_sample_id_2", next)} />
                    <span className="block text-[11px] text-muted-foreground">Left blank, it is saved as {`${entry.qc_sample_id || firstSampleDefault}-2`}.</span>
                  </>
                ) : (
                  <div className="text-sm font-semibold text-foreground">{entry.qc_sample_id_2 || "—"}</div>
                )}
              </label>
              {rules
                .filter((rule) => rule.applicable !== false)
                .map((rule) => (
                  <label key={rule.code} className="block space-y-1">
                    <span className="text-[12px] font-semibold text-muted-foreground">
                      {rule.label}
                      {rule.unit ? ` (${rule.unit})` : ""}
                      {OPTIONAL_QC_CODES.has(String(rule.code)) ? " — optional" : ""}
                    </span>
                    {stageEditable(stage) ? (
                      <TextInput type="number" rule={rule} value={(entry.qc_readings_2 || {})[rule.code] ?? ""} testId={`${pairKey}-s2-${rule.code}`} onChange={(next) => updateNestedSnapshotField(stage, "qc_readings_2", rule.code, next)} />
                    ) : (
                      <div className="text-sm font-semibold tabular-nums text-foreground">{(entry.qc_readings_2 || {})[rule.code] ?? "—"}</div>
                    )}
                    <span className="block text-[11px] text-muted-foreground">Allowed: {formatAllowedRange(rule).replace(/^Allowed:\s*/i, "")}</span>
                  </label>
                ))}
            </div>
          </div>
        ) : null}
      </div>
    )
  }

  function draftPayload(stage: StageName) {
    const form = stageForms[stage] || {
      remarks: "",
      override_reason: "",
      reel_issue_ids: [],
      entry_snapshot: normalizeStageEntry(stage, {}),
    }
    let entry =
      stage === "WINDER"
        ? normalizeWinderEntryForSubmit({ ...(form.entry_snapshot || {}), winder_no: (form.entry_snapshot || {}).winder_no || lineMachineLabel })
        : form.entry_snapshot || {}
    if (stage === "OVEN") {
      const checks = collectStageQualityChecks("OVEN", entry)
      entry = {
        ...entry,
        pre_weight: checks.readings.pre_weight ?? entry.pre_weight,
        post_weight: checks.readings.post_weight ?? entry.post_weight,
        pre_moisture: checks.readings.pre_moisture ?? entry.pre_moisture,
        post_moisture: checks.readings.post_moisture ?? entry.post_moisture,
      }
    }
    if (stage === "PROCESS") {
      const checks = collectStageQualityChecks("PROCESS", entry)
      entry = {
        ...entry,
        final_measurements: {
          ...(entry.final_measurements || {}),
          ...checks.readings,
        },
      }
    }
    const stageMeta = stageRow(stage)
    const payload: Record<string, any> = {
      stage,
      segment_id: form.segment_id || undefined,
      entry_snapshot: entry,
      remarks: form.remarks || null,
      // Owner decision 4: an override is an OVERRIDE code (+ note); the server writes override_reason ("Label — note").
      override_reason: null,
      reel_issue_ids: form.reel_issue_ids || [],
    }
    if (form.override?.code) {
      payload.override_reason_code = form.override.code
      payload.override_reason_note = String(form.override.note || "").trim() || null
    }
    if (form.short_reason?.code) {
      payload.short_reason_code = form.short_reason.code
      payload.short_reason_note = String(form.short_reason.note || "").trim() || null
    }
    const assignment = stageAssignment(stage)
    if (assignment.machineId) {
      payload.machine_id = assignment.machineId
    } else if (stageMeta?.machine_id) {
      payload.machine_id = stageMeta.machine_id
    }
    const submittedShift = canonicalShift(entry.shift_code) || canonicalShift(assignment.shiftCode) || canonicalShift(stageMeta?.shift_code) || ""
    if (submittedShift) {
      payload.shift_code = submittedShift
    }
    const cardStart = cardTimeToIso(entry.start_time)
    const cardEnd = cardTimeToIso(entry.end_time)
    if (cardStart) payload.start_time = cardStart
    if (cardEnd) payload.end_time = cardEnd
    if (stage === "SLITTING" && entry.slit_output_weight_kg !== "") {
      payload.input_qty = Number(entry.slit_output_weight_kg)
    }
    if (stage === "WINDER" && entry.bamboo_count_produced !== "") {
      payload.input_qty = Number(entry.bamboo_count_produced)
    }
    if (stage === "OVEN" && entry.bamboo_count_in !== "") {
      payload.input_qty = Number(entry.bamboo_count_in)
    }
    return payload
  }

  function completePayload(stage: StageName) {
    const base = draftPayload(stage)
    const entry = base.entry_snapshot || {}
    if (stage === "SLITTING") {
      return {
        ...base,
        input_qty: entry.slit_output_weight_kg !== "" ? Number(entry.slit_output_weight_kg) : base.input_qty,
        output_qty: entry.slit_output_weight_kg !== "" ? Number(entry.slit_output_weight_kg) : 0,
        scrap_qty: entry.trim_wastage_weight_kg !== "" ? Number(entry.trim_wastage_weight_kg) : 0,
      }
    }
    if (stage === "WINDER") {
      const checks = collectStageQualityChecks("WINDER", entry)
      return {
        ...base,
        input_qty: entry.bamboo_count_produced !== "" ? Number(entry.bamboo_count_produced) : base.input_qty,
        output_qty: entry.accepted_bamboo_count !== "" ? Number(entry.accepted_bamboo_count) : 0,
        scrap_qty: entry.reject_bamboo_count !== "" ? Number(entry.reject_bamboo_count) : 0,
        ...(checks.hasReadings
          ? {
              quality_checks: {
                samples: checks.samples,
                reasons: checks.reasons,
                sample_id: checks.sample_id,
                unit_conflicts: checks.unit_conflicts,
              },
            }
          : {}),
      }
    }
    if (stage === "OVEN") {
      // Both weighed samples go to the server (each is recorded as an inspection; 2 readings per check).
      const oven = ovenQcSamples(entry)
      return {
        ...base,
        input_qty: entry.bamboo_count_in !== "" ? Number(entry.bamboo_count_in) : base.input_qty,
        output_qty: entry.bamboo_count_out !== "" ? Number(entry.bamboo_count_out) : 0,
        ...(typeof derivedReject(entry.bamboo_count_in, entry.bamboo_count_out) === "number"
          ? { scrap_qty: derivedReject(entry.bamboo_count_in, entry.bamboo_count_out) as number }
          : {}),
        ...(oven.hasReadings
          ? {
              quality_checks: {
                samples: oven.samples,
                reasons: oven.reasons,
                sample_id: oven.first.sample_id,
                unit_conflicts: oven.first.unit_conflicts,
              },
            }
          : {}),
      }
    }
    if (stage === "PROCESS") {
      // Both measured samples go to the server (each is recorded as an inspection; 2 readings per check).
      const process = processQcSamples(entry)
      return {
        ...base,
        output_qty: entry.process_qty !== "" ? Number(entry.process_qty) : 0,
        scrap_qty: entry.reject_qty !== "" ? Number(entry.reject_qty) : 0,
        ...(process.hasReadings
          ? {
              quality_checks: {
                samples: process.samples,
                reasons: process.reasons,
                sample_id: process.first.sample_id,
                unit_conflicts: process.first.unit_conflicts,
              },
            }
          : {}),
      }
    }
    if (stage === "QC") {
      // The final specification readings are the QC record (2 samples, each recorded as an inspection);
      // accepted / hold / disposition stay on the stage entry, where they always were.
      const limits = finalQcLimits(card?.spec_snapshot || documentSnapshot || {})
      const samples = finalQcSamples(entry)
        .map((sample) => ({ sample_id: sample.sample_id, readings: Object.fromEntries(limits.filter((f) => sample.readings?.[f.code] !== "" && sample.readings?.[f.code] != null).map((f) => [f.code, Number(sample.readings[f.code])])) }))
        .filter((sample) => Object.keys(sample.readings).length)
      return {
        ...base,
        output_qty: entry.accepted_qty !== "" ? Number(entry.accepted_qty) : 0,
        scrap_qty: entry.hold_qty !== "" ? Number(entry.hold_qty) : 0,
        quality_checks: samples.length ? { ...samples[0].readings, sample_id: samples[0].sample_id, samples } : {},
      }
    }
    if (stage === "DISPATCH") {
      return {
        ...base,
        output_qty: entry.dispatch_qty !== "" ? Number(entry.dispatch_qty) : 0,
      }
    }
    return {
      ...base,
      output_qty: entry.total_packed_qty !== "" ? Number(entry.total_packed_qty) : 0,
    }
  }

  /** One toast per save: what was saved, then any notes from the server (e.g. no card times), so the
   *  confirmation is never replaced by a note. */
  function stageWarnings(response: any): string[] {
    const warnings = response?.data?.warnings ?? response?.warnings
    return Array.isArray(warnings) ? warnings.filter(Boolean) : []
  }
  function showStageSaved(message: string, warnings: string[]) {
    showToast(warnings.length ? `${message}. Note: ${Array.from(new Set(warnings)).join(" ")}` : message, "success")
  }

  async function saveStage(stage: StageName, saveMode: "draft" | "complete") {
    if (!jobCardId) return
    const assignment = stageAssignment(stage)
    if (["SLITTING", "WINDER", "OVEN", "PROCESS"].includes(stage) && !assignment.machineId) {
      showToast(`Choose the ${stageWord(stage).toLowerCase()} machine this ran on — the stage is not planned yet.`, "error")
      return
    }
    if (STAGES_REQUIRING_SHIFT.includes(stage)) {
      const formEntry = stageForms[stage]?.entry_snapshot || {}
      const stageShift = (formEntry.shift_code || "").toString().trim() || assignment.shiftCode || ""
      if (!stageShift) {
        showToast(`Shift selection is required before saving ${stage}.`, "error")
        return
      }
    }
    // Card times never block an entry (client decision 2026-10-11); the server returns
    // odd times as warnings for time reconciliation instead.
    const qtyProblem = quantityProblem(stage, saveMode)
    if (qtyProblem) {
      showToast(qtyProblem, "error")
      return
    }
    try {
      if (saveMode === "draft") {
        const response: any = await saveDraftMutation.mutateAsync({
          jobCardId,
          data: draftPayload(stage),
        })
        forgetOldDraft(stage)
        showStageSaved(`${stageWord(stage)} draft saved`, stageWarnings(response))
      } else {
        const response: any = await completeStageMutation.mutateAsync({
          jobCardId,
          data: completePayload(stage),
        })
        forgetOldDraft(stage)
        setShortAsk((current) => {
          const next = { ...current }
          delete next[stage]
          return next
        })
        showStageSaved(`${stageWord(stage)} saved as completed`, stageWarnings(response))
      }
      jobCardQuery.refetch()
    } catch (error: any) {
      const message = describeApiError(error, "Unable to save stage")
      if (saveMode === "complete" && isShortReasonError(error, message)) setShortAsk((current) => ({ ...current, [stage]: message }))
      showToast(message, "error")
    }
  }

  /** The server asks why an old-form stage completes below plan (409 SHORT_REASON_REQUIRED, or 422 on the reason). */
  function isShortReasonError(error: any, message: string) {
    const detail = error?.response?.data?.detail
    if (detail && typeof detail === "object" && detail.code === "SHORT_REASON_REQUIRED") return true
    return [409, 422].includes(Number(error?.response?.status)) && /short/i.test(message) && /reason|why/i.test(message)
  }

  // This document is the old card form only: there Packing and QC are still stages of their own
  // (batch-entry cards close them with Process and never open this form).
  const BULK_ENTRY_STAGES: StageName[] = ["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING", "QC"]

  // A stage counts as written on the card when it has any output, rejects or QC hold quantity.
  function stageHasActuals(stage: StageName) {
    const payload: any = completePayload(stage)
    const entry = stageForms[stage]?.entry_snapshot || {}
    return [payload?.output_qty, payload?.scrap_qty, stage === "QC" ? entry.hold_qty : 0].some((value) => Number(value || 0) > 0)
  }

  function openBulkStages(): Array<{ stage: StageName; filled: boolean }> {
    return stages
      .map((row: any) => row.stage_type as StageName)
      .filter((stage: StageName) => BULK_ENTRY_STAGES.includes(stage) && stageRow(stage)?.status !== "COMPLETED")
      .map((stage: StageName) => ({ stage, filled: stageHasActuals(stage) }))
  }

  // Whole card handed in at once: one request, saved in a single transaction in route order.
  // If the server rejects any stage, none of them is saved. The request id makes a retry after a
  // lost response safe (the server returns the first result instead of saving twice).
  async function saveAllFilledStages() {
    if (!jobCardId || completeBatchMutation.isPending) return
    const open = openBulkStages()
    const firstFilled = open.findIndex((row) => row.filled)
    if (firstFilled < 0) {
      showToast("Fill at least one stage from the card first.", "info")
      return
    }
    const lastFilled = open.map((row) => row.filled).lastIndexOf(true)
    const gap = open.slice(firstFilled, lastFilled + 1).find((row) => !row.filled)
    if (open[0] && !open[0].filled) {
      showToast(`${open[0].stage} comes first on this card. Fill it, or save the stages one at a time.`, "error")
      return
    }
    if (gap) {
      showToast(`${gap.stage} is empty between filled stages. Fill it from the card; stages are saved in route order.`, "error")
      return
    }
    const queue = open.filter((row) => row.filled).map((row) => row.stage)
    for (const stage of queue) {
      if (["SLITTING", "WINDER", "OVEN", "PROCESS"].includes(stage) && !stageAssignment(stage).machineId) {
        showToast(`${stage}: choose the machine it ran on (not planned yet). Nothing was saved.`, "error")
        return
      }
      if (STAGES_REQUIRING_SHIFT.includes(stage)) {
        const formEntry = stageForms[stage]?.entry_snapshot || {}
        if (!((formEntry.shift_code || "").toString().trim() || stageAssignment(stage).shiftCode)) {
          showToast(`${stage}: choose the shift written on the card. Nothing was saved.`, "error")
          return
        }
      }
      const qtyProblem = quantityProblem(stage)
      if (qtyProblem) {
        showToast(`${qtyProblem} Nothing was saved.`, "error")
        return
      }
    }
    const requestId = batchRequestId || (typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `batch-${Date.now()}`)
    setBatchRequestId(requestId)
    try {
      const response: any = await completeBatchMutation.mutateAsync({
        jobCardId,
        requestId,
        entries: queue.map((stage) => ({ ...completePayload(stage), stage })),
      })
      setBatchRequestId(null)
      for (const stage of queue) forgetOldDraft(stage)
      setShortAsk({})
      const result = response?.data || {}
      showStageSaved(`${(result.saved_stages || queue).map((stage: string) => stageWord(stage)).join(" → ")} saved as completed${result.replayed ? " (already saved earlier)" : ""}`, (result.results || []).flatMap((row: any) => stageWarnings({ warnings: row.warnings })))
      if (Array.isArray(result.external_pending) && result.external_pending.length) showToast(result.external_pending.join(" "), "error")
      setWholeCard(false)
    } catch (error: any) {
      if (error?.response) setBatchRequestId(null) // the server answered: a new attempt gets a new id
      const message = describeApiError(error, "Unable to save the card")
      // "Oven: … closes short …": show the reason picker on that stage of the form.
      const shortStage = isShortReasonError(error, message) ? queue.find((stage) => message.startsWith(`${stageWord(stage)}:`)) : undefined
      if (shortStage) setShortAsk((current) => ({ ...current, [shortStage]: message }))
      showToast(error?.response ? message : `${message}. The card may have been saved — press save again to check (it will not save twice).`, "error")
    } finally {
      jobCardQuery.refetch()
    }
  }

  function renderWholeCardEntry() {
    if (mode !== "supervisor" || !canSaveWholeCard) return null
    const rows = openBulkStages()
    if (rows.length < 2) return null
    const filled = rows.filter((row) => row.filled).length
    return (
      <section className="no-print flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card px-4 py-3" data-testid="whole-card-entry">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-foreground">Whole card entry</p>
          <p className="text-xs text-muted-foreground">
            {wholeCard
              ? "Every open stage is shown below. Fill what is written on the card, then save: all stages are saved together, or none if one is rejected."
              : "Card handed in with several stages written? Open every stage and save them together."}
          </p>
          {wholeCard ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {rows.map((row) => (
                <span key={row.stage} className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${row.filled ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" : "border-border bg-muted text-muted-foreground"}`}>
                  {row.filled ? <CheckCircle2 className="h-3 w-3" /> : null}{stageWord(row.stage)}
                </span>
              ))}
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => setWholeCard((value) => !value)} aria-pressed={wholeCard} data-testid="toggle-whole-card"
            className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-border bg-card px-4 py-2 text-sm font-semibold text-foreground">
            {wholeCard ? "Current stage only" : `Enter whole card (${rows.length} stages)`}
          </button>
          {wholeCard ? (
            <button
              type="button"
              onClick={saveAllFilledStages}
              disabled={!filled || completeBatchMutation.isPending}
              data-testid="save-all-filled-stages"
              className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-slate-900 px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              <CheckCircle2 className="h-4 w-4" />
              {completeBatchMutation.isPending ? "Saving card…" : filled ? `Save ${filled} stage${filled === 1 ? "" : "s"} together` : "Save stages together"}
            </button>
          ) : null}
        </div>
      </section>
    )
  }

  function renderWholeCardSections() {
    return openBulkStages().map((row) => (
      <div key={row.stage} className="space-y-3" data-testid={`whole-card-stage-${row.stage}`}>
        <div className="flex items-center justify-between rounded-xl border border-border bg-muted px-4 py-2">
          <span className="text-sm font-semibold text-foreground">{stageWord(row.stage)}</span>
          <span className="text-xs text-muted-foreground">{stageAssignment(row.stage).unplanned ? "Not planned yet — entry allowed, flagged as run before planning" : stageAssignment(row.stage).shiftLabel || ""}</span>
        </div>
        {renderCurrentStageSection(row.stage)}
      </div>
    ))
  }

  function sectionActions(stage: StageName) {
    if (mode !== "supervisor" || wholeCard) return null
    const disabled = !stageEditable(stage) || saveDraftMutation.isPending || completeStageMutation.isPending
    return (
      <div className="mt-3 flex flex-wrap gap-2 no-print">
        <button
          type="button"
          onClick={() => saveStage(stage, "draft")}
          disabled={disabled}
          className="inline-flex min-h-11 items-center gap-2 border border-slate-900 px-3 py-2 text-sm font-semibold text-foreground disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Save className="h-4 w-4" />
          Save Draft
        </button>
        <button
          type="button"
          onClick={() => saveStage(stage, "complete")}
          disabled={disabled}
          data-testid={`complete-stage-${stage}`}
          className="inline-flex min-h-11 items-center gap-2 bg-slate-900 px-3 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
        >
          <CheckCircle2 className="h-4 w-4" />
          Complete Stage
        </button>
      </div>
    )
  }

  function renderCurrentStageSection(stage: StageName) {
    if (stage === "SLITTING") return renderSlittingSection()
    if (stage === "WINDER") return renderWinderSection()
    if (stage === "OVEN") return renderOvenSection()
    if (stage === "PROCESS") return renderProcessSection()
    if (stage === "PACKING") return renderPackingSection()
    if (stage === "QC") return renderQcSection()
    return renderDispatchSection()
  }

  function renderLateQualityException() {
    const rows = Array.isArray(card?.quality_inspections) ? card.quality_inspections : []
    const late = rows.find((row: any) => row?.late_quality_exception || row?.evaluation?.late_quality_exception)
    if (!late) return null
    const evaluation = late.evaluation || {}
    const surviving = late.surviving_stock || evaluation.surviving_stock || []
    const shipments = late.earlier_shipments || evaluation.earlier_shipments || []
    return (
      <section data-testid="late-quality-exception" className="rounded-xl border border-signal-amber-line bg-signal-amber-soft px-4 py-3">
        <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-signal-amber-ink">
          {late.late_exception_label || evaluation.late_exception_label || "Late quality exception"}
        </div>
        <p className="mt-1 text-sm font-semibold text-signal-amber-ink">
          Measured and recorded clocks are distinct. Surviving stock is traced. Earlier shipment remains as it occurred.
        </p>
        <div className="mt-2 grid gap-2 text-sm text-signal-amber-ink md:grid-cols-2">
          <div data-testid="qc-measured-at">Measured {String(late.measured_at || evaluation.measured_at || "")}</div>
          <div data-testid="qc-recorded-at">Recorded {String(late.recorded_at || evaluation.recorded_at || "")}</div>
        </div>
        {surviving.length ? (
          <div className="mt-2 text-sm" data-testid="surviving-stock">
            Surviving {surviving.map((row: any) => `${row.kind} ${row.qty}`).join(" · ")}
          </div>
        ) : null}
        {shipments.length ? (
          <div className="mt-1 text-sm" data-testid="earlier-shipment">
            Earlier shipment {shipments.map((row: any) => `${row.status} ${row.qty}`).join(" · ")}
          </div>
        ) : null}
      </section>
    )
  }

  function renderRestrictedPhysicalOutput() {
    if (!restrictedPhysicalStage) return null
    return (
      <section
        data-testid="restricted-physical-output"
        className="rounded-xl border border-signal-amber-line bg-signal-amber-soft px-4 py-3"
      >
        <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-signal-amber-ink">
          Restricted physical output
        </div>
        <p className="mt-1 text-sm font-semibold text-signal-amber-ink">
          Actual production is retained. Failed quantity is not unrestricted good stock.
        </p>
        <div className="mt-2 grid gap-2 text-sm text-signal-amber-ink md:grid-cols-3">
          <div>Stage {restrictedPhysicalStage.stage_type}</div>
          <div data-testid="restricted-output-qty">Qty {formatNumber(restrictedPhysicalStage.output_qty, 0)}</div>
          <div data-testid="restricted-stock-status">
            {String(restrictedPhysicalStage.actuals_snapshot?.stock_status || "QC_HOLD")}
          </div>
        </div>
      </section>
    )
  }

  function renderCompactExecutionLayout() {
    const previousStageRows = stages.filter((row: any) => row.stage_type !== currentStage && row.status === "COMPLETED")
    // A string tag keeps React from remounting the column (and closing the details) on every refresh.
    const SideColumn: any = seasonalCard ? "details" : "div"
    return (
      <div className="w-full space-y-4">
        {mode === "view" && !seasonalCard ? (
          <div className="no-print flex flex-wrap items-center justify-between gap-3">
            <div className="text-sm text-muted-foreground">
              Snapshot Mode: <span className="font-semibold text-foreground">{card?.snapshot_mode}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={`/production/job-cards/${jobCardId}/print`}
                className="inline-flex items-center gap-2 rounded-xl border border-slate-900 px-4 py-2 text-sm font-semibold text-foreground"
              >
                <Printer className="h-4 w-4" />
                Print
              </Link>
              <Link
                href={`/production/entry/${jobCardId}`}
                className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-4 py-2 text-sm font-semibold text-white"
              >
                Open floor entry
              </Link>
              <a
                href={qrValue}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-4 py-2 text-sm font-semibold text-muted-foreground"
              >
                <Smartphone className="h-4 w-4" />
                Open mobile link
              </a>
            </div>
          </div>
        ) : null}
        {seasonalCard ? null : renderRestrictedPhysicalOutput()}
        {seasonalCard ? null : renderLateQualityException()}
        {!seasonalCard && keepDrafts ? <DraftRestoredBar savedAt={oldDraftAt} onDiscard={discardOldDrafts} testId="old-form-draft" className="no-print" /> : null}
        {seasonalCard ? null : renderWholeCardEntry()}
        {seasonalCard ? (
          <section className="rounded-xl border border-border bg-card p-4" data-testid="season-card-head">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-primary">Job card · enter what was written on the card</p>
                <h1 className="mt-1 text-2xl font-semibold tracking-tight">{card?.job_card_ref || card?.job_card_no || card?.id}</h1>
                <p className="mt-1 text-sm text-muted-foreground">
                  {[
                    documentSnapshot?.header?.customer_name,
                    documentSnapshot?.header?.product_size_label,
                    `${formatNumber(card?.released_qty || card?.planned_qty, 0)} pcs`,
                    `${formatNumber(targetBambooCount, 0)} bamboo × ${formatNumber(pcsPerBamboo, 0)} pcs`,
                    selectedBambooLength ? `${formatNumber(selectedBambooLength, 0)} mm bamboo` : "",
                    parchmentPattern && parchmentPattern !== "-" ? colourName(parchmentPattern) : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 no-print">
                <Link href={`/production/job-cards/${jobCardId}/print`} className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-3 py-2 text-sm font-semibold">
                  <Printer className="h-4 w-4" />
                  Print card
                </Link>
                <a href={qrValue} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-3 py-2 text-sm font-semibold text-muted-foreground">
                  <Smartphone className="h-4 w-4" />
                  Phone link
                </a>
              </div>
            </div>
          </section>
        ) : (
        <section className="overflow-hidden rounded-[2rem] border border-border bg-card shadow-[0_24px_80px_rgba(15,23,42,0.08)]">
          <div className="grid gap-0 xl:grid-cols-[minmax(0,1.55fr)_24rem]">
            <div className="border-b border-border bg-card px-6 py-6 text-foreground lg:border-b-0 lg:border-r">
              <div className="text-[11px] font-semibold uppercase tracking-[0.2em] text-primary">Production Execution</div>
              <h1 className="mt-2 text-3xl font-semibold tracking-tight">{card?.job_card_ref || card?.id}</h1>
              <p className="mt-2 max-w-3xl text-sm leading-6 text-muted-foreground">
                Shop-floor view driven from the saved manufacturing matrix. Assigned winder, bamboo target, recipe path, and current stage logging stay on one card so the operator and supervisor are reading the same truth.
              </p>
              <div className="mt-5 grid gap-3 [&>div]:min-w-0 [&>div>div:last-child]:break-words sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4">
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Customer</div><div className="mt-1 text-sm font-semibold">{documentSnapshot?.header?.customer_name || "-"}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Product</div><div className="mt-1 text-sm font-semibold">{documentSnapshot?.header?.product_code || card?.product_code || "-"}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Spec Ref</div><div className="mt-1 break-all text-sm font-semibold">{specReference}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Size</div><div className="mt-1 text-sm font-semibold">{documentSnapshot?.header?.product_size_label || "-"}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Current Stage</div><div className="mt-1 text-sm font-semibold">{currentStage}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Release Qty</div><div className="mt-1 text-sm font-semibold">{formatNumber(card?.released_qty || card?.planned_qty, 0)} pcs</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Assigned Winder</div><div className="mt-1 text-sm font-semibold">{selectedWinderLabel}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Pcs / Bamboo</div><div className="mt-1 text-sm font-semibold">{formatNumber(documentSnapshot?.header?.pcs_per_bamboo, 0)}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Bamboo Length</div><div className="mt-1 text-sm font-semibold">{formatNumber(selectedBambooLength, 0)} mm</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Parchment</div><div className="mt-1 text-sm font-semibold">{colourName(parchmentPattern)}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Release Lot</div><div className="mt-1 text-sm font-semibold">{card?.release_lot_id ? String(card.release_lot_id).slice(0, 8) : "-"}</div></div>
                <div><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Sales Line</div><div className="mt-1 text-sm font-semibold">{card?.sales_order_line_id ? String(card.sales_order_line_id).slice(0, 8) : "-"}</div></div>
              </div>
            </div>
            <div className="grid gap-3 bg-card px-6 py-6">
              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-2xl border border-border bg-card px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Target Bamboo</div><div className="mt-1 text-lg font-semibold text-foreground">{formatNumber(targetBambooCount, 0)}</div></div>
                <div className="rounded-2xl border border-border bg-card px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Open Segments</div><div className="mt-1 text-lg font-semibold text-foreground">{card?.open_segment_count ?? currentStageSegments.length}</div></div>
                <div className="rounded-2xl border border-border bg-card px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Current Machine</div><div className="mt-1 text-sm font-semibold text-foreground">{currentMachineLabel}</div></div>
                <div className="rounded-2xl border border-border bg-card px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Shift Slot</div><div className="mt-1 text-sm font-semibold text-foreground">{currentShiftLabel}</div></div>
              </div>
              {PLANNER_GATED_STAGES.includes(currentStage) ? (
                <div className={`rounded-2xl border px-4 py-3 ${plannerGateReady ? "border-signal-emerald-line bg-signal-emerald-soft" : "border-signal-amber-line bg-signal-amber-soft"}`}>
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Planner</div>
                  <div className="mt-1 text-sm font-semibold text-foreground">
                    {plannerGateReady ? "Planned" : "Not planned — entry allowed and flagged"}
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    {/* Planning never blocks the floor (client 2026-10-25/26): the stored planner reason is the old gate
                        instruction, so say what happens instead. */}
                    {plannerGateReady
                      ? `Planned for ${indianDay(card?.active_segment_plan_date || activeSegment?.plan_date) || "-"} · ${currentMachineLabel}`
                      : "This stage has no planner slot yet. Enter the run with the machine and shift written on the card; it is saved and flagged for the owner, never blocked."}
                  </div>
                </div>
              ) : null}
              <div
                data-testid="dispatch-gate"
                className={`rounded-2xl border px-4 py-3 ${dispatchGateBlocked ? "border-signal-rose-line bg-signal-rose-soft" : "border-signal-emerald-line bg-signal-emerald-soft"}`}
              >
                <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Dispatch Gate</div>
                <div className="mt-1 text-sm font-semibold text-foreground">{dispatchGateBlocked ? "Blocked" : "Ready"}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {dispatchGateBlocked
                    ? `Pending: ${incompleteUpstreamStages.join(", ")}${activeHoldCount > 0 ? ` | QC holds ${activeHoldCount}` : ""}`
                    : "Packing and QC are complete with no active hold."}
                </div>
              </div>
              <div className="rounded-2xl border border-border bg-card px-4 py-3">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Execution Target</div>
                    <div className="mt-1 text-sm font-semibold text-foreground">
                      {formatNumber(targetBambooCount, 0)} bamboo • {formatNumber(pcsPerBamboo, 0)} pcs/bamboo • {formatNumber(selectedBambooLength, 0)} mm
                    </div>
                    <div className="mt-1 text-[11px] text-muted-foreground">
                      Tube {formatNumber(tubeDryWeightG)} / {formatNumber(tubeWetWeightG)} g • Bamboo {formatNumber(bambooDryWeightG)} / {formatNumber(bambooWetWeightG)} g
                    </div>
                  </div>
                  <span
                    className={`inline-flex items-center rounded-full border px-3 py-1 text-[11px] font-semibold ${statusChipClass(
                      activeSegment?.status || card?.status || "PLANNED",
                    )}`}
                  >
                    {activeSegment?.status || card?.status || "PLANNED"}
                  </span>
                </div>
              </div>
              <div className="flex items-center gap-4 rounded-2xl border border-border bg-card px-4 py-3">
                <QRCodeSVG value={qrValue} size={72} />
                <div className="min-w-0">
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Scan Entry</div>
                  <div className="mt-1 text-sm font-semibold text-foreground">Scan with the phone camera to open this card&apos;s Log output and Log QC screen.</div>
                  <a href={qrValue} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 break-all text-[11px] text-signal-cyan-ink hover:text-signal-cyan-ink">
                    {qrValue}
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              </div>
            </div>
          </div>
        </section>
        )}

        <section className={seasonalCard ? "space-y-4" : "grid gap-5 xl:grid-cols-[minmax(0,1.45fr)_26rem]"}>
          <div className="space-y-4">
            {!seasonalCard && mode === "supervisor" && !materialPreparationOnly ? <BatchEntrySwitch card={card} onSwitched={() => { void jobCardQuery.refetch() }} /> : null}
            {card?.id ? <CardPlanPanel jobCardId={String(card.id)} plantId={card.plant_id ? String(card.plant_id) : undefined} open={mode !== "supervisor"} /> : null}
            {seasonalCard ? (
              <>
                <OldFormDrafts card={card} />
                <ContinuousJobCard key={card?.id} card={card} embedded initialStage={currentStage === "SLITTING" ? undefined : currentStage} />
              </>
            ) : wholeCard && mode === "supervisor" ? renderWholeCardSections() : (<>
            <section className="rounded-[1.35rem] border border-border bg-card p-4 shadow-sm">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">Current stage logging</div>
                  <h2 className="mt-1 text-lg font-semibold text-foreground">{currentStage} actual output capture</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Enter only the live output, rejects, timings, and measured dimensions for the active segment. Manufacturing recipe, bamboo math, and packaging truth stay readonly on the right.
                  </p>
                </div>
                <div className="rounded-full border border-border bg-muted px-3 py-1 text-[11px] font-semibold text-muted-foreground">
                  {activeSegment?.shift_code || "Open segment"}
                </div>
              </div>
            </section>
            {renderCurrentStageSection(currentStage)}
            <section className="rounded-[1.35rem] border border-border bg-card p-4 shadow-sm" data-testid="physical-tool-issue">
              {renderToolAssignment(currentStage)}
            </section>
            </>)}
          </div>
          {/* Seasonal cards: the entry desk gets the full width; the spec, recipe and bamboo math fold below it. */}
          <SideColumn className={seasonalCard ? "jc-card-details rounded-xl border border-border bg-card p-4 [&>section]:mt-4" : "space-y-4"} data-testid={seasonalCard ? "season-card-details" : undefined}>
            {seasonalCard ? <summary className="cursor-pointer text-sm font-semibold">Card details · spec, recipe, bamboo math, notch, earlier stages</summary> : null}
            <section className="rounded-[1.4rem] border border-border bg-card p-5 shadow-sm">
              <div className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">Manufacturing Truth</div>
              <div className="mt-4 grid gap-3">
                <div className="rounded-xl border border-border bg-muted px-4 py-3">
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Spec + Manufacturing Matrix</div>
                  <div className="mt-2 grid gap-2 text-sm text-muted-foreground sm:grid-cols-2">
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Spec Ref</div>
                      <div className="mt-1 font-semibold text-foreground">{specReference}</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Mandrel</div>
                      <div className="mt-1 font-semibold text-foreground">{mandrelLabel}</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">ID Band</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(clientSpec?.id?.min)} / {formatNumber(clientSpec?.id?.avg)} / {formatNumber(clientSpec?.id?.max)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">OD Band</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(clientSpec?.od?.min)} / {formatNumber(clientSpec?.od?.avg)} / {formatNumber(clientSpec?.od?.max)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Wall Thickness</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(clientSpec?.thickness?.avg, 4)} mm
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Required CS</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(manufacturingSpec?.final_required_cs)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Notch Direction</div>
                      <div className="mt-1 font-semibold text-foreground">{documentSnapshot?.setup_tooling?.notch_direction || documentSnapshot?.setup_tooling?.tube_direction || "-"}</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Wet Rule</div>
                      <div className="mt-1 font-semibold text-foreground">
                        Dry ÷ {Number(1 - Number(recipeSummary?.drying_percent || 0) / 100).toFixed(3)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Tube Dry / Wet</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(tubeDryWeightG)} / {formatNumber(tubeWetWeightG)} g
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Weight / mm</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(weightPerMmG, 4)} g
                      </div>
                    </div>
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3">
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Paper Recipe to Follow</div>
                  {recipeRows.length === 0 ? (
                    <div className="mt-2 text-sm text-muted-foreground">Recipe rows were not captured on this snapshot.</div>
                  ) : (
                    <div className="mt-3 space-y-2">
                      {recipeRows.map((row: any, index: number) => (
                        <div key={`${row.paper_id || row.code || "recipe"}-${index}`} className="rounded-lg border border-border bg-card px-3 py-2">
                          <div className="flex items-center justify-between gap-3">
                            <div className="text-sm font-semibold text-foreground">
                              {row.code || "PAPER"} · {row.variety || row.category || "Paper"}
                            </div>
                            <div className="text-xs font-medium text-muted-foreground">
                              {formatNumber(row.plyCount || row.actualPlyCount, 0)} plies
                            </div>
                          </div>
                          <div className="mt-1 text-xs text-muted-foreground">
                            {formatNumber(row.gsm, 0)} GSM · BF {formatNumber(row.bfPerPly, 0)} · Thickness {formatNumber(row.thicknessPerPly, 4)} mm · Weight / tube {formatNumber(row.weightAllPly || row.totalWeightG, 2)} g · Positions {row.positionsText || "-"}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3">
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Bamboo to Be Made</div>
                  <div className="mt-2 grid gap-2 text-sm text-muted-foreground sm:grid-cols-2">
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Target Bamboo</div>
                      <div className="mt-1 font-semibold text-foreground">{formatNumber(targetBambooCount, 0)}</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Pcs / Bamboo</div>
                      <div className="mt-1 font-semibold text-foreground">{formatNumber(pcsPerBamboo, 0)}</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Bamboo Length</div>
                      <div className="mt-1 font-semibold text-foreground">{formatNumber(selectedBambooLength, 0)} mm</div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Usable / Trim</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(usableBambooLength, 0)} / {formatNumber(trimLossMm, 0)} mm
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Tube Dry / Wet</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(tubeDryWeightG)} / {formatNumber(tubeWetWeightG)} g
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Finished Tubes Dry / Wet</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(bambooDryWeightG)} / {formatNumber(bambooWetWeightG)} g
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Trim Dry / Wet</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(bambooTrimDryWeightG)} / {formatNumber(bambooTrimWetWeightG)} g
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.16em] text-muted-foreground">Whole Bamboo Dry / Wet</div>
                      <div className="mt-1 font-semibold text-foreground">
                        {formatNumber(wholeBambooDryWeightG)} / {formatNumber(wholeBambooWetWeightG)} g
                      </div>
                    </div>
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3">
                  <div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Glue + Bridge</div>
                  <div className="mt-1 text-sm font-semibold text-foreground">
                    Base {formatNumber(recipeSummary?.glue_base_percent)}% · Parchment {formatNumber(recipeSummary?.parchment_percent)}% · Drying {formatNumber(recipeSummary?.drying_percent)}%
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    Paper {formatNumber(recipeSummary?.paper_total_g)} g · Glue {formatNumber(recipeSummary?.adhesive_total_g)} g · Parchment {formatNumber(recipeSummary?.parchment_weight_g)} g · Delta {formatNumber(recipeSummary?.weight_match_delta_g)} g
                  </div>
                  <div className="mt-2 space-y-1 text-xs text-muted-foreground">
                    {adhesiveComponents.length === 0 ? (
                      <div>No adhesive mix was captured on this snapshot.</div>
                    ) : (
                      adhesiveComponents.map((component: any, index: number) => (
                        <div key={`${component.name || "adhesive"}-${index}`}>
                          {component.name || "Adhesive"} · ratio {formatNumber(component.ratio_percent)}%
                        </div>
                      ))
                    )}
                  </div>
                </div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Parchment Pattern</div><div className="mt-1 text-sm font-semibold text-foreground">{colourName(parchmentPattern)}</div><div className="mt-1 text-xs text-muted-foreground">{parchmentFamily} family</div></div>
                {parchmentResolution === "CONFLICT" ? (
                  <div data-testid="parchment-conflict-banner" className="rounded-xl border border-signal-amber-line bg-signal-amber-soft px-4 py-3">
                    <div className="text-[11px] uppercase tracking-[0.16em] text-signal-amber-ink">Parchment / spec mismatch</div>
                    <div className="mt-1 text-sm font-semibold text-signal-amber-ink">Controlled conflict — approved recipe parchment was not rewritten.</div>
                    <div className="mt-1 text-xs text-signal-amber-ink">Recipe {String(approvedParchmentColor || "—")} · Ordered {String(parchmentConflict?.ordered_color || documentSnapshot?.header?.ordered_parchment_color || "—")}</div>
                  </div>
                ) : null}
                <div className="rounded-xl border border-border bg-muted px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Notch</div><div className="mt-1 text-sm font-semibold text-foreground">{documentSnapshot?.setup_tooling?.notch_type || "No notch"}</div><div className="mt-1 text-xs text-muted-foreground">Distance {documentSnapshot?.setup_tooling?.notch_distance || "-"} · Depth {documentSnapshot?.setup_tooling?.notch_depth || "-"} · Direction {documentSnapshot?.setup_tooling?.notch_direction || documentSnapshot?.setup_tooling?.tube_direction || "-"}</div><div className="mt-1 text-xs text-muted-foreground">Blade {documentSnapshot?.setup_tooling?.blade || "-"} · Holder {documentSnapshot?.setup_tooling?.notching_holder || documentSnapshot?.setup_tooling?.holder || "-"} · Punch {documentSnapshot?.setup_tooling?.punch || "-"}</div></div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Packing</div><div className="mt-1 text-sm font-semibold text-foreground">{documentSnapshot?.setup_tooling?.packing_instructions || "Packed by route stage when required"}</div><div className="mt-1 text-xs text-muted-foreground">{documentSnapshot?.setup_tooling?.box_code || "-"} · {documentSnapshot?.setup_tooling?.box_size || "-"} · {documentSnapshot?.setup_tooling?.qty_per_box || "-"} / box</div></div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Bamboo Math</div><div className="mt-1 text-sm font-semibold text-foreground">{formatNumber(documentSnapshot?.header?.target_bamboo_count, 0)} bamboo target · {formatNumber(documentSnapshot?.header?.pcs_per_bamboo, 0)} pcs/bamboo</div><div className="mt-1 text-xs text-muted-foreground">{formatNumber(selectedBambooLength, 0)} mm selected · {formatNumber(usableBambooLength, 0)} mm usable · {formatNumber(trimLossMm, 0)} mm trim</div></div>
                <div className="rounded-xl border border-border bg-muted px-4 py-3"><div className="text-[11px] uppercase tracking-[0.16em] text-muted-foreground">Output Truth</div><div className="mt-1 text-sm font-semibold text-foreground">{formatNumber(wipQty, 0)} open pcs · {formatNumber(documentSnapshot?.material_truth?.produced_output_qty, 0)} produced · {formatNumber(documentSnapshot?.material_truth?.packed_qty, 0)} packed</div></div>
              </div>
            </section>

            <section data-testid="job-card-notch-diagram" className="rounded-[1.4rem] border border-border bg-card p-5 shadow-sm">
              <NotchDiagramPanel
                data={{
                  title: "From the approved spec snapshot on this job card",
                  tubeLengthMm: parseFloat(String(clientSpec?.length?.avg ?? documentSnapshot?.header?.tube_length_mm ?? "")) || 0,
                  notchDistanceMm: parseFloat(String(documentSnapshot?.setup_tooling?.notch_distance ?? "")) || 0,
                  notchDepthMm: parseFloat(String(documentSnapshot?.setup_tooling?.notch_depth ?? "")) || 0,
                  notchType: documentSnapshot?.setup_tooling?.notch_type || "",
                  tubeDirection: documentSnapshot?.setup_tooling?.notch_direction || documentSnapshot?.setup_tooling?.tube_direction || "",
                  outerDiameterMm: parseFloat(String(clientSpec?.od?.avg ?? "")) || 0,
                }}
                className="!border-0 !p-0"
              />
            </section>

            <section className="rounded-[1.4rem] border border-border bg-card p-5 shadow-sm">
              <div className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-foreground">Previous Stage Actuals</div>
              <div className="mt-4 space-y-3">
                {previousStageRows.length === 0 ? (
                  <div className="rounded-xl border border-border bg-muted px-4 py-4 text-sm text-muted-foreground">No completed upstream stage is recorded yet.</div>
                ) : (
                  previousStageRows.map((row: any) => (
                    <div key={row.stage_type} className="rounded-xl border border-border bg-muted px-4 py-3">
                      <div className="flex items-center justify-between gap-3">
                        <div className="text-sm font-semibold text-foreground">{row.stage_type}</div>
                        <span className={`rounded-full border px-3 py-1 text-[11px] font-semibold ${statusChipClass(row.status || "COMPLETED")}`}>{row.status}</span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-muted-foreground">
                        <div>Output: {formatNumber(row.output_qty, 0)}</div>
                        <div>Scrap: {formatNumber(row.scrap_qty, 0)}</div>
                        <div>Card start (A): {formatStageTime(row.actual_start, true) || "-"}</div>
                        <div>Card end (B): {formatStageTime(row.actual_end, true) || "-"}</div>
                        <div>Cycle: {formatMinutes(row.actuals_snapshot?.time_reconciliation?.cycle_time_minutes) || "-"}</div>
                        <div>
                          Entered: {formatStageTime(row.actuals_snapshot?.time_reconciliation?.entered_at || row.entered_at, true) || "-"}
                          {row.actuals_snapshot?.time_reconciliation?.late_entry ? (
                            <span className="ml-1 rounded-full bg-amber-100 px-2 py-0.5 font-semibold text-amber-800">late</span>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>
          </SideColumn>
        </section>
      </div>
    )
  }

  function renderAssignmentWarning(stage: StageName) {
    const assignment = stageAssignment(stage)
    const outsideWindow = stage === currentStage && PLANNER_GATED_STAGES.includes(stage) && !plannerGateReady
    if (!assignment.unplanned && !outsideWindow) return null
    const department = stage === "WINDER" ? "WINDER" : stage
    const options = (Array.isArray(allMachinesQuery.data) ? allMachinesQuery.data : []).filter(
      (machine: any) => String(machine?.department || machine?.machine_type || "").toUpperCase() === department && machine?.is_active !== false,
    )
    const editable = stageEditable(stage)
    return (
      <div className="mt-3 space-y-2 rounded-xl border border-signal-amber-line bg-signal-amber-soft px-3 py-3 text-sm text-signal-amber-ink no-print" data-testid={`unplanned-${stage.toLowerCase()}`}>
        <p>
          <span className="font-semibold">Not planned yet.</span>{" "}
          {assignment.unplanned
            ? "You can still enter this run: choose the machine and shift written on the card. The stage is placed on that shift and the run is flagged for the owner as run before planning."
            : "Its planner slot is old or missing. The run can still be entered on the machine and shift written on the card; it is flagged for the owner, never blocked."}
        </p>
        {editable && !assignment.plannedMachineId ? (
          <label className="flex flex-wrap items-center gap-2 text-[13px] font-semibold">
            Machine it ran on *
            <select
              data-testid={`unplanned-machine-${stage.toLowerCase()}`}
              value={stageForms[stage]?.entry_snapshot?.machine_pick || ""}
              onChange={(event) => updateSnapshotField(stage, "machine_pick", event.target.value)}
              className="h-11 w-full min-w-0 rounded-lg border border-border bg-card px-2 text-[13px] font-medium text-foreground sm:w-auto sm:min-w-[200px]"
            >
              <option value="">Choose machine</option>
              {options.map((machine: any) => <option key={machine.id} value={machine.id}>{machine.name || machine.code}</option>)}
            </select>
          </label>
        ) : null}
      </div>
    )
  }

  function renderSlittingSection() {
    const stage = "SLITTING" as StageName
    const stageData = stageRow(stage)
    const assignment = stageAssignment(stage)
    if (!stageData && !card.requires_slitting) return null
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Slitting Section</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          <LabeledValue label="Planned Slitter" value={entry.slitter_no || assignment.machineLabel || "Unscheduled"} />
          <LabeledValue label="Planned Shift" value={assignment.shiftLabel || "-"} />
          {renderOperatorPicker(stage, "Operator Name", "operator_name")}
          {renderSimpleField(stage, "Supervisor Sign", "supervisor_sign")}
          {renderSimpleField(stage, "QC Sign", "qc_sign")}
          {renderSimpleField(stage, "Start Time (A) — optional", "start_time", "datetime-local")}
          {renderSimpleField(stage, "End Time (B) — optional", "end_time", "datetime-local")}
          {renderCycleTime(stage)}
          {renderSimpleField(stage, "Parent Reel ID", "parent_reel_id")}
          {renderSimpleField(stage, "Child Reel IDs", "child_reel_ids_text")}
          {renderShiftPicker(stage)}
        </div>
        {renderLateEntryWarning(stage)}

        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="bg-muted text-left">
              <th className="border border-border px-2 py-2">Slit Output Weight (kg)</th>
              <th className="border border-border px-2 py-2">Trim / Wastage (kg)</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              {stageEditable(stage) ? (
                <>
                  <td className="border border-border px-2 py-2"><TextInput type="number" value={entry.slit_output_weight_kg} onChange={(next) => updateSnapshotField(stage, "slit_output_weight_kg", next)} /></td>
                  <td className="border border-border px-2 py-2"><TextInput type="number" value={entry.trim_wastage_weight_kg} onChange={(next) => updateSnapshotField(stage, "trim_wastage_weight_kg", next)} /></td>
                </>
              ) : (
                <>
                  <td className="border border-border px-2 py-2">{entry.slit_output_weight_kg || ""}</td>
                  <td className="border border-border px-2 py-2">{entry.trim_wastage_weight_kg || ""}</td>
                </>
              )}
            </tr>
          </tbody>
        </table>

        {renderNotes(stage)}
        {renderAssignmentWarning(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderSimpleField(stage: StageName, label: string, field: string, type: "text" | "number" | "date" | "datetime-local" = "text") {
    const value = stageForms[stage]?.entry_snapshot?.[field] ?? ""
    if (!stageEditable(stage)) {
      return <LabeledValue label={label} value={value} />
    }
    return (
      <div className="border border-border px-2 py-2">
        <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{label}</div>
        <div className="mt-1">
          <TextInput type={type} value={value} onChange={(next) => updateSnapshotField(stage, field, next)} />
        </div>
      </div>
    )
  }

  function renderToolAssignment(stage: StageName) {
    const rows = Array.isArray(toolAssetsQuery.data) ? toolAssetsQuery.data : []
    const assigned = rows.filter(
      (asset: any) =>
        String(asset.current_job_card_id || "") === String(card?.id || "") &&
        String(asset.current_stage_type || "").toUpperCase() === stage,
    )
    const available = rows.filter((asset: any) => asset.status === "AVAILABLE")
    const selectedId = toolSelection[stage] || ""
    if (!stageEditable(stage)) {
      return <LabeledValue label="Physical Tools" value={assigned.map((asset: any) => asset.asset_no).join(", ") || "-"} />
    }
    const issueSelected = async () => {
      if (!selectedId || !card?.id) return
      try {
        await issueToolMutation.mutateAsync({ id: selectedId, data: { job_card_id: card.id, stage_type: stage } })
        const nextIds = Array.from(new Set([...assigned.map((asset: any) => asset.id), selectedId]))
        updateSnapshotField(stage, "tool_asset_ids", nextIds.join(","))
        setToolSelection((current) => ({ ...current, [stage]: "" }))
        showToast("Physical tool issued and linked to this stage", "success")
      } catch (error: any) {
        showToast(describeApiError(error, "Physical tool could not be issued"), "error")
      }
    }
    return (
      <div className="border border-border px-2 py-2 md:col-span-3">
        <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Physical Tool Issue</div>
        <div className="mt-2 flex flex-col gap-2 sm:flex-row">
          <select
            value={selectedId}
            onChange={(event) => setToolSelection((current) => ({ ...current, [stage]: event.target.value }))}
            aria-label={`Physical tool for ${stageWord(stage).toLowerCase()}`}
            className="h-11 min-h-11 w-full min-w-0 shrink-0 border border-border bg-card px-2 text-sm sm:w-auto sm:flex-1"
          >
            <option value="">Scan or select an available QR asset</option>
            {available.map((asset: any) => (
              <option key={asset.id} value={asset.id}>{asset.asset_no} · {asset.definition_name} · {asset.location_label || "Unlocated"}</option>
            ))}
          </select>
          <button type="button" onClick={issueSelected} disabled={!selectedId || issueToolMutation.isPending} className="min-h-11 shrink-0 bg-primary px-4 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50">
            Issue to {stageWord(stage).toLowerCase()}
          </button>
        </div>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {assigned.map((asset: any) => <span key={asset.id} className="border border-signal-cyan-line bg-signal-cyan-soft px-2 py-1 text-xs font-semibold text-signal-cyan-ink">{asset.asset_no} · {asset.definition_name}</span>)}
          {!assigned.length ? <span className="text-xs text-muted-foreground">No physical tool issued to this stage.</span> : null}
        </div>
      </div>
    )
  }

  function employeesForStage(stage: StageName) {
    const wanted = String(stage || "").toUpperCase()
    const matched = activeEmployees.filter((emp: any) => {
      const dept = String(emp.department || "").toUpperCase()
      if (dept && dept === wanted) return true
      const skills = String(emp.skills || "").toUpperCase()
      if (!skills) return false
      return skills
        .split(/[,;/|]/)
        .map((token: string) => token.trim())
        .filter(Boolean)
        .includes(wanted)
    })
    // Never show an empty dropdown — fall back to all active employees.
    return matched.length > 0 ? matched : activeEmployees
  }

  function renderOperatorPicker(
    stage: StageName,
    label: string,
    field: string = "operator_name",
    idField: string = "operator_employee_id",
  ) {
    const value = stageForms[stage]?.entry_snapshot?.[field] ?? ""
    if (!stageEditable(stage)) {
      return <LabeledValue label={label} value={value} />
    }
    // Graceful fallback: if the employee master failed to load, keep free-text entry so logging is never blocked.
    if (employeesLoadFailed) {
      return renderSimpleField(stage, label, field)
    }
    const selectedId = stageForms[stage]?.entry_snapshot?.[idField] ?? ""
    const options = employeesForStage(stage)
    // If the saved name isn't a known employee, keep it visible as a free-text legacy value.
    const hasLegacyName = Boolean(value) && !options.some((emp: any) => String(emp.name || "") === String(value))
    return (
      <div className="border border-border px-2 py-2">
        <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{label}</div>
        <div className="mt-1">
          <select
            value={selectedId ? String(selectedId) : ""}
            onChange={(event) => {
              const empId = event.target.value
              const emp = options.find((candidate: any) => String(candidate.id) === empId)
              updateStageForm(stage, (current) => ({
                ...current,
                entry_snapshot: {
                  ...(current.entry_snapshot || {}),
                  [field]: emp ? String(emp.name || "") : "",
                  [idField]: emp ? String(emp.id) : "",
                },
              }))
            }}
            className="h-11 w-full rounded-2xl border border-border bg-card/95 px-3 text-sm font-medium text-foreground shadow-sm"
          >
            <option value="">{hasLegacyName ? value : "Select operator…"}</option>
            {options.map((emp: any) => (
              <option key={String(emp.id)} value={String(emp.id)}>
                {emp.name}{emp.employee_code ? ` — ${emp.employee_code}` : ""}
              </option>
            ))}
          </select>
        </div>
      </div>
    )
  }

  function renderLateEntryWarning(stage: StageName) {
    const entry = stageForms[stage]?.entry_snapshot
    if (!entry) return null
    if (!stageEditable(stage)) return renderTimeReconciliation(stage)
    const hoursLate = computeHoursLate(entry.end_time)
    if (hoursLate <= LATE_ENTRY_THRESHOLD_HOURS) return null
    const hoursLabel = hoursLate >= 24 ? `${Math.round(hoursLate / 24 * 10) / 10} days` : `${Math.round(hoursLate * 10) / 10} hours`
    return (
      <div className="mt-2 rounded-md border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-xs font-semibold text-signal-amber-ink no-print">
        Recording {hoursLabel} late — confirm shift selection below.
      </div>
    )
  }

  function renderCycleTime(stage: StageName) {
    const entry = stageForms[stage]?.entry_snapshot || {}
    return <LabeledValue label="Cycle Time (B-A)" value={cycleTimeFromCard(entry.start_time, entry.end_time) || entry.cycle_time || "-"} />
  }

  // Card time vs. system entry time, kept for supervisor reconciliation.
  function renderTimeReconciliation(stage: StageName) {
    const row = stageRow(stage)
    const record = row?.actuals_snapshot?.time_reconciliation
    if (!row || (!record && !row.actual_end)) return null
    const cardStart = formatStageTime(row.actual_start, true) || "-"
    const cardEnd = formatStageTime(row.actual_end, true) || "-"
    const entered = formatStageTime(record?.entered_at || row.entered_at, true) || "-"
    const lag = record?.entry_lag_minutes
    const late = Boolean(record?.late_entry)
    const source = record?.time_source || "LEGACY"
    return (
      <div
        className={`mt-2 grid gap-1 rounded-md border px-3 py-2 text-xs no-print md:grid-cols-4 ${
          late || source !== "CARD" ? "border-amber-300 bg-amber-50 text-amber-900" : "border-slate-200 bg-slate-50 text-slate-700"
        }`}
      >
        <div><span className="font-semibold">Card A → B:</span> {cardStart} → {cardEnd}</div>
        <div><span className="font-semibold">Cycle:</span> {formatMinutes(record?.cycle_time_minutes) || "-"}</div>
        <div><span className="font-semibold">Entered:</span> {entered}{lag != null ? ` (+${formatMinutes(lag)})` : ""}</div>
        <div className="font-semibold">
          {source === "CARD" ? (late ? "Late entry — reconcile" : "Card time") : source === "SYSTEM_ENTRY" ? "No card time (override)" : "Legacy entry"}
        </div>
      </div>
    )
  }

  function renderShiftPicker(stage: StageName) {
    const currentValue = canonicalShift(stageForms[stage]?.entry_snapshot?.shift_code) || ""
    const isRequired = STAGES_REQUIRING_SHIFT.includes(stage)
    const label = `Shift${isRequired ? " *" : ""}`
    if (!stageEditable(stage)) {
      const display = currentValue || stageAssignment(stage).shiftCode || "-"
      return <LabeledValue label="Shift" value={display} />
    }
    const options = shiftOptions
    return (
      <div className={`border px-2 py-2 ${isRequired && !currentValue ? "border-amber-400 bg-signal-amber-soft" : "border-border"}`}>
        <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{label}</div>
        <div className="mt-1">
          <select
            value={currentValue || ""}
            onChange={(event) => updateSnapshotField(stage, "shift_code", event.target.value)}
            className="h-11 w-full rounded-2xl border border-border bg-card/95 px-3 text-sm font-medium text-foreground shadow-sm"
          >
            <option value="">{isRequired ? "Select shift…" : "Optional"}</option>
            {options.map((opt) => (
              <option key={opt.code} value={opt.code}>
                {opt.code === "SHIFT_A" ? "Shift A" : "Shift B"}{opt.name && !/^shift [ab]$/i.test(opt.name) ? ` — ${opt.name}` : ""}
              </option>
            ))}
          </select>
        </div>
        {isRequired && !currentValue ? (
          <div className="mt-1 text-[10px] font-semibold text-signal-amber-ink">Shift selection is required for this stage.</div>
        ) : null}
      </div>
    )
  }

  function renderNotes(stage: StageName) {
    const value = stageForms[stage]?.remarks ?? ""
    const overrideReason = stageForms[stage]?.override_reason ?? ""
    if (!value && !overrideReason && !stageEditable(stage)) return null
    if (!stageEditable(stage)) {
      return (
        <div className="mt-3 border border-border px-3 py-2 text-sm text-muted-foreground">
          <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Notes</div>
          <div className="mt-1 whitespace-pre-wrap">{value || "-"}</div>
          {overrideReason ? (
            <>
              <div className="mt-3 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Override Reason</div>
              <div className="mt-1 whitespace-pre-wrap">{overrideReason}</div>
            </>
          ) : null}
        </div>
      )
    }
    return (
      <div className="mt-3 border border-border px-3 py-2">
        <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Notes</div>
        <textarea
          value={value}
          onChange={(event) =>
            updateStageForm(stage, (current) => ({ ...current, remarks: event.target.value }))
          }
          rows={2}
          className="mt-1 w-full border border-border px-2 py-2 text-sm"
        />
        <div className="mt-3">
          <ReasonPicker
            category="OVERRIDE"
            plantId={card?.plant_id ? String(card.plant_id) : undefined}
            value={stageForms[stage]?.override || EMPTY_REASON}
            onChange={(next) => updateStageForm(stage, (current) => ({ ...current, override: next }))}
            showErrors={Boolean(stageForms[stage]?.override?.code)}
            required={false}
            compact
            label="Override reason (only to complete out of sequence, past a QC hold or over capacity)"
            testIdPrefix={`v1-override-${stage}`}
          />
        </div>
        {shortAsk[stage] || stageForms[stage]?.short_reason?.code ? (
          <div className="mt-3 space-y-2 border-t border-border pt-3" data-testid={`v1-short-${stage}`}>
            {shortAsk[stage] ? (
              <p role="alert" className="rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-sm text-signal-amber-ink" data-testid={`v1-short-${stage}-message`}>
                {shortAsk[stage]}
              </p>
            ) : null}
            <ReasonPicker
              category="STAGE_SHORT_CLOSE"
              plantId={card?.plant_id ? String(card.plant_id) : undefined}
              value={stageForms[stage]?.short_reason || EMPTY_REASON}
              onChange={(next) => updateStageForm(stage, (current) => ({ ...current, short_reason: next }))}
              showErrors={Boolean(shortAsk[stage])}
              compact
              label="Why does it close short?"
              testIdPrefix={`v1-short-${stage}`}
            />
          </div>
        ) : null}
      </div>
    )
  }

  function renderWinderSection() {
    const stage = "WINDER" as StageName
    const stageData = stageRow(stage)
    const assignment = stageAssignment(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    const winderEntryRules = inspectionFrozenRules(stageQcInspection("WINDER"), frozenQcProfile(), "WINDER")
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Winder Section</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          <LabeledValue label="Planned Winder" value={entry.winder_no || assignment.machineLabel || "Unscheduled"} />
          <LabeledValue label="Planned Shift" value={assignment.shiftLabel || "-"} />
          {renderOperatorPicker(stage, "Operator Name", "operator_name")}
          {renderSimpleField(stage, "Supervisor Sign", "supervisor_sign")}
          {renderSimpleField(stage, "QC Sign", "qc_sign")}
          {renderSimpleField(stage, "Start Time (A) — optional", "start_time", "datetime-local")}
          {renderSimpleField(stage, "End Time (B) — optional", "end_time", "datetime-local")}
          {renderCycleTime(stage)}
          {renderToolAssignment(stage)}
          {renderShiftPicker(stage)}
        </div>
        {renderLateEntryWarning(stage)}

        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="bg-muted text-left">
              <th className="border border-border px-2 py-2">Produced Qty <span className="font-normal text-muted-foreground">(bamboo)</span></th>
              <th className="border border-border px-2 py-2">Accepted Qty <span className="font-normal text-muted-foreground">(bamboo)</span></th>
              <th className="border border-border px-2 py-2">Rejected Qty <span className="font-normal text-muted-foreground">(auto)</span></th>
              <th className="border border-border px-2 py-2">Reject Reason Code</th>
            </tr>
          </thead>
          <tbody>
            {(() => {
              const produced = winderQty(entry.bamboo_count_produced, entry.winding_meters_produced)
              const accepted = winderQty(entry.accepted_bamboo_count, entry.accepted_winding_meters)
              const rejected = produced != null && accepted != null ? Math.max(0, produced - accepted) : null
              const overAccepted = produced != null && accepted != null && accepted > produced
              return (
                <tr>
                  {stageEditable(stage) ? (
                    <>
                      <td className="border border-border px-2 py-2"><TextInput type="number" value={entry.bamboo_count_produced !== "" && entry.bamboo_count_produced != null ? entry.bamboo_count_produced : produced ?? ""} testId="winder-produced-qty" onChange={(next) => updateWinderQty("bamboo_count_produced", next)} /></td>
                      <td className="border border-border px-2 py-2">
                        <TextInput type="number" value={entry.accepted_bamboo_count !== "" && entry.accepted_bamboo_count != null ? entry.accepted_bamboo_count : accepted ?? ""} testId="winder-accepted-qty" onChange={(next) => updateWinderQty("accepted_bamboo_count", next)} />
                        {overAccepted ? <p className="mt-1 text-xs font-semibold text-signal-rose-ink">Accepted cannot be more than produced.</p> : null}
                      </td>
                      <td className="border border-border bg-muted px-2 py-2 font-semibold tabular-nums text-foreground" data-testid="winder-rejected-qty">{rejected != null ? formatNumber(rejected, 2) : "—"}</td>
                      <td className="min-w-[12rem] border border-border px-2 py-2">{renderRejectPicker(stage, entry) || <span className="text-xs text-muted-foreground">No rejects</span>}</td>
                    </>
                  ) : (
                    <>
                      <td className="border border-border px-2 py-2">{produced != null ? formatNumber(produced, 2) : ""}</td>
                      <td className="border border-border px-2 py-2">{accepted != null ? formatNumber(accepted, 2) : ""}</td>
                      <td className="border border-border px-2 py-2">{rejected != null ? formatNumber(rejected, 2) : ""}</td>
                      <td className="border border-border px-2 py-2">{entry.reject_reason_label ? entry.reject_reason : entry.reject_reason_code || ""}</td>
                    </>
                  )}
                </tr>
              )
            })()}
          </tbody>
        </table>
        <div className="mt-2 text-xs font-semibold text-muted-foreground">
          Rejected = Produced − Accepted.{pcsPerBamboo > 0 ? ` Pieces equivalent: produced ${formatNumber((winderQty(entry.bamboo_count_produced, entry.winding_meters_produced) || 0) * pcsPerBamboo, 0)} · accepted ${formatNumber((winderQty(entry.accepted_bamboo_count, entry.accepted_winding_meters) || 0) * pcsPerBamboo, 0)} pcs (${formatNumber(pcsPerBamboo, 0)} pcs/bamboo).` : ""}
        </div>

        <div className="mt-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Dimension readings — height of bamboo, not tube length</div>
        <table className="mt-1 w-full border-collapse text-sm">
          <thead>
            <tr className="bg-muted text-left">
              {(["height", "id", "od", "weight", "cs"] as const).map((code) => {
                const rule = winderEntryRules.find((item) => item.code === code) || null
                const label = { height: "Height of bamboo", id: "I.D.", od: "O.D.", weight: "Weight", cs: "C.S." }[code]
                return (
                  <th key={code} className="border border-border px-2 py-2">
                    {label}
                    <span className="block text-[10px] font-medium normal-case text-muted-foreground" data-testid={`winder-allowed-${code}`}>
                      {rule ? formatAllowedRange(rule) : "Allowed: not configured"}
                    </span>
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {(entry.dimension_readings || []).map((row: any, index: number) => (
              <tr key={`winder-row-${index}`}>
                {stageEditable(stage) ? (
                  <>
                    {(["height", "id", "od", "weight", "cs"] as const).map((code) => (
                      <td key={code} className="border border-border px-2 py-2">
                        <TextInput
                          type="number"
                          value={code === "height" ? row.height ?? row.length : row[code]}
                          rule={winderEntryRules.find((rule) => rule.code === code) || null}
                          testId={`winder-entry-${code}-${index}`}
                          onChange={(next) => updateDimensionReading(index, code, next)}
                        />
                      </td>
                    ))}
                  </>
                ) : (
                  <>
                    <td className="border border-border px-2 py-2">{row.height || row.length || ""}</td>
                    <td className="border border-border px-2 py-2">{row.id || ""}</td>
                    <td className="border border-border px-2 py-2">{row.od || ""}</td>
                    <td className="border border-border px-2 py-2">{row.weight || ""}</td>
                    <td className="border border-border px-2 py-2">{row.cs || ""}</td>
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {renderStageQc("WINDER")}

        {mode === "supervisor" && (
          <div className="mt-3 border border-border px-3 py-2 no-print">
            <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">Linked Reel Issues (optional)</div>
            <div className="mt-2 max-h-40 space-y-1 overflow-y-auto">
              {[...availableReelIssues]
                .sort((left: any, right: any) => {
                  const machineId = String(assignment.machineId || "")
                  return Number(String(right.machine_id || "") === machineId) - Number(String(left.machine_id || "") === machineId)
                })
                .map((issue: any) => {
                const checked = (stageForms[stage]?.reel_issue_ids || []).includes(issue.id)
                const onThisWinder = Boolean(assignment.machineId) && String(issue.machine_id || "") === String(assignment.machineId)
                return (
                  <label key={issue.id} className="flex items-center justify-between gap-2 text-sm">
                    <span>
                      {issue.reel_code || issue.id.slice(0, 8)} | {issue.machine_id ? machineLabelMap.get(String(issue.machine_id)) || "Winder" : "Winder not recorded"} | Shift {issue.shift} | {formatNumber(issue.issued_weight_kg)}kg
                      {onThisWinder ? <span className="ml-2 rounded-full bg-signal-emerald-soft px-2 text-[10px] font-semibold text-signal-emerald-ink">this winder</span> : null}
                    </span>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(event) =>
                        updateStageForm(stage, (current) => ({
                          ...current,
                          reel_issue_ids: event.target.checked
                            ? [...(current.reel_issue_ids || []), issue.id]
                            : (current.reel_issue_ids || []).filter((value: string) => value !== issue.id),
                        }))
                      }
                    />
                  </label>
                )
              })}
              {availableReelIssues.length === 0 && <div className="text-sm text-muted-foreground">No open reel issues.</div>}
            </div>
          </div>
        )}

        {renderNotes(stage)}
        {renderAssignmentWarning(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderOvenSection() {
    const stage = "OVEN" as StageName
    const stageData = stageRow(stage)
    const assignment = stageAssignment(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Oven Section</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          <LabeledValue label="Planned Oven" value={entry.oven_no || assignment.machineLabel || "Unscheduled"} />
          <LabeledValue label="Planned Shift" value={assignment.shiftLabel || "-"} />
          {renderOperatorPicker(stage, "Operator Name", "operator_name")}
          {renderSimpleField(stage, "Supervisor Sign", "supervisor_sign")}
          {renderSimpleField(stage, "QC Sign", "qc_sign")}
          {renderSimpleField(stage, "Start Time (A) — optional", "start_time", "datetime-local")}
          {renderSimpleField(stage, "End Time (B) — optional", "end_time", "datetime-local")}
          {renderCycleTime(stage)}
          {renderShiftPicker(stage)}
          {renderToolAssignment(stage)}
        </div>
        {renderLateEntryWarning(stage)}

        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="bg-muted text-left">
              <th className="border border-border px-2 py-2">Bamboo Qty In <span className="font-normal text-muted-foreground">(produced)</span></th>
              <th className="border border-border px-2 py-2">Bamboo Qty Out <span className="font-normal text-muted-foreground">(accepted)</span></th>
              <th className="border border-border px-2 py-2">Rejected Qty <span className="font-normal text-muted-foreground">(auto)</span></th>
            </tr>
          </thead>
          <tbody>
            <tr>
              {stageEditable(stage) ? (
                <>
                  <td className="border border-border px-2 py-2"><TextInput type="number" value={entry.bamboo_count_in} testId="oven-in-qty" onChange={(next) => updateSnapshotField(stage, "bamboo_count_in", next)} /></td>
                  <td className="border border-border px-2 py-2">
                    <TextInput type="number" value={entry.bamboo_count_out} testId="oven-out-qty" onChange={(next) => updateSnapshotField(stage, "bamboo_count_out", next)} />
                    {derivedReject(entry.bamboo_count_in, entry.bamboo_count_out) === "over" ? <p className="mt-1 text-xs font-semibold text-signal-rose-ink">Out cannot be more than in.</p> : null}
                  </td>
                  <td className="border border-border bg-muted px-2 py-2 font-semibold tabular-nums text-foreground" data-testid="oven-rejected-qty">{rejectText(entry.bamboo_count_in, entry.bamboo_count_out)}</td>
                </>
              ) : (
                <>
                  <td className="border border-border px-2 py-2">{entry.bamboo_count_in || ""}</td>
                  <td className="border border-border px-2 py-2">{entry.bamboo_count_out || ""}</td>
                  <td className="border border-border px-2 py-2">{rejectText(entry.bamboo_count_in, entry.bamboo_count_out)}</td>
                </>
              )}
            </tr>
          </tbody>
        </table>
        {stageEditable(stage) && stageRejected(stage, entry) > 0 ? <div className="mt-2 max-w-md">{renderRejectPicker(stage, entry)}</div> : null}
        {!stageEditable(stage) && entry.reject_reason ? <p className="mt-2 text-sm text-muted-foreground">Rejected: {entry.reject_reason}</p> : null}
        {renderStageQc("OVEN")}

        {renderNotes(stage)}
        {renderAssignmentWarning(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderProcessSection() {
    const stage = "PROCESS" as StageName
    const stageData = stageRow(stage)
    const assignment = stageAssignment(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Process / Finishing Section</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          <LabeledValue label="Planned Process Line" value={entry.process_line_no || assignment.machineLabel || "Unscheduled"} />
          <LabeledValue label="Planned Shift" value={assignment.shiftLabel || "-"} />
          {renderOperatorPicker(stage, "Operator Name", "operator_name")}
          {renderSimpleField(stage, "Supervisor Sign", "supervisor_sign")}
          {renderSimpleField(stage, "QC Sign", "qc_sign")}
          {renderSimpleField(stage, "Start Time (A) — optional", "start_time", "datetime-local")}
          {renderSimpleField(stage, "End Time (B) — optional", "end_time", "datetime-local")}
          {renderCycleTime(stage)}
          {renderShiftPicker(stage)}
        </div>
        {renderLateEntryWarning(stage)}

        <table className="mt-3 w-full border-collapse text-sm">
          <thead>
            <tr className="bg-muted text-left">
              <th className="border border-border px-2 py-2">Produced Qty <span className="font-normal text-muted-foreground">(pcs)</span></th>
              <th className="border border-border px-2 py-2">Accepted Qty <span className="font-normal text-muted-foreground">(pcs)</span></th>
              <th className="border border-border px-2 py-2">Rejected Qty <span className="font-normal text-muted-foreground">(auto)</span></th>
              <th className="border border-border px-2 py-2">Reject Reason</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              {stageEditable(stage) ? (
                <>
                  <td className="border border-border px-2 py-2"><TextInput type="number" value={processProduced(entry)} testId="process-produced-qty" onChange={(next) => updateProcessQty("produced_qty", next)} /></td>
                  <td className="border border-border px-2 py-2">
                    <TextInput type="number" value={entry.process_qty} testId="process-accepted-qty" onChange={(next) => updateProcessQty("process_qty", next)} />
                    {derivedReject(processProduced(entry), entry.process_qty) === "over" ? <p className="mt-1 text-xs font-semibold text-signal-rose-ink">Accepted cannot be more than produced.</p> : null}
                  </td>
                  <td className="border border-border bg-muted px-2 py-2 font-semibold tabular-nums text-foreground" data-testid="process-rejected-qty">{rejectText(processProduced(entry), entry.process_qty)}</td>
                  <td className="border border-border px-2 py-2">
                    {renderRejectPicker(stage, entry) || <span className="text-xs text-muted-foreground">No rejects</span>}
                    {(() => {
                      const rejected = stageRejected(stage, entry)
                      return rejected > 0 && !reasonComplete(rejectValue(entry)) ? (
                        <p className="mt-1 text-xs font-semibold text-signal-amber-ink" data-testid="process-reject-reason-needed">Needed for the {formatNumber(rejected, 0)} rejected pcs.</p>
                      ) : null
                    })()}
                  </td>
                </>
              ) : (
                <>
                  <td className="border border-border px-2 py-2">{processProduced(entry)}</td>
                  <td className="border border-border px-2 py-2">{entry.process_qty || ""}</td>
                  <td className="border border-border px-2 py-2">{rejectText(processProduced(entry), entry.process_qty)}</td>
                  <td className="border border-border px-2 py-2">{entry.reject_reason || ""}</td>
                </>
              )}
            </tr>
          </tbody>
        </table>
        <p className="mt-2 text-xs font-semibold text-muted-foreground">Rejected = Produced − Accepted.</p>

        <div className="mt-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Process QC measurements</div>
        {renderStageQc("PROCESS")}

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          {renderToolAssignment(stage)}
        </div>

        {renderNotes(stage)}
        {renderAssignmentWarning(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderPackingSection() {
    const stage = "PACKING" as StageName
    const stageData = stageRow(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Packing / Dispatch Section</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-px overflow-hidden rounded-xl border border-border bg-slate-300 text-xs md:grid-cols-4">
          <div className="bg-muted px-3 py-2">
            <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Box / Qty</p>
            <p className="mt-1 font-semibold text-foreground">{documentSnapshot?.setup_tooling?.box_code || "-"} · {documentSnapshot?.setup_tooling?.qty_per_box || "-"} pcs/box</p>
            <p className="mt-0.5 text-muted-foreground">{documentSnapshot?.setup_tooling?.box_size || "Size pending"}</p>
          </div>
          <div className="bg-card px-3 py-2">
            <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Plastic</p>
            <p className="mt-1 font-semibold text-foreground">{documentSnapshot?.setup_tooling?.plastic_sku || "-"} · {documentSnapshot?.setup_tooling?.plastic_per_box || 0} pcs/box</p>
            <p className="mt-0.5 text-muted-foreground">{documentSnapshot?.setup_tooling?.plastic_unit_weight_kg || 0} kg/pc · {documentSnapshot?.setup_tooling?.plastic_weight_per_box_kg || 0} kg/box</p>
          </div>
          <div className="bg-card px-3 py-2">
            <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">Fadda</p>
            <p className="mt-1 font-semibold text-foreground">{documentSnapshot?.setup_tooling?.fadda_sku || "-"} · {documentSnapshot?.setup_tooling?.fadda_per_box || 0} pcs/box</p>
            <p className="mt-0.5 text-muted-foreground">{documentSnapshot?.setup_tooling?.fadda_unit_weight_kg || 0} kg/pc · {documentSnapshot?.setup_tooling?.fadda_weight_per_box_kg || 0} kg/box</p>
          </div>
          <div className="bg-muted px-3 py-2">
            <p className="text-[10px] font-bold uppercase tracking-wide text-muted-foreground">BOPP / Units</p>
            <p className="mt-1 font-semibold text-foreground">BOPP {documentSnapshot?.setup_tooling?.bopp_required || "No"}</p>
            <p className="mt-0.5 text-muted-foreground">Floor consumption: PCS · inward/reconcile: kg</p>
          </div>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          {renderSimpleField(stage, "Packing Type", "packing_type")}
          {renderSimpleField(stage, "Qty per Bundle", "qty_per_bundle", "number")}
          {renderSimpleField(stage, "Total Packed Qty", "total_packed_qty", "number")}
          {renderSimpleField(stage, "FG Item ID", "fg_item_id")}
          {renderSimpleField(stage, "Dispatch Date", "dispatch_date", "date")}
          {renderSimpleField(stage, "Dispatched Qty", "dispatched_qty", "number")}
          {renderSimpleField(stage, "Pending Qty", "pending_qty", "number")}
          {renderSimpleField(stage, "Supervisor Sign", "supervisor_sign")}
        </div>

        {renderNotes(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderFinalQcReadings() {
    const limits = finalQcLimits(card?.spec_snapshot || documentSnapshot || {})
    if (!limits.length) return null
    const entry = stageForms.QC?.entry_snapshot || normalizeStageEntry("QC", {})
    const samples = finalQcSamples(entry)
    const band = (f: any) => (f.min != null && f.max != null ? `${formatNumber(f.min)}–${formatNumber(f.max)}` : f.min != null ? `≥ ${formatNumber(f.min)}` : `≤ ${formatNumber(f.max)}`)
    const setReading = (index: number, code: string, value: string) =>
      updateStageForm("QC", (current) => {
        const rows = finalQcSamples(current.entry_snapshot || {})
        rows[index] = { ...rows[index], readings: { ...rows[index].readings, [code]: value } }
        return { ...current, entry_snapshot: { ...(current.entry_snapshot || {}), final_samples: rows } }
      })
    return (
      <div className="mt-3 rounded-xl border border-border bg-card p-3" data-testid="final-qc-readings">
        <p className="text-sm font-semibold text-foreground">Final specification readings · {FINAL_QC_SAMPLES} samples</p>
        <p className="text-xs text-muted-foreground">Measure {FINAL_QC_SAMPLES} finished tubes against the card&apos;s limits. Each sample is recorded as a final QC inspection when the stage is saved.</p>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[30rem] border-collapse text-sm">
            <thead>
              <tr className="bg-muted text-left">
                <th className="border border-border px-2 py-1.5">Sample</th>
                {limits.map((f) => (
                  <th key={f.code} className="border border-border px-2 py-1.5">
                    {f.label} <span className="font-normal text-muted-foreground">({f.unit})</span>
                    <span className="block text-[11px] font-normal text-muted-foreground">{band(f)}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {samples.slice(0, FINAL_QC_SAMPLES).map((sample, index) => (
                <tr key={sample.sample_id}>
                  <td className="border border-border px-2 py-1.5 font-semibold">S{index + 1}</td>
                  {limits.map((f) => {
                    const value = sample.readings?.[f.code] ?? ""
                    const n = Number(value)
                    const out = value !== "" && Number.isFinite(n) && ((f.min != null && n < Number(f.min)) || (f.max != null && n > Number(f.max)))
                    return (
                      <td key={f.code} className="border border-border px-1 py-1">
                        <input
                          type="number"
                          inputMode="decimal"
                          step="any"
                          min="0"
                          aria-label={`Final sample ${index + 1} ${f.label}`}
                          data-testid={`final-qc-${f.code}-${index}`}
                          className={`h-11 w-full rounded-lg border bg-background px-2 text-[15px] ${out ? "border-signal-rose-line text-signal-rose-ink" : "border-border"}`}
                          value={value}
                          onChange={(event) => setReading(index, f.code, event.target.value)}
                        />
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    )
  }

  function renderFinalQcSummary() {
    const snapshot = card?.spec_snapshot || documentSnapshot || {}
    const limits = [
      { code: "id", label: "I.D.", unit: "mm", min: snapshot.id_min_mm, max: snapshot.id_max_mm },
      { code: "od", label: "O.D.", unit: "mm", min: snapshot.od_min_mm, max: snapshot.od_max_mm },
      { code: "length", label: "Length", unit: "mm", min: snapshot.length_min_mm, max: snapshot.length_max_mm },
      { code: "weight", label: "Weight", unit: "g", min: snapshot.weight_min_g, max: snapshot.weight_max_g },
      { code: "cs", label: "C.S.", unit: "N", min: snapshot.cs_min_n, max: snapshot.cs_max_n },
    ].filter((row) => row.min != null || row.max != null)
    const inspections = Array.isArray(card?.quality_inspections) ? card.quality_inspections : []
    const latest =
      [...inspections]
        .filter((row: any) => String(row?.stage_type || "").toUpperCase() === "QC")
        .filter((row: any) => String(row?.evaluation?.workflow_status || "").toUpperCase() !== "SUPERSEDED")
        .sort((a: any, b: any) => String(b?.created_at || "").localeCompare(String(a?.created_at || "")))[0] || null
    const verdict = String(latest?.status || "").toUpperCase()
    const jobId = card?.id || jobCardId
    return (
      <div className="mt-3 rounded-xl border border-signal-cyan-line bg-signal-cyan-soft/50 p-3" data-testid="final-qc-summary">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs font-semibold uppercase tracking-wide text-signal-cyan-ink">Final QC · spec final limits</div>
          <span
            data-testid="final-qc-verdict"
            className={`rounded-full border px-3 py-1 text-xs font-semibold ${
              verdict === "PASS"
                ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
                : verdict
                  ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink"
                  : "border-border bg-card text-muted-foreground"
            }`}
          >
            {verdict ? `Latest final QC: ${verdict}` : "Final QC not recorded"}
          </span>
        </div>
        {limits.length ? (
          <div className="mt-2 grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {limits.map((row) => {
              const reading = latest?.readings?.[row.code]
              return (
                <div key={row.code} className="rounded-lg border border-border bg-card px-2 py-1.5 text-xs" data-testid={`final-qc-limit-${row.code}`}>
                  <div className="font-semibold text-foreground">{row.label}</div>
                  <div className="text-muted-foreground">{formatAllowedRange({ min: row.min, max: row.max, unit: row.unit, applicable: true })}</div>
                  {reading != null && String(reading) !== "" ? <div className="font-semibold text-foreground">Measured {String(reading)} {row.unit}</div> : null}
                </div>
              )
            })}
          </div>
        ) : (
          <p className="mt-2 text-xs text-signal-amber-ink">This job card&apos;s spec snapshot has no final limits; final QC cannot pass until the spec carries them.</p>
        )}
        <p className="mt-2 text-[11px] text-muted-foreground">
          Every limited reading is required. A current passing final QC is required before FG handoff and dispatch.
        </p>
        {jobId && mode !== "print" ? (
          <Link
            href={`/quality/stage?job=${encodeURIComponent(String(jobId))}&stage=QC`}
            data-testid="final-qc-record-link"
            className="no-print mt-2 inline-flex min-h-11 items-center rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground"
          >
            {verdict ? "Record new final QC" : "Record final QC"}
          </Link>
        ) : null}
      </div>
    )
  }

  function renderQcSection() {
    const stage = "QC" as StageName
    const stageData = stageRow(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">QC Gate</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        {renderFinalQcSummary()}
        {stageEditable(stage) ? renderFinalQcReadings() : null}

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          {renderOperatorPicker(stage, "Inspector", "inspector_name", "inspector_employee_id")}
          {renderSimpleField(stage, "QC Sign", "qc_sign")}
          {renderSimpleField(stage, "Sample Size", "sample_size", "number")}
          {renderSimpleField(stage, "Accepted Qty", "accepted_qty", "number")}
          {renderSimpleField(stage, "Hold Qty", "hold_qty", "number")}
          {renderSimpleField(stage, "Disposition", "disposition")}
          {renderSimpleField(stage, "Release Ref", "release_reference")}
        </div>

        {renderNotes(stage)}
        {sectionActions(stage)}
      </section>
    )
  }

  function renderDispatchSection() {
    const stage = "DISPATCH" as StageName
    const stageData = stageRow(stage)
    const entry = stageForms[stage]?.entry_snapshot || normalizeStageEntry(stage, {})
    return (
      <section className="border border-slate-800 p-3">
        <div className="flex items-center justify-between gap-3 border-b border-border pb-2">
          <h3 className="text-base font-bold uppercase tracking-wide text-foreground">Dispatch Seal</h3>
          <span className={`rounded-full border px-3 py-1 text-xs font-semibold ${statusChipClass(stageData?.status || "PLANNED")}`}>
            {stageData?.status || "PLANNED"}
          </span>
        </div>

        <div className="mt-3 grid gap-2 md:grid-cols-3">
          <LabeledValue label="Dispatch Request ID" value={entry.dispatch_request_id || ""} />
          <LabeledValue label="Dispatch Line Ref" value={entry.dispatch_line_ref || ""} />
          <LabeledValue label="Dispatch Qty" value={entry.dispatch_qty || stageData?.output_qty || ""} />
          <LabeledValue label="Vehicle No" value={entry.vehicle_no || ""} />
          <LabeledValue label="Dispatch Date" value={entry.dispatch_date || ""} />
          <LabeledValue label="Status" value={stageData?.status || "PLANNED"} />
        </div>

        <div className="mt-3 rounded-lg border border-border bg-muted px-3 py-2 text-xs text-muted-foreground">
          Dispatch completion is sealed from the dispatch module so inventory and sales fulfillment stay synchronized.
        </div>
      </section>
    )
  }

  const winderPrintStage = stageRow("WINDER")
  const ovenPrintStage = stageRow("OVEN")
  const processPrintStage = stageRow("PROCESS")
  const packingPrintStage = stageRow("PACKING")
  const qcPrintStage = stageRow("QC")
  const dispatchPrintStage = stageRow("DISPATCH")
  const winderPrintEntry = normalizeStageEntry("WINDER", winderPrintStage?.entry_snapshot)
  const ovenPrintEntry = normalizeStageEntry("OVEN", ovenPrintStage?.entry_snapshot)
  const processPrintEntry = normalizeStageEntry("PROCESS", processPrintStage?.entry_snapshot)
  const packingPrintEntry = normalizeStageEntry("PACKING", packingPrintStage?.entry_snapshot)
  const qcPrintEntry = normalizeStageEntry("QC", qcPrintStage?.entry_snapshot)
  const dispatchPrintEntry = normalizeStageEntry("DISPATCH", dispatchPrintStage?.entry_snapshot)
  const plannedQty = Number(documentSnapshot?.material_truth?.planned_output_qty || card?.planned_qty || 0)
  const dispatchQty = Number(dispatchPrintEntry.dispatch_qty || dispatchPrintStage?.output_qty || packingPrintEntry.dispatched_qty || 0)
  const pendingQty = Number(
    packingPrintEntry.pending_qty ||
      (Number.isFinite(plannedQty - dispatchQty) ? Math.max(plannedQty - dispatchQty, 0) : 0),
  )

  function renderPrintLayout() {
    const customerName = documentSnapshot?.header?.customer_name || card?.sales_order?.customer_name || "-"
    const salesOrderNumber = salesOrderNoOf(card, documentSnapshot?.header) || "-"
    const jobCardNumber = card?.job_card_ref || card?.job_card_no || String(card?.id || "").slice(0, 8)
    const sizeLabel = documentSnapshot?.header?.product_size_label || "-"
    const parchmentColor = colourName(documentSnapshot?.header?.color || card?.spec_snapshot?.parchment_color || "-")
    const lotNumber = documentSnapshot?.header?.lot_number || String(card?.id || "").slice(0, 10)
    const winderShiftLabel = String(winderPrintStage?.shift_code || documentSnapshot?.header?.shift || "-").replace("_", " ")
    const ovenShiftLabel = String(ovenPrintStage?.shift_code || documentSnapshot?.header?.shift || "-").replace("_", " ")
    const processShiftLabel = String(processPrintStage?.shift_code || documentSnapshot?.header?.shift || "-").replace("_", " ")
    const winderMachineLabel = winderPrintEntry.winder_no || (winderPrintStage?.machine_id ? machineLabelMap.get(String(winderPrintStage.machine_id)) : "") || "-"
    const ovenMachineLabel = ovenPrintEntry.oven_no || (ovenPrintStage?.machine_id ? machineLabelMap.get(String(ovenPrintStage.machine_id)) : "") || "-"
    const processMachineLabel = processPrintEntry.process_line_no || (processPrintStage?.machine_id ? machineLabelMap.get(String(processPrintStage.machine_id)) : "") || "-"

    return (
      <div className="mx-auto max-w-[1100px] space-y-6 print:max-w-none">
        <div className="no-print flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm text-muted-foreground">
            Factory print layout aligned to the shop-floor AMIGO card and process continuation sheet.
          </div>
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex min-h-11 items-center gap-2 bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground"
          >
            <Printer className="h-4 w-4" />
            Print Job Card
          </button>
        </div>

        <section className="border-2 border-slate-900 bg-card p-5 print:p-4">
          <div className="border-b-2 border-slate-900 pb-3 text-center">
            <p className="text-2xl font-black uppercase tracking-wide text-foreground">
              {documentSnapshot?.header?.company_name || "Hari Om Paper"}
            </p>
            <p className="mt-1 text-lg font-semibold uppercase tracking-[0.18em] text-muted-foreground">Job Card</p>
            {card?.spec_snapshot?.provisional ? <p className="mt-1 inline-block rounded border-2 border-signal-amber-line bg-signal-amber-soft px-2 text-sm font-extrabold uppercase tracking-wider text-signal-amber-ink" data-testid="doc-provisional">Provisional spec · theory numbers not final</p> : null}
          </div>

          <div className="mt-4 grid gap-0 border border-slate-900 text-sm md:grid-cols-4">
            <LabeledValue label="Date" value={documentSnapshot?.header?.date || ""} />
            <LabeledValue label="Sales Order Number" value={salesOrderNumber} />
            <LabeledValue label="Customer Name" value={customerName} />
            <LabeledValue label="Mandrel" value={mandrelLabel} />
            <LabeledValue label="Size" value={sizeLabel} />
            <LabeledValue label="Color" value={parchmentColor} />
            <LabeledValue label="Order Quantity" value={printValue(documentSnapshot?.header?.order_quantity_pcs, 0)} />
            <LabeledValue label="Lot Number" value={lotNumber} />
            <LabeledValue label="Job Card Number" value={jobCardNumber} />
            <LabeledValue label="Parchment Paper" value={parchmentColor || "-"} />
            <LabeledValue label="Pcs / Bamboo" value={printValue(documentSnapshot?.header?.pcs_per_bamboo, 0)} />
            <LabeledValue label="Required C.S" value={printValue(documentSnapshot?.header?.required_cs)} />
          </div>

          <div className="mt-4 border border-slate-900">
            <div className="grid grid-cols-[minmax(0,1.2fr)_180px] border-b border-slate-900">
              <div className="px-3 py-2 text-center text-sm font-bold uppercase tracking-wide text-foreground">Winding (W1-W4)</div>
              <div className="border-l border-slate-900 px-3 py-2 text-sm font-semibold text-muted-foreground">Shift {winderShiftLabel}</div>
            </div>
            <div className="grid gap-0 text-sm md:grid-cols-4">
              <LabeledValue label="Winder No" value={winderMachineLabel} />
              <LabeledValue label="Operator Name" value={winderPrintEntry.operator_name} />
              <LabeledValue label="Supervisor Sign" value={winderPrintEntry.supervisor_sign} />
              <LabeledValue label="QC Sign" value={winderPrintEntry.qc_sign} />
            </div>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-muted text-left">
                  <th className="border border-border px-2 py-2">Produced Qty (bamboo)</th>
                  <th className="border border-border px-2 py-2">Accepted Qty (bamboo)</th>
                  <th className="border border-border px-2 py-2">Rejected Qty (bamboo)</th>
                  <th className="border border-border px-2 py-2">Rejection Code</th>
                  <th className="border border-border px-2 py-2">Start</th>
                  <th className="border border-border px-2 py-2">End</th>
                  <th className="border border-border px-2 py-2">Cycle Time</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="border border-border px-2 py-2">{displayWinderQty(winderPrintEntry.bamboo_count_produced, winderPrintEntry.winding_meters_produced, winderPrintStage?.input_qty)}</td>
                  <td className="border border-border px-2 py-2">{displayWinderQty(winderPrintEntry.accepted_bamboo_count, winderPrintEntry.accepted_winding_meters, winderPrintStage?.output_qty)}</td>
                  <td className="border border-border px-2 py-2">{displayWinderQty(winderPrintEntry.reject_bamboo_count, winderPrintEntry.reject_winding_meters, winderPrintStage?.scrap_qty)}</td>
                  <td className="border border-border px-2 py-2">{winderPrintEntry.reject_reason_label || winderPrintEntry.reject_reason_code || "-"}</td>
                  <td className="border border-border px-2 py-2">{winderPrintEntry.start_time || "-"}</td>
                  <td className="border border-border px-2 py-2">{winderPrintEntry.end_time || "-"}</td>
                  <td className="border border-border px-2 py-2">{winderPrintEntry.cycle_time || "-"}</td>
                </tr>
              </tbody>
            </table>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-muted text-left">
                  <th className="border border-border px-2 py-2">Height</th>
                  <th className="border border-border px-2 py-2">I.D</th>
                  <th className="border border-border px-2 py-2">O.D</th>
                  <th className="border border-border px-2 py-2">Weight</th>
                  <th className="border border-border px-2 py-2">C.S</th>
                </tr>
              </thead>
              <tbody>
                {(Array.isArray(winderPrintEntry.dimension_readings) ? winderPrintEntry.dimension_readings : [])
                  .filter((row: any) => Object.values(row || {}).some((value) => value !== null && value !== undefined && String(value).trim() !== ""))
                  .map((row: any, index: number) => (
                  <tr key={`winder-print-${index}`}>
                    <td className="border border-border px-2 py-2">{row.height ?? ""}</td>
                    <td className="border border-border px-2 py-2">{row.id ?? ""}</td>
                    <td className="border border-border px-2 py-2">{row.od ?? ""}</td>
                    <td className="border border-border px-2 py-2">{row.weight ?? ""}</td>
                    <td className="border border-border px-2 py-2">{row.cs ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-4 border border-slate-900">
            <div className="grid grid-cols-[minmax(0,1.2fr)_180px] border-b border-slate-900">
              <div className="px-3 py-2 text-center text-sm font-bold uppercase tracking-wide text-foreground">Oven Curing (O1-O6)</div>
              <div className="border-l border-slate-900 px-3 py-2 text-sm font-semibold text-muted-foreground">Shift {ovenShiftLabel}</div>
            </div>
            <div className="grid gap-0 text-sm md:grid-cols-4">
              <LabeledValue label="Oven No" value={ovenMachineLabel} />
              <LabeledValue label="Operator Name" value={ovenPrintEntry.operator_name} />
              <LabeledValue label="Supervisor Sign" value={ovenPrintEntry.supervisor_sign} />
              <LabeledValue label="QC Sign" value={ovenPrintEntry.qc_sign} />
            </div>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-muted text-left">
                  <th className="border border-border px-2 py-2">Winder OK Qty</th>
                  <th className="border border-border px-2 py-2">Output Qty</th>
                  <th className="border border-border px-2 py-2">Reject Qty</th>
                  <th className="border border-border px-2 py-2">Rejection Code</th>
                  <th className="border border-border px-2 py-2">Start</th>
                  <th className="border border-border px-2 py-2">End</th>
                  <th className="border border-border px-2 py-2">Cycle Time</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="border border-border px-2 py-2">{ovenPrintEntry.bamboo_count_in || printValue(ovenPrintStage?.input_qty, 0)}</td>
                  <td className="border border-border px-2 py-2">{ovenPrintEntry.bamboo_count_out || printValue(ovenPrintStage?.output_qty, 0)}</td>
                  <td className="border border-border px-2 py-2">{printValue(ovenPrintStage?.scrap_qty, 0)}</td>
                  <td className="border border-border px-2 py-2">{winderPrintEntry.reject_reason_label || winderPrintEntry.reject_reason_code || "-"}</td>
                  <td className="border border-border px-2 py-2">{ovenPrintEntry.start_time || "-"}</td>
                  <td className="border border-border px-2 py-2">{ovenPrintEntry.end_time || "-"}</td>
                  <td className="border border-border px-2 py-2">{ovenPrintEntry.cycle_time || "-"}</td>
                </tr>
              </tbody>
            </table>
            <div className="grid gap-0 text-sm md:grid-cols-5">
              <LabeledValue label="Sample / pair ID" value={ovenPrintEntry.qc_sample_id || ovenPrintEntry.sample_id} />
              <LabeledValue label="Pre-weight (g)" value={ovenPrintEntry.pre_weight ?? ovenPrintEntry.qc_readings?.pre_weight ?? ""} />
              <LabeledValue label="Post-weight (g)" value={ovenPrintEntry.post_weight ?? ovenPrintEntry.qc_readings?.post_weight ?? ""} />
              <LabeledValue label="Legacy batch pre-weight (kg)" value={ovenPrintEntry.pre_oven_weight_kg ?? ""} />
              <LabeledValue label="Pre-moisture" value={ovenPrintEntry.pre_moisture ?? ovenPrintEntry.qc_readings?.pre_moisture ?? ovenPrintEntry.moisture_before ?? ""} />
              <LabeledValue label="Post-moisture" value={ovenPrintEntry.post_moisture ?? ovenPrintEntry.qc_readings?.post_moisture ?? ovenPrintEntry.moisture_after ?? ""} />
            </div>
          </div>
        </section>

        <section className="border-2 border-slate-900 bg-card p-5 print:p-4">
          <div className="grid grid-cols-[minmax(0,1fr)_160px] border-b border-slate-900 pb-3">
            <div className="text-center">
              <p className="text-lg font-bold uppercase tracking-wide text-foreground">Process Line (P1-P11)</p>
            </div>
            <div className="text-right text-sm font-semibold text-muted-foreground">Shift {processShiftLabel}</div>
          </div>

          <div className="mt-3 grid gap-0 text-sm md:grid-cols-4">
            <LabeledValue label="Line No" value={processMachineLabel} />
            <LabeledValue label="Operator Name" value={processPrintEntry.operator_name} />
            <LabeledValue label="Packing Sign" value={packingPrintEntry.supervisor_sign || "-"} />
            <LabeledValue label="QC Sign" value={qcPrintEntry.qc_sign || processPrintEntry.qc_sign || "-"} />
          </div>

          <table className="mt-3 w-full border-collapse text-sm">
            <thead>
              <tr className="bg-muted text-left">
                <th className="border border-border px-2 py-2">Oven Qty</th>
                <th className="border border-border px-2 py-2">Process Qty</th>
                <th className="border border-border px-2 py-2">Reject Qty</th>
                <th className="border border-border px-2 py-2">Rejection Code</th>
                <th className="border border-border px-2 py-2">Start</th>
                <th className="border border-border px-2 py-2">End</th>
                <th className="border border-border px-2 py-2">Cycle Time</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="border border-border px-2 py-2">{printValue(ovenPrintStage?.output_qty, 0)}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.process_qty || printValue(processPrintStage?.output_qty, 0)}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.reject_qty || printValue(processPrintStage?.scrap_qty, 0)}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.reject_reason || "-"}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.start_time || "-"}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.end_time || "-"}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.cycle_time || "-"}</td>
              </tr>
            </tbody>
          </table>

          <table className="mt-3 w-full border-collapse text-sm">
            <thead>
              <tr className="bg-muted text-left">
                <th className="border border-border px-2 py-2">Height</th>
                <th className="border border-border px-2 py-2">Weight</th>
                <th className="border border-border px-2 py-2">C.S</th>
                <th className="border border-border px-2 py-2">Notch Distance</th>
                <th className="border border-border px-2 py-2">Notch Depth</th>
                <th className="border border-border px-2 py-2">Moisture</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.height ?? processPrintEntry.final_measurements?.height ?? ""}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.weight ?? processPrintEntry.final_measurements?.weight ?? ""}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.cs ?? processPrintEntry.final_measurements?.cs ?? ""}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.notch_distance ?? processPrintEntry.final_measurements?.notch_distance ?? ""}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.notch_depth ?? processPrintEntry.final_measurements?.notch_depth ?? ""}</td>
                <td className="border border-border px-2 py-2">{processPrintEntry.qc_readings?.moisture ?? processPrintEntry.final_measurements?.moisture ?? ""}</td>
              </tr>
            </tbody>
          </table>

          <div className="mt-4 grid gap-0 text-sm md:grid-cols-4">
            <LabeledValue label="Dispatch Date" value={packingPrintEntry.dispatch_date || dispatchPrintEntry.dispatch_date || "-"} />
            <LabeledValue label="Dispatch Quantity" value={dispatchQty > 0 ? printValue(dispatchQty, 0) : "-" } />
            <LabeledValue label="Pending Quantity" value={pendingQty > 0 ? printValue(pendingQty, 0) : "-" } />
            <LabeledValue label="Supervisor Sign" value={packingPrintEntry.supervisor_sign || "-"} />
          </div>

          <div className="mt-4 border border-dashed border-slate-400 px-3 py-3 text-xs text-muted-foreground">
            Notes: {processPrintStage?.remarks || packingPrintStage?.remarks || qcPrintStage?.remarks || "-"}
          </div>
        </section>

        <style jsx global>{`
          @media print {
            .no-print {
              display: none !important;
            }

            header:not(.spec-print-header),
            aside,
            nav {
              display: none !important;
            }

            body {
              background: #fff !important;
            }

            .qc-exception,
            .qc-exception-fail,
            .qc-exception-fail * {
              color: #000 !important;
              background: #fff !important;
              border-color: #000 !important;
            }
          }
        `}</style>
      </div>
    )
  }

  // Two-sided A4 job card, laid out cell-for-cell from the client's
  // "Job Card" workbook: header + Winding + Oven on the front, Process Line +
  // Dispatch + tooling/drawing space on the back. Blank cells are handwriting
  // space; values the ERP already knows (spec targets, entered actuals) print in.
  function renderReleasePrintLayout() {
    const header = documentSnapshot?.header || {}
    const setup = documentSnapshot?.setup_tooling || {}
    const customerName = header.customer_name || card?.sales_order?.customer_name || ""
    const salesOrderNumber = salesOrderNoOf(card, header)
    const jobCardNumber = card?.job_card_ref || header.job_card_number || card?.job_card_no || String(card?.id || "").slice(0, 8)
    const lotNumber = header.lot_number || String(card?.id || "").slice(0, 10)
    const releaseQty = Number(header.release_qty_pcs || card?.released_qty || card?.planned_qty || 0)
    const orderQty = Number(header.order_quantity_pcs || card?.sales_order?.order_qty || releaseQty || 0)
    const requiredCs = header.required_cs ?? clientSpec?.cs?.avg
    const jobDate = header.date || ""
    const plantScopeLabel = displayPlantScope(header.plant_id, "")
    const plantLabel = plantScopeLabel && plantScopeLabel !== header.plant_id ? plantScopeLabel : ""

    const blankDash = (value: any) => (value === "-" ? "" : value)
    const num = (value: any, digits = 2) => blankDash(formatNumber(value, digits))
    const withUnit = (value: any, unit: string, digits = 2) => {
      const text = num(value, digits)
      return text && Number(value) !== 0 ? `${text} ${unit}` : ""
    }
    const range = (spec: any, digits = 2) => {
      const min = num(spec?.min, digits)
      const max = num(spec?.max, digits)
      return min && max ? `${min}–${max}` : ""
    }
    const dateOnly = (value: any) => {
      const parsed = parseStageTime(value, true)
      if (!parsed) return String(value || "").slice(0, 10)
      return `${padTwo(parsed.getDate())}-${padTwo(parsed.getMonth() + 1)}-${parsed.getFullYear()}`
    }
    const cardTime = (value: any) => formatStageTime(value)
    // Run rows: the run's date and shift are in the cycle cell, so times print as HH:MM only.
    const runClock = (value: any) => (value ? String(value).slice(11, 16) : "")
    const dayMonth = (value: any) => dateOnly(value).slice(0, 5)
    // Each stage's close on the printed card (client 2026-10-28): who closed it and when, short or with Process.
    // Batch-entry closes keep closed_at / closed_by; old-form completes keep entered_by / actual_end.
    const STAGE_WORD: Record<string, string> = { SLITTING: "Slitting", WINDER: "Winding", OVEN: "Oven", PROCESS: "Process", PACKING: "Packing", QC: "Final QC" }
    const closeOf = (stage: StageName) => {
      const row = stageRow(stage)
      if (!row || String(row.status || "").toUpperCase() !== "COMPLETED") return null
      const a = row.actuals_snapshot || {}
      const kind = String(a.close_kind || "")
      const withStage = kind.startsWith("AUTO_AFTER_") ? STAGE_WORD[kind.replace("AUTO_AFTER_", "")] || kind.replace("AUTO_AFTER_", "") : ""
      // The person's name, not the login ("PlantManager E2E", not "pm.e2e"), from the people directory.
      const by = personLabel(a.supervisor_name || a.closed_by || row.entered_by || "", "")
      const at = formatCloseTime(a.closed_at || row.actual_end || row.entered_at)
      const short = kind === "SHORT_CLOSE" || (kind === "CLOSED_WITH_WINDING" ? false : Boolean(a.short_close))
      // Flags saved with the stage (never a block): Process count gap, Final QC out of band, other machine.
      // Old-form cards keep the gap on the stage; batch-entry (V2) cards keep it on each run (details.count_gap).
      const runGaps = seasonalCard ? v2Rows(stage).map((e: any) => e.details?.count_gap).filter(Boolean) : []
      const countGap = a.count_gap || (runGaps.length ? { gap: runGaps.reduce((sum: number, g: any) => sum + Number(g.gap || 0), 0) } : null)
      const gap = Number(countGap?.gap || 0)
      const gapRuns = runGaps.length > 1 ? ` over ${runGaps.length} runs` : ""
      const flags = [
        countGap ? `count ${gap > 0 ? `${gap} pcs short` : gap < 0 ? `${-gap} pcs over` : "gap"}${gapRuns} (flagged)` : "",
        a.qc_flag ? `QC out of band: ${(a.qc_flag.parameters || []).join(", ")} (flagged)` : "",
        a.machine_changed ? "other machine than planned (flagged)" : "",
      ].filter(Boolean).join(" · ")
      return { by, at, withStage, short, flags, slittingWithWinding: kind === "CLOSED_WITH_WINDING" }
    }
    const closeSign = (stage: StageName) => {
      const c = closeOf(stage)
      if (!c) return ""
      if (c.withStage) return `Closed with ${c.withStage}`
      return `✓ ${[c.by, c.at].filter(Boolean).join(" ")}${c.short ? " · short" : ""}`
    }
    const closeStages = (["SLITTING", "WINDER", "OVEN", "PROCESS", "PACKING", "QC"] as StageName[]).filter((stage) => Boolean(stageRow(stage)) && (stage !== "SLITTING" || card?.requires_slitting))

    function planFor(stage: StageName) {
      const row = stageRow(stage)
      const segment = stageSegment(stage)
      const releaseWinderId = stage === "WINDER" ? header.assigned_winder_machine_id : ""
      const machineId = row?.machine_id || segment?.machine_id || releaseWinderId || ""
      const shiftCode = row?.shift_code || segment?.shift_code || header.shift || ""
      const planDate = row?.actual_start || row?.plan_date || segment?.plan_date || ""
      return {
        machineLabel: machineId ? machineLabelMap.get(String(machineId)) || String(machineId).slice(0, 8) : "",
        shiftLabel: shiftCode ? String(shiftCode).replace("SHIFT_", "").replace("_", " ") : "",
        date: planDate ? dateOnly(planDate) : "",
      }
    }

    const winderPlan = planFor("WINDER")
    const ovenPlan = planFor("OVEN")
    const processPlan = planFor("PROCESS")
    // Frozen QC bands from the job-card snapshot / signed inspection win over the
    // live client spec, so later profile revisions never relabel a printed card.
    const winderQcRules = inspectionFrozenRules(stageQcInspection("WINDER"), frozenQcProfile(), "WINDER")
    const ovenQcRules = inspectionFrozenRules(stageQcInspection("OVEN"), frozenQcProfile(), "OVEN")
    const processQcRules = inspectionFrozenRules(stageQcInspection("PROCESS"), frozenQcProfile(), "PROCESS")
    const hasFrozenQc = winderQcRules.length + ovenQcRules.length + processQcRules.length > 0
    // Short limit for a card cell: "120.3–120.7 mm", "≥ 500 N", "8–10% below pre-wt", "record".
    const allowed = (rules: QcParameterRule[], code: string, fallback = "") => {
      const rule: any = rules.find((row) => row.code === code)
      if (!rule) return fallback
      const text = compactLimit(rule)
      return rule.unit && /\d$/.test(text) ? `${text} ${rule.unit}` : text
    }
    const W = ({ value, testId }: { value: any; testId?: string }) => {
      const text = value == null || String(value).trim() === "" || String(value) === "-" ? "" : String(value)
      return (
        <div className="qc-print-writable" data-testid={testId} data-blank={text ? "false" : "true"}>
          {text}
        </div>
      )
    }
    const winderReadings = (Array.isArray(winderPrintEntry.dimension_readings) ? winderPrintEntry.dimension_readings : [])
      .filter((row: any) => Object.values(row || {}).some(Boolean))
    const processReading = processPrintEntry.final_measurements || {}
    const hasProcessReading = Object.values(processReading).some(Boolean)
    const ovenQc = ovenPrintEntry.qc_readings || {}
    const ovenReading = {
      pre_weight: ovenPrintEntry.pre_weight || ovenQc.pre_weight || ovenPrintEntry.pre_oven_weight_kg || "",
      post_weight: ovenPrintEntry.post_weight || ovenQc.post_weight || ovenPrintEntry.post_oven_weight_kg || "",
      pre_moisture: ovenPrintEntry.pre_moisture || ovenQc.pre_moisture || ovenPrintEntry.moisture_before || "",
      post_moisture: ovenPrintEntry.post_moisture || ovenQc.post_moisture || ovenPrintEntry.moisture_after || "",
    }
    const ovenReadingEntered = Object.values(ovenReading).some(Boolean)
    // Sealed shipments from the dispatch module; fall back to the packing entry.
    const dispatchHistory: any[] = Array.isArray(card?.dispatch_history) ? card.dispatch_history : []
    const dispatchRows = dispatchHistory.length
      ? dispatchHistory
      : dispatchQty > 0
        ? [{ dispatch_date: packingPrintEntry.dispatch_date || dispatchPrintEntry.dispatch_date || "", dispatch_qty: dispatchQty, pending_qty: pendingQty }]
        : []

    // Job card layout (30 Nov 2026): labels in English + Hindi or English only, ranges printed or blank.
    const hindi = printLayout.language !== "EN"
    const showRanges = printLayout.reading_ranges === "PRINT"
    const L = ({ en, hi }: { en: string; hi?: string }) => (
      <>
        <span className="jc-en">{en}</span>
        {hi && hindi ? <span className="jc-hi">{hi}</span> : null}
      </>
    )
    const BandHi = ({ children }: { children: string }) => (hindi ? <span className="jc-band-hi">{children}</span> : null)
    // The REQ row says what a reading must be: the allowed band when QC set one, else the spec target.
    const Req = ({ value, hint, testId }: { value: any; hint?: string; testId?: string }) => {
      const band = hint && /\d/.test(hint) ? hint : ""
      return (
        <span data-testid={testId}>
          {/* A break opportunity after the dash keeps "120.3–120.7 mm" inside a narrow column. */}
          {band ? <span className="jc-req-value">{band.replace("–", "–\u200b")}</span> : value ? <span className="jc-req-value">{value}</span> : null}
          {!band && hint ? <span className="jc-req-hint">{hint}</span> : null}
        </span>
      )
    }
    // Card rows are fixed like the client's paper card; runs or samples beyond the rows are summed
    // on the last row and listed in full on the Production & QC log.
    const slotRuns = (stage: string, slots: number) => {
      const all = seasonalCard ? v2Rows(stage) : []
      return all.length <= slots ? { shown: all, rest: [] as any[] } : { shown: all.slice(0, slots - 1), rest: all.slice(slots - 1) }
    }
    const slotSamples = (stage: string, slots: number) => {
      const fails = v2Fails(stage)
      const all = seasonalCard ? v2Samples(stage).map((reading: any, index: number) => ({ reading, fails: fails[index] || new Set() })) : []
      return all.length <= slots ? { shown: all, restCount: 0 } : { shown: all.slice(0, slots - 1), restCount: all.length - slots + 1 }
    }
    const mark = (value: any, fails: Set<any> | undefined, code: string) =>
      value == null || value === "" ? value : fails?.has(code) ? `${value} ✗` : value
    const sumOf = (rows: any[], key: string) => num(rows.reduce((total: number, row: any) => total + Number(row[key] || 0), 0), 0) || "0"
    const MoreRuns = ({ rest, colSpan }: { rest: any[]; colSpan: number }) => (
      <tr className="jc-row-entry" data-testid="print-more-runs">
        <td className="jc-value jc-more" colSpan={colSpan}>
          +{rest.length} more runs · output {sumOf(rest, "produced")} · rejected {sumOf(rest, "rejected")} · good {sumOf(rest, "accepted")} — every run is on the Production &amp; QC log
        </td>
      </tr>
    )
    const MoreSamples = ({ count, colSpan }: { count: number; colSpan: number }) => (
      <tr className="jc-row-sample" data-testid="print-more-samples">
        <td className="jc-value jc-more" colSpan={colSpan}>+{count} more samples — all readings are on the Production &amp; QC log</td>
      </tr>
    )
    const Cols = () => (
      <colgroup>
        {[12, 12, 12, 12.5, 12, 12, 12, 15.5].map((width, index) => (
          <col key={index} style={{ width: `${width}%` }} />
        ))}
      </colgroup>
    )
    const SectionBand = ({ title, titleHi, shiftValue }: { title: string; titleHi: string; shiftValue?: string }) => (
      <tr className="jc-row-band">
        <td className={`jc-band${String(title).length > 30 ? " jc-band-long" : ""}`} colSpan={6}>
          {title} <BandHi>{titleHi}</BandHi>
        </td>
        <td className="jc-label"><L en="Shift" hi="शिफ्ट" /></td>
        <td className="jc-value jc-actual">{shiftValue || ""}</td>
      </tr>
    )
    const PeopleRows = ({ labels, values }: { labels: [string, string][]; values: any[] }) => (
      <>
        <tr className="jc-row-label jc-row-people">
          {labels.map(([en, hi]) => (
            <td key={en} className="jc-label" colSpan={2}><L en={en} hi={hi} /></td>
          ))}
        </tr>
        <tr className="jc-row-sign">
          {values.map((value, index) => (
            <td key={index} className="jc-value" colSpan={2}>{value || ""}</td>
          ))}
        </tr>
      </>
    )
    // The shift prints only when the runs really happened in one shift; otherwise the floor writes it.
    const actualShift = (stage: StageName, entry: any, printStage: any) => {
      if (seasonalCard) {
        const shifts = Array.from(new Set(v2Rows(stage).map((run: any) => String(run.shift_code || "")).filter(Boolean)))
        return shifts.length === 1 ? shifts[0].replace("SHIFT_", "") : ""
      }
      const done = printStage?.status === "COMPLETED"
      const code = done ? entry?.shift_code || printStage?.shift_code || "" : ""
      return code ? String(code).replace("SHIFT_", "").replace("_", " ") : ""
    }
    const flagged = (run: any) => (run?.details?.unscheduled_entry || run?.details?.machine_changed || run?.details?.material_prep_pending ? " †" : "")

    // Header values (client 2026-11-21): no system codes, no supplier in the colour, lot = job card no. The colour
    // is the master's name exactly as saved (29 Nov 2026): only a trailing " / <vendor>" that is a real parchment
    // vendor is dropped, so a name with its own slash prints in full.
    const cleanColour = (value: any) => colourName(blankDash(value) || "")
    const jobColor = cleanColour(card?.parchment_color || header.color || card?.spec_snapshot?.parchment_color || "")
    const weightPerPc = Number(clientSpec?.tube_weight?.avg || card?.spec_snapshot?.target_tube_weight || 0) || tubeDryWeightG
    const bambooCount = pcsPerBamboo > 0 && releaseQty > 0 ? Math.ceil(releaseQty / pcsPerBamboo) : 0
    // Header boxes follow the plant's job card layout (12 boxes, 2 rows). Vendor is the parchment maker of the
    // card's colour (owner decision 1, from the print facts); Mandrel prints the size only (8 Dec 2026).
    const facts = printFacts?.header
    const machineId = facts?.machine_id || header.assigned_winder_machine_id || ""
    const headerValue = (field: string): string => {
      switch (field) {
        case "date": return jobDate ? dateOnly(jobDate) : ""
        case "customer": return customerName
        case "denier": return blankDash(header.denier || "")
        case "vendor": return facts?.vendor || ""
        // Top box shows the mandrel size only (client 8 Dec 2026: no "OD110" code in the box).
        case "mandrel": return facts?.mandrel_od || mandrelSize
        case "mandrel_od": return facts?.mandrel_od || mandrelSize
        case "lot_no": return jobCardNumber
        case "size": return blankDash(header.product_size_label || "")
        case "weight": return weightPerPc > 0 ? `${num(weightPerPc)} g` : ""
        case "cs": return num(requiredCs) ? `${num(requiredCs)} kgf` : ""
        case "colour": return jobColor || cleanColour(header.parchment_paper || parchmentFamily || "")
        case "qty": return releaseQty ? `${num(releaseQty, 0)} pcs` : ""
        case "bamboo_count": return bambooCount ? num(bambooCount, 0) : ""
        case "pcs_per_bamboo": return num(pcsPerBamboo, 0)
        case "order_no": return facts?.order_no || salesOrderNumber || ""
        case "due_date": return facts?.due_date ? dateOnly(facts.due_date) : ""
        case "spec_no": return facts?.spec_no || (specReference !== "-" ? specReference : "")
        case "machine": return machineId ? machineLabelMap.get(String(machineId)) || "" : ""
        default: return ""
      }
    }
    const headerFields: [string, string, any][] = printLayout.header.map((box) => {
      const known = HEADER_FIELD_LABELS[box.field] || HEADER_FIELD_LABELS.blank
      const en = box.label || (box.field === "blank" ? "" : known.en)
      return [en, box.field === "blank" ? "" : known.hi, headerValue(box.field)]
    })

    // Oven: one batch block like the plant's paper card (client sketch 2026-11-21).
    const ovenRunsAll = seasonalCard ? v2Rows("OVEN") : []
    const ovenBatch = seasonalCard
      ? ovenRunsAll.length
        ? {
            qty: `${num(ovenRunsAll.reduce((sum: number, run: any) => sum + Number(run.accepted || 0), 0), 0)}${ovenRunsAll.some((run: any) => Number(run.rejected || 0) > 0) ? ` (−${num(ovenRunsAll.reduce((sum: number, run: any) => sum + Number(run.rejected || 0), 0), 0)})` : ""}${ovenRunsAll.some((run: any) => flagged(run)) ? " †" : ""}`,
            operator: Array.from(new Set(ovenRunsAll.map((run: any) => run.operator_name).filter(Boolean))).join(", "),
            supervisor: closeSign("OVEN"),
            qc: "",
            start: runClock(ovenRunsAll.map((run: any) => run.details?.start_time).filter(Boolean).sort()[0]),
            end: runClock(ovenRunsAll.map((run: any) => run.details?.end_time).filter(Boolean).sort().slice(-1)[0]),
          }
        : null
      : ovenPrintStage?.status === "COMPLETED" || Boolean(ovenPrintEntry.bamboo_count_in)
        ? {
            qty: ovenPrintEntry.bamboo_count_out || ovenPrintEntry.bamboo_count_in || num(ovenPrintStage?.output_qty, 0),
            operator: ovenPrintEntry.operator_name || "",
            supervisor: ovenPrintEntry.supervisor_sign || closeSign("OVEN"),
            qc: ovenPrintEntry.qc_sign || "",
            start: cardTime(ovenPrintEntry.start_time),
            end: cardTime(ovenPrintEntry.end_time),
          }
        : null
    const winderRunRows = printLayout.run_rows.winder
    const processRunRows = printLayout.run_rows.process
    const winderSampleRows = printLayout.rows.winder
    const ovenRows = printLayout.rows.oven
    const processSampleRows = printLayout.rows.process
    const ovenSlots4 = slotSamples("OVEN", ovenRows)
    const ovenSample = (index: number) => {
      if (seasonalCard) {
        if (ovenSlots4.restCount && index === ovenRows - 1) return null
        const slot = ovenSlots4.shown[index]
        const sample = slot?.reading || {}
        return (key: string) => mark(sample[key] ?? "", slot?.fails, key)
      }
      if (index === 0 && ovenReadingEntered) return (key: string) => (ovenReading as any)[key] || (key === "cs" ? ovenQc.cs || "" : "")
      if (index === 1) return (key: string) => String((ovenPrintEntry.qc_readings_2 || {})[key] ?? "")
      return () => ""
    }
    const OvenCols = () => (
      <colgroup>
        {[11, 13.5, 12, 10.5, 10.6, 10.6, 10.6, 10.6, 11].map((width, index) => (
          <col key={index} style={{ width: `${width}%` }} />
        ))}
      </colgroup>
    )
    const OvenHead = ({ en, hi, hint, testId }: { en: string; hi: string; hint?: string; testId?: string }) => (
      <td className="jc-label">
        <L en={en} hi={hi} />
        {hint && showRanges ? <span className="jc-head-hint" data-testid={testId}>{/\d/.test(hint) ? hint.replace("–", "–​") : hint}</span> : null}
      </td>
    )
    const ovenReadingCells = (index: number) => {
      const value = ovenSample(index)
      if (value === null) {
        return <td className="jc-value jc-more" colSpan={5}>+{ovenSlots4.restCount} more samples — all on the Production &amp; QC log</td>
      }
      return (
        <>
          {["pre_weight", "post_weight", "pre_moisture", "post_moisture", "cs"].map((key) => (
            <td key={key} className="jc-value jc-reading"><W value={value(key)} testId={index === 0 ? `oven-${key.replace("_", "-")}` : undefined} /></td>
          ))}
        </>
      )
    }

    const winderRuns3 = slotRuns("WINDER", winderRunRows)
    const processRuns3 = slotRuns("PROCESS", processRunRows)
    const processSlots4 = slotSamples("PROCESS", processSampleRows)
    const winderSlots4 = slotSamples("WINDER", winderSampleRows)
    // The Combination box spans the run rows, the readings label, the ranges row (when printed) and the readings.
    const comboRowSpan = 1 + winderRunRows + 1 + (showRanges ? 1 : 0) + winderSampleRows
    const ovenTopRows = Math.ceil(ovenRows / 2)
    const ovenTimeRows = ovenRows - ovenTopRows
    const recipePlies = recipeRows.reduce((sum: number, row: any) => sum + Number(row.plyCount || row.actualPlyCount || 0), 0)

    return (
      <div className="jc-print-host" ref={paperHostRef}>
        {previewOnly ? null : (
        <div className="no-print jc-toolbar" data-testid="print-structure">
          <ol className="jc-structure">
            <li><strong>Page 1 · front</strong> job card: 12 header boxes, then winding, oven and process line{printLayout.dispatch === "FRONT" ? " and dispatch" : ""} · layout v{printLayoutVersion}</li>
            <li><strong>Page 2 · back</strong> the spec page from the card&apos;s release record: size, paper, wet/dry and moisture, adhesive, tooling and packing{printLayout.dispatch === "BACK" ? ", dispatch" : ""}</li>
            {seasonalCard ? (
              <li>
                <label className="jc-qc-toggle">
                  <input type="checkbox" checked={includeLog} onChange={(event) => setIncludeLogChoice(event.target.checked)} data-testid="print-include-log" />
                  <span><strong>Page 3</strong> production &amp; QC log: every run and every reading</span>
                </label>
              </li>
            ) : (
              <li>
                <label className="jc-qc-toggle">
                  <input type="checkbox" checked={includeQcSheet} onChange={(event) => setIncludeQcSheet(event.target.checked)} disabled={!hasFrozenQc} />
                  <span><strong>Page 3</strong> add QC evidence page</span>
                </label>
              </li>
            )}
          </ol>
          <div className="jc-toolbar-actions">
            <DenierEditor jobCardId={String(card?.id || jobCardId || "")} value={String(header.denier || "")} canEdit={canEditDenier} onSaved={() => jobCardQuery.refetch()} />
            <RemarkEditor jobCardId={String(card?.id || jobCardId || "")} value={String(header.release_remark || (facts as any)?.remark || (printFactsQuery.data as any)?.header?.remark || "")} canEdit={canEditDenier} onSaved={() => { void jobCardQuery.refetch(); void printFactsQuery.refetch() }} />
            <span>A4 portrait · two-sided, flip on long edge · scale 100%</span>
            <button type="button" onClick={() => window.print()} className="jc-print-btn" disabled={printFactsQuery.isLoading}>
              <Printer className="h-4 w-4" />
              {printFactsQuery.isLoading ? "Loading the back…" : "Print Job Card"}
            </button>
          </div>
        </div>
        )}
        <div className="jc-root tube-paper" style={{ zoom: paperZoom }}>

        {/* ---------------- FRONT: client job card (format of 21 Nov 2026) ---------------- */}
        <section className="jc-page jc-front" data-testid="print-page-winding">
          <div className="jc-fit-box">
          <div className="jc-fit" ref={frontFitRef}>
          <table className="jc-grid jc-title">
            <Cols />
            <tbody>
              <tr className="jc-row-title">
                <td colSpan={2} className="jc-brand">
                  <img src="/amigo-hariom-logo.svg" alt={header.company_name || "Amigo | Hariom"} className="jc-logo" />
                  {plantLabel ? <div className="jc-brand-sub">{plantLabel}</div> : null}
                </td>
                <td colSpan={2} className="jc-heading">
                  <div className="jc-heading-title">Job Card</div>
                  {card?.spec_snapshot?.provisional ? <div className="jc-heading-hi" data-testid="print-provisional" style={{ fontWeight: 900, letterSpacing: "0.08em", border: "1.5px solid #000", padding: "0 4px", display: "inline-block" }}>PROVISIONAL SPEC · theory not final</div> : null}
                  {hindi ? <div className="jc-heading-hi">जॉब कार्ड</div> : null}
                </td>
                <td colSpan={3} className="jc-remark-box" data-testid="print-remark-box">
                  <div className="jc-remark-label">
                    REMARK{hindi ? <span className="jc-hi"> रिमार्क</span> : null}
                  </div>
                  {String(header.release_remark || (facts as any)?.remark || (printFactsQuery.data as any)?.header?.remark || "").trim() ? (
                    <div className="jc-remark-text">{String(header.release_remark || (facts as any)?.remark || (printFactsQuery.data as any)?.header?.remark || "").trim()}</div>
                  ) : null}
                  <div className="jc-remark-write-space" aria-hidden="true" />
                </td>
                <td className="jc-qr">
                  {/* About 18 mm printed with white all round, level M: reads first time from a creased or smudged print. */}
                  <QRCodeSVG value={qrValue} size={160} level="M" data-testid="print-card-qr" />
                </td>
              </tr>
            </tbody>
          </table>

          {/* 12 header boxes: label on top, value big and bold below */}
          <table className="jc-grid jc-head-grid" data-testid="print-header-boxes">
            <colgroup>
              {[0, 1, 2, 3, 4, 5].map((index) => (
                <col key={index} style={{ width: `${100 / 6}%` }} />
              ))}
            </colgroup>
            <tbody>
              {[0, 6].map((start) => (
                <tr key={start} className="jc-row-head">
                  {headerFields.slice(start, start + 6).map(([en, hi, value], offset) => {
                    // Text size, alignment, bold and writing space per box come from the layout (client 8 Dec 2026);
                    // the lot box keeps room to write by hand unless the layout turns it off.
                    const box = printLayout.header[start + offset] || { field: "blank" as const }
                    const align = boxAlign(box).toLowerCase() as "left" | "center" | "right"
                    const writeMm = BOX_WRITE_MM[boxWrite(box)]
                    return (
                      <td key={`${start + offset}-${en}`} className="jc-head-cell" style={{ textAlign: align }} data-testid={`print-head-${box.field || "blank"}`}>
                        <div className="jc-head-label"><L en={en} hi={hi} /></div>
                        <div className="jc-sys" style={{ fontSize: `${BOX_SIZE_PT[boxSize(box)]}pt`, fontWeight: boxBold(box) ? 900 : 500 }}>{value || ""}</div>
                        {writeMm ? <div className="jc-write-space" style={{ height: `${writeMm}mm` }} data-testid={box.field === "lot_no" ? "print-lot-write-space" : `print-write-space-${start + offset}`} /> : null}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>

          <div className="jc-columns">
          <div className="jc-col">
          {/* WINDER */}
          <table className="jc-grid jc-section">
            <Cols />
            <tbody>
              <SectionBand
                title={`Winder No. ${winderPrintEntry.winder_no || (seasonalCard && v2Machine("WINDER")) || winderPlan.machineLabel || ""}`.trim()}
                titleHi="वाइंडर"
                shiftValue={actualShift("WINDER", winderPrintEntry, winderPrintStage)}
              />
              <PeopleRows
                labels={[["Operator Name", "ऑपरेटर नेम"], ["Pattiwala Name", "पट्टीवाला नेम"], ["Supervisor Sign", "सुपरवाइजर साइन"], ["QC Sign", "क्यूसी साइन"]]}
                values={seasonalCard ? [v2People("WINDER").operator, v2People("WINDER").helper, closeSign("WINDER"), ""] : [winderPrintEntry.operator_name, winderPrintEntry.pattiwala_name || winderPrintEntry.helper_name, winderPrintEntry.supervisor_sign || closeSign("WINDER"), winderPrintEntry.qc_sign]}
              />
              <tr className="jc-row-label">
                <td className="jc-label"><L en="Output Qty" hi="आउटपुट क्वांटिटी" /></td>
                <td className="jc-label"><L en="Reject Qty" hi="रिजेक्ट क्वांटिटी" /></td>
                <td className="jc-label"><L en="Accepted Qty" hi="स्वीकृत क्वांटिटी" /></td>
                <td className="jc-label"><L en="Accepted Pcs" hi="स्वीकृत पीस" /></td>
                <td className="jc-label"><L en="Start Time (A)" hi="स्टार्ट टाइम" /></td>
                <td className="jc-label"><L en="End Time (B)" hi="एंड टाइम" /></td>
                <td className={`jc-combo${printLayout.combination === "EMPTY" ? " jc-combo-empty" : ""}`} colSpan={2} rowSpan={comboRowSpan} data-testid="print-recipe-box" data-combination={printLayout.combination}>
                  <div className="jc-combo-title"><L en={printLayout.combination === "EMPTY" ? "Combination" : "Combination (Recipe)"} hi="रेसिपी" /></div>
                  {printLayout.combination === "EMPTY" ? null : (<>
                  <table className={`jc-combo-table${recipeRows.length > 6 ? " jc-combo-dense" : ""}`}>
                    <tbody>
                      {recipeRows.map((row: any, index: number) => (
                        <tr key={`combo-${index}`}>
                          <td className="jc-combo-code">{row.code || row.variety || "Paper"}</td>
                          <td className="jc-combo-num">{num(row.gsm, 0)}</td>
                          <td className="jc-combo-ply">×{num(row.plyCount || row.actualPlyCount, 0)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <div className="jc-combo-foot">
                    <span>Plies <strong>{num(recipePlies, 0)}</strong></span>
                    <span>Paper <strong>{withUnit(recipeSummary?.paper_total_g, "g")}</strong></span>
                    <span>Glue <strong>{withUnit(recipeSummary?.adhesive_total_g, "g")}</strong></span>
                  </div>
                  {printLayout.combination === "RECIPE_ADHESIVE" && adhesiveComponents.length ? (
                    <div className="jc-combo-glue" data-testid="print-recipe-adhesive">
                      <div className="jc-combo-glue-title"><L en="Adhesive" hi="गोंद" /></div>
                      {adhesiveComponents.map((component: any, index: number) => (
                        <div key={`glue-${index}`} className="jc-combo-glue-row">
                          <span>{component.name || component.code || "Adhesive"}</span>
                          <strong>{num(component.ratio_percent, 0)}%</strong>
                        </div>
                      ))}
                    </div>
                  ) : null}
                  </>)}
                </td>
              </tr>
              {Array.from({ length: winderRunRows }, (_, index) => {
                const first = index === 0
                const run = seasonalCard ? winderRuns3.shown[index] : null
                const accepted = Number(winderPrintEntry.accepted_bamboo_count || 0)
                if (seasonalCard && winderRuns3.rest.length && index === winderRunRows - 1) return <MoreRuns key="winder-more" rest={winderRuns3.rest} colSpan={6} />
                if (seasonalCard) {
                  return (
                    <tr key={`winder-row-${index}`} className="jc-row-entry" data-testid={run ? "print-winder-run" : undefined}>
                      <td className="jc-value jc-actual">{run ? `${num(run.produced, 0)}${flagged(run)}` : ""}</td>
                      <td className="jc-value jc-actual">{run ? `${num(run.rejected, 0)}${run.details?.reject_code ? ` ${run.details.reject_code}` : ""}` : ""}</td>
                      <td className="jc-value jc-actual">{run ? num(run.accepted, 0) : ""}</td>
                      <td className="jc-value jc-actual">{run && pcsPerBamboo ? num(Number(run.accepted) * pcsPerBamboo, 0) : ""}</td>
                      <td className="jc-value jc-actual">{run ? runClock(run.details?.start_time) : ""}</td>
                      <td className="jc-value jc-actual">{run ? runClock(run.details?.end_time) : ""}</td>
                    </tr>
                  )
                }
                return (
                  <tr key={`winder-row-${index}`} className="jc-row-entry">
                    <td className="jc-value jc-actual">{first ? displayWinderQty(winderPrintEntry.bamboo_count_produced, winderPrintEntry.winding_meters_produced) : ""}</td>
                    <td className="jc-value jc-actual">{first ? displayWinderQty(winderPrintEntry.reject_bamboo_count, winderPrintEntry.reject_winding_meters) : ""}</td>
                    <td className="jc-value jc-actual">{first ? displayWinderQty(winderPrintEntry.accepted_bamboo_count, winderPrintEntry.accepted_winding_meters) : ""}</td>
                    <td className="jc-value jc-actual">{first && accepted && pcsPerBamboo ? num(accepted * pcsPerBamboo, 0) : ""}</td>
                    <td className="jc-value jc-actual">{first ? cardTime(winderPrintEntry.start_time) : ""}</td>
                    <td className="jc-value jc-actual">{first ? cardTime(winderPrintEntry.end_time) : ""}</td>
                  </tr>
                )
              })}
              <tr className="jc-row-label">
                <td className="jc-label"><L en="ID" hi="आई.डी." /></td>
                <td className="jc-label"><L en="OD" hi="ओ.डी." /></td>
                <td className="jc-label"><L en="Length" hi="लंबाई" /></td>
                <td className="jc-label"><L en="Weight" hi="वज़न" /></td>
                <td className="jc-label"><L en="C.S" hi="सी.एस." /></td>
                <td className="jc-label"><L en="Pasting" hi="चिपकना" /></td>
              </tr>
              {showRanges ? <tr className="jc-row-req" data-testid="print-winder-allowed-row" data-profile-revision={String(inspectionProfileRevision(stageQcInspection("WINDER"), frozenQcProfile()) ?? "")}>
                <td className="jc-value"><Req value={num(clientSpec?.id?.avg)} hint={allowed(winderQcRules, "id", range(clientSpec?.id))} /></td>
                <td className="jc-value"><Req value={num(clientSpec?.od?.avg)} hint={allowed(winderQcRules, "od", range(clientSpec?.od))} /></td>
                <td className="jc-value"><Req value={withUnit(header.selected_bamboo_length_mm || selectedBambooLength, "mm", 0)} hint={allowed(winderQcRules, "height", "bamboo")} /></td>
                <td className="jc-value"><Req value={withUnit(bambooWetWeightG, "g", 0)} hint={allowed(winderQcRules, "weight", "wet bamboo")} /></td>
                <td className="jc-value"><Req value={num(manufacturingSpec?.winder_pre_dry_cs)} hint={allowed(winderQcRules, "cs", "pre-dry")} /></td>
                <td className="jc-value"><Req value="" hint={allowed(winderQcRules, "pasting", "visual · OK / NG")} /></td>
              </tr> : null}
              {Array.from({ length: winderSampleRows }, (_, index) => {
                if (winderSlots4.restCount && index === winderSampleRows - 1) return <MoreSamples key="winder-more-samples" count={winderSlots4.restCount} colSpan={6} />
                const slot = winderSlots4.shown[index]
                const reading = (seasonalCard ? slot?.reading : winderReadings[index]) || {}
                const fails = slot?.fails
                return (
                  <tr key={`winder-sample-${index}`} className="jc-row-sample" data-testid="print-winder-sample">
                    <td className="jc-value"><W value={mark(reading.id, fails, "id")} testId={`winder-id-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.od, fails, "od")} testId={`winder-od-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.height || reading.length, fails, reading.height != null ? "height" : "length")} testId={`winder-height-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.weight, fails, "weight")} testId={`winder-weight-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.cs, fails, "cs")} testId={`winder-cs-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.pasting, fails, "pasting")} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>

          {/* OVEN: qty, people and signs on the left; two weighed samples per block on the right */}
          <table className="jc-grid jc-section jc-oven" data-testid="print-oven-pair-table">
            <OvenCols />
            <tbody>
              <tr className="jc-row-band">
                <td className="jc-band" colSpan={7}>
                  {`Oven ${ovenPrintEntry.oven_no || (seasonalCard && v2Machine("OVEN")) || ovenPlan.machineLabel || ""}`.trim()} <BandHi>ओवन</BandHi>
                </td>
                <td className="jc-label"><L en="Shift" hi="शिफ्ट" /></td>
                <td className="jc-value jc-actual">{actualShift("OVEN", ovenPrintEntry, ovenPrintStage)}</td>
              </tr>
              <tr className="jc-row-label jc-row-oven-head" data-testid="print-page-oven">
                <OvenHead en="Oven Qty" hi="ओवन क्वांटिटी" />
                <OvenHead en="Operator Name" hi="ऑपरेटर नेम" />
                <OvenHead en="Supervisor" hi="सुपरवाइजर" />
                <OvenHead en="QC Sign" hi="क्यूसी साइन" />
                <OvenHead en="Pre-Wt" hi="पहले वज़न" hint={allowed(ovenQcRules, "pre_weight", withUnit(bambooWetWeightG, "g", 0) || "record")} testId="allowed-pre_weight" />
                <OvenHead en="Post Wt" hi="बाद वज़न" hint={allowed(ovenQcRules, "post_weight", withUnit(bambooDryWeightG, "g", 0) || "record")} testId="allowed-post_weight" />
                <OvenHead en="Pre-Moist" hi="पहले नमी" hint={allowed(ovenQcRules, "pre_moisture", "record")} testId="allowed-pre_moisture" />
                <OvenHead en="Post-Moist" hi="बाद नमी" hint={allowed(ovenQcRules, "post_moisture", range(clientSpec?.moisture, 1) ? `${range(clientSpec?.moisture, 1)} %` : "record")} testId="allowed-post_moisture" />
                <OvenHead en="C.S" hi="सी.एस." hint={allowed(ovenQcRules, "cs", "record")} testId="allowed-oven-cs" />
              </tr>
              {/* Oven rows from the layout: qty / people on the upper half, start / end time on the lower half. */}
              {Array.from({ length: ovenRows }, (_, index) => (
                <tr key={`oven-row-${index}`} className="jc-row-oven" data-testid={index === 0 && ovenBatch ? "print-oven-run" : index === 1 ? "print-oven-pair" : undefined}>
                  {index === 0 ? (
                    <>
                      <td className="jc-value jc-actual" rowSpan={ovenTopRows}>{ovenBatch?.qty || ""}</td>
                      <td className="jc-value jc-actual jc-name" rowSpan={ovenTopRows}>{ovenBatch?.operator || ""}</td>
                      <td className="jc-value jc-actual jc-name" rowSpan={ovenTopRows}>{ovenBatch?.supervisor || ""}</td>
                      <td className="jc-value jc-actual jc-name" rowSpan={ovenTopRows}>{ovenBatch?.qc || ""}</td>
                    </>
                  ) : null}
                  {index === ovenTopRows && ovenTimeRows > 0 ? (
                    <>
                      <td className="jc-label jc-time-label" rowSpan={ovenTimeRows}><L en="Start Time" hi="स्टार्ट टाइम" /></td>
                      <td className="jc-value jc-actual" rowSpan={ovenTimeRows}>{ovenBatch?.start || ""}</td>
                      <td className="jc-label jc-time-label" rowSpan={ovenTimeRows}><L en="End Time" hi="एंड टाइम" /></td>
                      <td className="jc-value jc-actual" rowSpan={ovenTimeRows}>{ovenBatch?.end || ""}</td>
                    </>
                  ) : null}
                  {ovenReadingCells(index)}
                </tr>
              ))}
              {seasonalCard && ovenRunsAll.length > 1 ? (
                <tr className="jc-row-note">
                  <td className="jc-value jc-more" colSpan={9}>{ovenRunsAll.length} oven runs: qty is the total good, times are first start and last end — every run is on the Production &amp; QC log</td>
                </tr>
              ) : null}
            </tbody>
          </table>
          </div>
          <div className="jc-col">
          {/* PROCESS LINE */}
          <table className="jc-grid jc-section" data-testid="print-page-process">
            <Cols />
            <tbody>
              <SectionBand
                title={`Process Line ${processPrintEntry.process_line_no || (seasonalCard && v2Machine("PROCESS")) || processPlan.machineLabel || ""}`.trim()}
                titleHi="प्रोसेस लाइन"
                shiftValue={actualShift("PROCESS", processPrintEntry, processPrintStage)}
              />
              <PeopleRows
                labels={[["Operator Name", "ऑपरेटर नेम"], ["Packing Name", "पैकिंग नेम"], ["Supervisor Sign", "सुपरवाइजर साइन"], ["QC Sign", "क्यूसी साइन"]]}
                values={seasonalCard ? [v2People("PROCESS").operator, v2People("PROCESS").helper || v2People("PACKING").operator, closeSign("PROCESS"), ""] : [processPrintEntry.operator_name, packingPrintEntry.packer_name || packingPrintEntry.operator_name, packingPrintEntry.supervisor_sign || processPrintEntry.supervisor_sign || closeSign("PROCESS"), qcPrintEntry.qc_sign || processPrintEntry.qc_sign]}
              />
              <tr className="jc-row-label">
                <td className="jc-label"><L en="Total Oven Qty" hi="कुल ओवन क्वांटिटी" /></td>
                <td className="jc-label"><L en="Process Qty" hi="प्रोसेस क्वांटिटी" /></td>
                <td className="jc-label"><L en="Reject Qty" hi="रिजेक्ट क्वांटिटी" /></td>
                <td className="jc-label"><L en="Accepted Pcs" hi="स्वीकृत पीस" /></td>
                <td className="jc-label" colSpan={2}><L en="Start Time (A)" hi="स्टार्ट टाइम" /></td>
                <td className="jc-label" colSpan={2}><L en="End Time (B)" hi="एंड टाइम" /></td>
              </tr>
              {Array.from({ length: processRunRows }, (_, index) => {
                const first = index === 0 && processPrintStage?.status === "COMPLETED"
                const processQty = Number(processPrintEntry.process_qty || processPrintStage?.output_qty || 0)
                const rejectQty = Number(processPrintEntry.reject_qty || processPrintStage?.scrap_qty || 0)
                const run = seasonalCard ? processRuns3.shown[index] : null
                const ovenTotal = seasonalCard
                  ? v2Rows("OVEN").length ? num(v2Rows("OVEN").reduce((sum: number, e: any) => sum + Number(e.accepted || 0), 0), 0) : ""
                  : processPrintStage?.status === "COMPLETED" || ovenPrintStage?.status === "COMPLETED" ? num(ovenPrintStage?.output_qty, 0) : ""
                const totalCell = index === 0 ? <td className="jc-value jc-actual" rowSpan={processRunRows}>{ovenTotal}</td> : null
                if (seasonalCard && processRuns3.rest.length && index === processRunRows - 1) return <MoreRuns key="process-more" rest={processRuns3.rest} colSpan={7} />
                if (seasonalCard) {
                  return (
                    <tr key={`process-row-${index}`} className="jc-row-entry" data-testid={run ? "print-process-run" : undefined}>
                      {totalCell}
                      <td className="jc-value jc-actual">{run ? `${num(run.produced, 0)}${flagged(run)}` : ""}</td>
                      <td className="jc-value jc-actual">{run ? `${num(run.rejected, 0)}${run.details?.reject_code ? ` ${run.details.reject_code}` : ""}` : ""}</td>
                      <td className="jc-value jc-actual">{run ? num(run.accepted, 0) : ""}</td>
                      <td className="jc-value jc-actual" colSpan={2}>{run ? runClock(run.details?.start_time) : ""}</td>
                      <td className="jc-value jc-actual" colSpan={2}>{run ? runClock(run.details?.end_time) : ""}</td>
                    </tr>
                  )
                }
                return (
                  <tr key={`process-row-${index}`} className="jc-row-entry">
                    {totalCell}
                    <td className="jc-value jc-actual">{first ? num(processQty, 0) : ""}</td>
                    <td className="jc-value jc-actual">{first ? num(rejectQty, 0) : ""}</td>
                    <td className="jc-value jc-actual">{first ? num(Math.max(0, processQty - rejectQty), 0) : ""}</td>
                    <td className="jc-value jc-actual" colSpan={2}>{first ? cardTime(processPrintEntry.start_time) : ""}</td>
                    <td className="jc-value jc-actual" colSpan={2}>{first ? cardTime(processPrintEntry.end_time) : ""}</td>
                  </tr>
                )
              })}
              <tr className="jc-row-label">
                <td className="jc-label"><L en="ID" hi="आई.डी." /></td>
                <td className="jc-label"><L en="OD" hi="ओ.डी." /></td>
                <td className="jc-label"><L en="Length" hi="लंबाई" /></td>
                <td className="jc-label"><L en="Weight" hi="वज़न" /></td>
                <td className="jc-label"><L en="C.S" hi="सी.एस." /></td>
                <td className="jc-label"><L en="Pasting" hi="चिपकना" /></td>
                <td className="jc-label"><L en="Notch Distance" hi="नॉच डिस्टेंस" /></td>
                <td className="jc-label"><L en="Notch Depth" hi="नॉच गहराई" /></td>
              </tr>
              {showRanges ? <tr className="jc-row-req" data-testid="print-process-allowed-row">
                <td className="jc-value"><Req value={num(clientSpec?.id?.avg)} hint={allowed(processQcRules, "id", range(clientSpec?.id))} /></td>
                <td className="jc-value"><Req value={num(clientSpec?.od?.avg)} hint={allowed(processQcRules, "od", range(clientSpec?.od))} /></td>
                <td className="jc-value"><Req value={num(clientSpec?.length?.avg ?? header.tube_length_mm)} hint={allowed(processQcRules, "height", range(clientSpec?.length))} /></td>
                <td className="jc-value"><Req value={withUnit(tubeDryWeightG || clientSpec?.tube_weight?.avg, "g")} hint={allowed(processQcRules, "weight", range(clientSpec?.tube_weight))} /></td>
                <td className="jc-value"><Req value={num(requiredCs)} hint={allowed(processQcRules, "cs", range(clientSpec?.cs))} /></td>
                <td className="jc-value"><Req value="" hint={allowed(processQcRules, "pasting", "visual · OK / NG")} /></td>
                <td className="jc-value"><Req value={setup.notch_distance || ""} hint={allowed(processQcRules, "notch_distance", "mm")} /></td>
                <td className="jc-value"><Req value={setup.notch_depth || ""} hint={allowed(processQcRules, "notch_depth", "mm")} /></td>
              </tr> : null}
              {Array.from({ length: processSampleRows }, (_, index) => {
                if (processSlots4.restCount && index === processSampleRows - 1) return <MoreSamples key="process-more-samples" count={processSlots4.restCount} colSpan={8} />
                const slot = processSlots4.shown[index]
                const reading = seasonalCard ? slot?.reading || {} : index === 0 && hasProcessReading ? processReading : index === 1 ? processPrintEntry.qc_readings_2 || {} : {}
                const fails = slot?.fails
                return (
                  <tr key={`process-sample-${index}`} className="jc-row-sample jc-row-sample-tall" data-testid="print-process-sample">
                    <td className="jc-value"><W value={mark(reading.id, fails, "id")} /></td>
                    <td className="jc-value"><W value={mark(reading.od, fails, "od")} /></td>
                    <td className="jc-value"><W value={mark(reading.height || reading.length, fails, reading.height != null ? "height" : "length")} testId={`process-height-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.weight, fails, "weight")} testId={`process-weight-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.cs, fails, "cs")} testId={`process-cs-${index}`} /></td>
                    <td className="jc-value"><W value={mark(reading.pasting, fails, "pasting")} /></td>
                    <td className="jc-value"><W value={mark(reading.notch_distance, fails, "notch_distance")} /></td>
                    <td className="jc-value"><W value={mark(reading.notch_depth, fails, "notch_depth")} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>

          {/* DISPATCH on the front only when the layout says so (the client design prints it on the back). */}
          {printLayout.dispatch === "FRONT" ? (
          <table className="jc-grid jc-section" data-testid="print-dispatch">
            <Cols />
            <tbody>
              <tr className="jc-row-band">
                <td className="jc-band" colSpan={8}>Dispatch <BandHi>डिस्पैच</BandHi></td>
              </tr>
              <tr className="jc-row-label">
                <td className="jc-label" colSpan={2}><L en="Dispatch Date" hi="डिस्पैच तारीख" /></td>
                <td className="jc-label" colSpan={2}><L en="Dispatch Qty" hi="डिस्पैच क्वांटिटी" /></td>
                <td className="jc-label" colSpan={2}><L en="Pending Quantity" hi="पेंडिंग क्वांटिटी" /></td>
                <td className="jc-label" colSpan={2}><L en="Supervisor Sign" hi="सुपरवाइजर साइन" /></td>
              </tr>
              {/* Three rows for the floor; up to four filled; beyond that the latest three and a total line. */}
              {dispatchRows.length > 4 ? (
                <tr className="jc-row-entry">
                  <td className="jc-value jc-actual" colSpan={8}>
                    {dispatchRows.length - 3} earlier dispatches · {num(dispatchRows.slice(0, dispatchRows.length - 3).reduce((sum: number, row: any) => sum + Number(row.dispatch_qty || 0), 0), 0)} pcs (see dispatch register)
                  </td>
                </tr>
              ) : null}
              {Array.from({ length: dispatchRows.length > 4 ? 3 : Math.max(3, dispatchRows.length) }, (_, index) => {
                const shipment = dispatchRows.length > 4 ? dispatchRows[dispatchRows.length - 3 + index] : dispatchRows[index]
                return (
                  <tr key={`dispatch-row-${index}`} className="jc-row-entry" data-testid="print-dispatch-row">
                    <td className="jc-value jc-actual" colSpan={2}>{shipment?.dispatch_date ? dateOnly(shipment.dispatch_date) : ""}</td>
                    <td className="jc-value jc-actual" colSpan={2}>{shipment ? num(shipment.dispatch_qty, 0) : ""}</td>
                    <td className="jc-value jc-actual" colSpan={2}>{shipment ? num(shipment.pending_qty, 0) : ""}</td>
                    <td className="jc-value jc-actual" colSpan={2}>{shipment && !dispatchHistory.length ? packingPrintEntry.supervisor_sign || "" : ""}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          ) : null}

          {/* Stage close strip: every stage's close (who · when, short, or closed with Process). */}
          {printLayout.stage_close ? (
          <div className="jc-tolerance jc-closes" data-testid="print-stage-closes">
            <strong>Stage close</strong>
            {closeStages.map((stage) => {
              const c = closeOf(stage)
              return (
                <span key={stage} data-testid={`print-close-${stage.toLowerCase()}`}>
                  {STAGE_WORD[stage]}{" "}
                  <b>{!c ? "open" : c.withStage ? `with ${c.withStage}` : c.slittingWithWinding ? "with Winding" : [c.at, c.by].filter(Boolean).join(" · ") || "closed"}</b>
                  {c?.short ? " · short" : ""}
                  {c?.flags ? ` · ${c.flags}` : ""}
                </span>
              )
            })}
          </div>
          ) : null}
          {seasonalCard && seasonEntries.some((e: any) => e.details?.unscheduled_entry || e.details?.machine_changed || e.details?.material_prep_pending) ? (
            <p className="jc-footnote">† Run entered before the planner placed this stage, on another machine, or before the slitting record (shown to the owner under Reports › Exceptions).</p>
          ) : null}
          {seasonalCard && seasonEntries.some((e: any) => e.evaluation?.verdict === "FAIL") ? (
            <p className="jc-footnote">✗ Reading outside its allowed limit — saved and flagged for QC, not held.</p>
          ) : null}
          <p className="jc-footnote jc-layout-note" data-testid="print-layout-version">Layout v{printLayoutVersion}</p>
          </div>
          </div>
          </div>
          </div>
        </section>

        {/* ---------------- BACK: approved spec sheet for this job card ---------------- */}
        <section className="jc-page jc-back jc-spec-back" data-testid="print-page-spec">
          {/* The back prints the card's own release record (the front's figures), as the plant's layout says. */}
          <div className="jc-spec-wrap">
            <JobCardBack
              facts={card?.spec_id ? printFacts : null}
              layout={printLayout}
              layoutVersion={printLayoutVersion}
              dispatchRows={dispatchRows}
              loading={printFactsQuery.isLoading}
              failed={printFactsQuery.isError}
            />
          </div>
        </section>

        {/* ---------------- PAGE 3 (seasonal cards): production & QC log ---------------- */}
        {seasonalCard && includeLog && !previewOnly ? (
          <section className="jc-page jc-log-page" data-testid="print-page-log">
            <SeasonPrintLog card={card} machineLabel={(id: any) => machineLabelMap.get(String(id)) || String(id).slice(0, 8)} />
          </section>
        ) : null}


        {/* ---------------- OPTIONAL: signed stage QC evidence ---------------- */}
        {includeQcSheet && hasFrozenQc && !previewOnly ? (
          <section className="jc-page jc-qc-sheet" data-testid="print-page-qc">
            <table className="jc-grid">
              <Cols />
              <tbody>
                <tr className="jc-row-ident">
                  <td className="jc-label"><L en="JC No." /></td>
                  <td className="jc-value jc-value-strong">{jobCardNumber}</td>
                  <td className="jc-band" colSpan={4}>
                    Stage QC <span className="jc-band-hi">क्यूसी</span>
                  </td>
                  <td className="jc-label"><L en="Lot No." hi="लॉट नंबर" /></td>
                  <td className="jc-value jc-value-strong">{lotNumber}</td>
                </tr>
              </tbody>
            </table>
            {renderStageQc("WINDER", { print: true })}
            {renderStageQc("OVEN", { print: true })}
            {renderStageQc("PROCESS", { print: true })}
          </section>
        ) : null}
        </div>

        <style jsx global>{`
          .jc-print-host {
            width: 100%;
          }
          /* Each page is a real A4 portrait sheet (210 x 297 mm, 5 mm margin) so the preview matches the paper
             (client 2026-10-25: "need to portrait mode"). */
          .jc-root {
            --jc-ink: #0f172a;
            --jc-muted: #475569;
            --jc-shade: #eef2f6;
            --jc-band: #1e293b;
            color: var(--jc-ink);
            width: 210mm;
            margin: 0 auto;
            font-family: Arial, "Helvetica Neue", "Nirmala UI", "Mangal", "Noto Sans Devanagari", sans-serif;
          }
          .jc-toolbar {
            display: flex;
            flex-wrap: wrap;
            align-items: flex-start;
            justify-content: space-between;
            gap: 10px 16px;
            max-width: 210mm;
            margin: 0 auto 12px;
            border: 1px solid hsl(var(--border));
            border-radius: 12px;
            background: hsl(var(--card));
            padding: 10px 14px;
            font-size: 13px;
            color: hsl(var(--muted-foreground));
          }
          .jc-structure {
            display: grid;
            gap: 3px;
            margin: 0;
            padding: 0;
            list-style: none;
          }
          .jc-structure strong {
            color: hsl(var(--foreground));
          }
          .jc-toolbar-actions {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 8px 12px;
            font-size: 12px;
          }
          /* 44 px tap targets on the phone (client quality bar): the whole label is the tap area. */
          .jc-qc-toggle {
            display: inline-flex;
            align-items: center;
            gap: 10px;
            min-height: 44px;
            cursor: pointer;
            font-size: 13px;
            color: hsl(var(--foreground));
          }
          .jc-qc-toggle input[type="checkbox"] {
            width: 20px;
            height: 20px;
            flex-shrink: 0;
            accent-color: hsl(var(--primary));
          }
          .jc-print-btn {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            min-height: 44px;
            border-radius: 12px;
            background: hsl(var(--primary));
            padding: 8px 16px;
            font-size: 14px;
            font-weight: 600;
            color: hsl(var(--primary-foreground));
          }
          .jc-page {
            box-sizing: border-box;
            width: 210mm;
            height: 297mm;
            overflow: visible;
            display: flex;
            flex-direction: column;
            background: #fff;
            padding: 5mm;
            box-shadow: 0 26px 80px rgba(15, 23, 42, 0.14);
          }
          .jc-log-page,
          .jc-qc-sheet {
            height: auto;
            min-height: 297mm;
          }
          /* Portrait front: Winding, Oven, Process line, Dispatch + tolerances, one below the other. */
          .jc-columns {
            display: grid;
            grid-template-columns: minmax(0, 1fr);
            gap: 0;
            align-items: start;
          }
          .jc-col > .jc-section:first-child { margin-top: 1.5mm; }
          /* Front: everything inside one A4 page; scaled down only if content would spill. */
          .jc-fit-box {
            height: 100%;
            overflow: hidden;
          }
          .jc-fit {
            transform-origin: top left;
          }
          .jc-page + .jc-page {
            margin-top: 14px;
          }
          .jc-grid {
            width: 100%;
            table-layout: fixed;
            border-collapse: collapse;
          }
          .jc-gap {
            margin-top: 2.2mm;
          }
          .jc-grid td {
            border: 0.8pt solid var(--jc-ink);
            padding: 0.5mm 1.2mm;
            vertical-align: top;
            overflow: hidden;
            font-size: 8.5pt;
            line-height: 1.1;
          }
          /* The app shell styles every content table (".tube-content table td": 13px, extra padding in
             compact density). These selectors outrank it so the card prints the same for every user. */
          .jc-root table.jc-grid > tbody > tr > td {
            padding: 0.6mm 1.2mm;
            font-size: 9pt;
          }
          .jc-root table.jc-grid > tbody > tr > td.jc-value {
            font-size: 10pt;
          }
          .jc-root table.jc-grid > tbody > tr > td.jc-value-strong {
            font-size: 9.5pt;
          }
          .jc-label {
            background: var(--jc-shade);
          }
          .jc-en {
            display: block;
            font-size: 8pt;
            font-weight: 700;
            line-height: 1;
            color: var(--jc-ink);
          }
          /* Hindi labels (client 2026-11-21: "too light and small"): near-black, semi-bold, one size under the English. */
          .jc-hi {
            display: block;
            margin-top: 0.3mm;
            font-size: 7.6pt;
            font-weight: 600;
            line-height: 1.1;
            color: #1f2937;
            font-family: "Nirmala UI", "Mangal", "Noto Sans Devanagari", Arial, sans-serif;
          }
          .jc-row-band .jc-en,
          .jc-row-band .jc-hi,
          .jc-row-people .jc-en,
          .jc-row-people .jc-hi {
            display: inline;
            margin-right: 1.2mm;
          }
          .jc-heading-title .jc-hi,
          .jc-footnote .jc-hi {
            display: inline;
          }
          .jc-value {
            font-size: 9pt;
            font-weight: 600;
            vertical-align: middle !important;
          }
          .jc-value-strong {
            font-size: 9.5pt;
            font-weight: 800;
          }
          .jc-band {
            background: var(--jc-band);
            color: #fff;
            text-align: center;
            vertical-align: middle !important;
            font-size: 11pt !important;
            font-weight: 900;
            letter-spacing: 0.22em;
            text-transform: uppercase;
          }
          .jc-band-hi {
            font-size: 9pt;
            font-weight: 600;
            letter-spacing: 0.04em;
            text-transform: none;
            opacity: 0.85;
          }
          .jc-req-tag {
            display: inline-block;
            margin-right: 1.2mm;
            border: 0.6pt solid var(--jc-muted);
            border-radius: 1mm;
            padding: 0 0.8mm;
            font-size: 5.6pt;
            font-weight: 800;
            letter-spacing: 0.06em;
            color: var(--jc-muted);
            vertical-align: middle;
          }
          .jc-req-value {
            font-weight: 800;
          }
          .jc-req-hint {
            display: block;
            font-size: 6.4pt;
            font-weight: 500;
            color: var(--jc-muted);
          }
          /* Fewer rows than before, each taller, so the floor has room to write (client 2026-11-21). */
          .jc-row-title td { height: 19mm; vertical-align: middle; }
          .jc-row-head td { height: 11mm; }
          .jc-row-label td { height: 6.4mm; }
          .jc-row-band td { height: 6.6mm; }
          .jc-row-sign td { height: 7.4mm; }
          .jc-row-sign .jc-value { font-size: 9.5pt !important; line-height: 1.05; }
          .jc-row-band .jc-value { font-size: 9pt !important; white-space: nowrap; }
          .jc-row-entry td { height: 7.6mm; }
          .jc-row-req td { height: 6.2mm; background: #f8fafc; }
          .jc-row-sample td { height: 7mm; }
          .jc-row-sample-tall td { height: 8.2mm; }
          .jc-row-oven td { height: 7.2mm; }
          .jc-row-oven-head td { height: 9.5mm; vertical-align: top; }
          .jc-row-note td { height: 5mm; }
          .jc-time-label { vertical-align: middle !important; }
          .jc-head-hint { display: block; margin-top: 0.4mm; font-size: 7.4pt; font-weight: 800; color: #0f5132; line-height: 1.05; overflow-wrap: anywhere; }
          .jc-oven .jc-reading { vertical-align: middle !important; }
          .jc-band-long { font-size: 8.6pt !important; letter-spacing: 0.06em !important; }
          .jc-fit { padding: 0 0.6pt; box-sizing: border-box; }
          .jc-actual.jc-name { font-size: 8pt !important; font-weight: 700 !important; line-height: 1.05; overflow-wrap: anywhere; }
          .jc-more { font-size: 7.6pt !important; font-weight: 700 !important; color: var(--jc-muted) !important; font-style: italic; }
          .jc-section { margin-top: 1mm; border-top: 1.4pt solid var(--jc-ink); }
          .jc-logo { height: 7mm; width: auto; max-width: 100%; }
          .jc-jcno { font-size: 11pt; font-family: "SFMono-Regular", Menlo, Consolas, monospace; }
          .jc-head-cell { vertical-align: top !important; padding: 0.5mm 1.2mm !important; }
          .jc-head-label .jc-en, .jc-head-label .jc-hi { display: inline; margin-right: 1.2mm; }
          .jc-write-space { height: 8mm; margin-top: 0.8mm; border-bottom: 0.7pt dotted #444; }
          .jc-sys { margin-top: 0.8mm; font-size: 11pt; font-weight: 900; line-height: 1.05; color: #000; overflow-wrap: anywhere; }
          .jc-actual { font-size: 11pt !important; font-weight: 800 !important; color: #000; }
          .jc-req-value { display: inline; font-size: 8.8pt; font-weight: 900; color: #000; margin-right: 1mm; }
          .jc-req-hint { display: inline; font-size: 7.6pt; font-weight: 700; color: #0f5132; }
          .jc-combo { vertical-align: top !important; background: #fff !important; padding: 1mm 1.6mm !important; }
          /* Empty Combination box (client design, 30 Nov 2026): ruled for writing the recipe by hand. */
          .jc-combo.jc-combo-empty { background: repeating-linear-gradient(180deg, #fff 0, #fff 6.6mm, #b8b8b8 6.6mm, #b8b8b8 calc(6.6mm + 0.5pt)) !important; background-position: 0 5mm !important; }
          .jc-combo-title .jc-en, .jc-combo-title .jc-hi { display: inline; margin-right: 1mm; }
          .jc-combo-title .jc-en { text-decoration: underline; }
          .jc-combo-table { width: 100%; border-collapse: collapse; margin-top: 0.6mm; }
          .jc-root .jc-combo-table td { border: 0 !important; padding: 0.35mm 0 !important; font-size: 10pt !important; font-weight: 900; line-height: 1.15; color: #000; }
          .jc-root .jc-combo-dense td { font-size: 8.4pt !important; line-height: 1.05; padding: 0.1mm 0 !important; }
          .jc-combo-code { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 0; width: 62%; }
          .jc-combo-num { text-align: right; width: 18%; font-weight: 700 !important; }
          .jc-combo-ply { text-align: right; width: 20%; }
          .jc-combo-foot { display: flex; flex-wrap: wrap; gap: 0.6mm 2.4mm; margin-top: 1mm; border-top: 0.8pt solid var(--jc-ink); padding-top: 0.8mm; font-size: 8pt; font-weight: 700; }
          .jc-combo-foot strong { font-size: 9.5pt; font-weight: 900; }
          .jc-combo-glue { margin-top: 1mm; border-top: 0.6pt dashed var(--jc-muted); padding-top: 0.8mm; color: #000; }
          .jc-combo-glue-title .jc-en, .jc-combo-glue-title .jc-hi { display: inline; margin-right: 1mm; }
          .jc-combo-glue-title .jc-en { text-decoration: underline; }
          .jc-combo-glue-row { display: flex; justify-content: space-between; gap: 1.5mm; margin-top: 0.5mm; font-size: 8.8pt; font-weight: 800; line-height: 1.15; }
          .jc-combo-glue-row span { overflow-wrap: anywhere; }
          .jc-combo-glue-row strong { font-weight: 900; white-space: nowrap; }
          .jc-notch-cell { vertical-align: top !important; background: #fff !important; padding: 0.6mm 1mm !important; }
          .jc-notch-head { display: flex; align-items: baseline; justify-content: space-between; gap: 1mm; font-size: 7pt; font-weight: 700; }
          .jc-notch-head .jc-en, .jc-notch-head .jc-hi { display: inline; margin-right: 0.8mm; }
          .jc-notch-sketch { max-height: 19mm; overflow: hidden; }
          .jc-notch-sketch svg { width: 100%; height: auto; max-height: 17mm; }
          .jc-notch-sketch p, .jc-notch-sketch dl, .jc-notch-sketch figcaption { display: none !important; }
          .jc-tolerance { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.6mm 3.2mm; margin-top: 1mm; border: 0.8pt solid var(--jc-ink); padding: 0.8mm 1.6mm; font-size: 7.4pt; }
          .jc-tolerance strong { font-size: 7.6pt; font-weight: 900; letter-spacing: 0.08em; text-transform: uppercase; }
          .jc-tolerance b { font-size: 8.4pt; font-weight: 900; color: #000; }
          /* Back: the landscape spec sheet (287 x 200 mm) is turned a quarter to fill the portrait page (200 x 287 mm). */
          .jc-spec-back { overflow: hidden; position: relative; }
          .jc-spec-wrap { width: 287mm; height: 200mm; transform-origin: top left; transform: translateX(200mm) rotate(90deg); }
          .jc-spec-wrap .spec-print-preview { width: 287mm; max-width: none; margin: 0; padding: 0; }
          .jc-spec-wrap .spec-print-sheet { width: 287mm; height: 200mm; box-shadow: none; }
          /* Page 3: production & QC log, fixed column widths so it never runs off the page. */
          .jc-log { color: #000; font-size: 7.6pt; }
          .jc-log-table { width: 100%; table-layout: fixed; border-collapse: collapse; margin-top: 1mm; }
          .jc-root table.jc-log-table > * > tr > th,
          .jc-root table.jc-log-table > * > tr > td { border: 0.6pt solid var(--jc-ink); padding: 0.5mm 1mm; font-size: 7.4pt; line-height: 1.2; vertical-align: top; text-align: left; overflow-wrap: anywhere; }
          /* .jc-root raises specificity over the app's ".tube-content table th" (nowrap, 11.5px). */
          .jc-root .jc-log-table th { background: var(--jc-shade); font-weight: 700; font-size: 7.4pt; letter-spacing: 0; color: var(--jc-ink); white-space: normal; }
          .jc-root table.jc-log-table > tbody > tr > td.num { text-align: right; font-variant-numeric: tabular-nums; }
          .jc-log-table .sub { display: block; font-size: 6.4pt; font-weight: 500; color: var(--jc-muted); }
          .jc-log-table .fail { font-weight: 900; }
          .jc-log-table tr { break-inside: avoid; page-break-inside: avoid; }
          .jc-log-table thead { display: table-header-group; }
          .jc-root table.jc-log-table > thead > tr.jc-log-allowed > th { background: #f8fafc; color: #0f5132; font-size: 6.8pt; }
          .jc-root table.jc-log-table > tbody > tr > td.jc-log-band { background: var(--jc-band); color: #fff; text-align: center !important; font-size: 11pt !important; font-weight: 900; letter-spacing: 0.18em; text-transform: uppercase; }
          .jc-root table.jc-log-table > tbody > tr > td.jc-log-band span { margin-left: 2mm; font-size: 8.5pt; letter-spacing: 0; text-transform: none; opacity: 0.85; }
          .jc-log-title td small { display: block; font-size: 6.4pt; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: var(--jc-muted); }
          .jc-log-title td b { font-size: 9pt; }
          .jc-log-h { margin: 2.6mm 0 0; font-size: 8.6pt; font-weight: 800; break-after: avoid; page-break-after: avoid; }
          .jc-log-note { margin-top: 1.4mm; font-size: 6.8pt; color: var(--jc-muted); }
          .jc-brand {
            vertical-align: middle !important;
          }
          .jc-company {
            font-size: 12.5pt;
            font-weight: 900;
            letter-spacing: 0.12em;
            text-transform: uppercase;
          }
          .jc-brand-sub {
            margin-top: 1mm;
            font-size: 7.5pt;
            color: var(--jc-muted);
          }
          .jc-heading {
            text-align: center;
            vertical-align: middle !important;
          }
          .jc-heading-title {
            font-size: 14.5pt;
            font-weight: 900;
            letter-spacing: 0.12em;
            text-transform: uppercase;
            line-height: 1.1;
          }
          .jc-heading-hi {
            margin-top: 0.8mm;
            font-size: 10pt;
            font-weight: 700;
            letter-spacing: 0;
            color: var(--jc-ink);
          }
          .jc-remark-box {
            vertical-align: top !important;
            text-align: left !important;
            padding: 1mm 1.8mm !important;
          }
          .jc-remark-label {
            font-size: 6.5pt;
            font-weight: 800;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            color: var(--jc-muted);
            line-height: 1.1;
          }
          .jc-remark-label .jc-hi {
            font-size: 6.5pt;
            font-weight: 600;
            text-transform: none;
            letter-spacing: 0;
          }
          .jc-remark-text {
            margin-top: 0.6mm;
            font-size: 7.5pt;
            font-weight: 700;
            line-height: 1.2;
            color: var(--jc-ink);
            max-height: 7.5mm;
            overflow: hidden;
            word-break: break-word;
          }
          .jc-remark-write-space {
            min-height: 7mm;
          }
          .jc-heading-refs {
            display: flex;
            justify-content: center;
            gap: 6mm;
            margin-top: 1.2mm;
            font-size: 8.5pt;
            color: var(--jc-muted);
          }
          .jc-heading-refs strong {
            color: var(--jc-ink);
          }
          .jc-qr {
            text-align: center;
            vertical-align: middle !important;
            padding: 0 !important;
          }
          /* 21 mm (about 18 mm once the front is fitted to the page) keeps each square near 0.5 mm, with
             at least 2 mm of white to the cell lines. */
          .jc-qr svg {
            display: block;
            width: 21mm;
            height: 21mm;
            margin: 0 auto;
          }
          .jc-drawing {
            flex: 1 1 auto;
            min-height: 60mm;
            margin-top: 2.2mm;
            border: 0.8pt solid var(--jc-ink);
            padding: 1.2mm 1.6mm;
            display: flex;
            flex-direction: column;
          }
          .jc-drawing-title .jc-en,
          .jc-drawing-title .jc-hi {
            display: inline;
            margin-right: 2mm;
          }
          .jc-drawing-tooling {
            display: flex;
            flex-wrap: wrap;
            gap: 1mm 4mm;
            margin-top: 1mm;
            padding-bottom: 1mm;
            border-bottom: 0.6pt dashed var(--jc-muted);
            font-size: 7.6pt;
            color: var(--jc-muted);
          }
          .jc-drawing-tooling strong {
            color: var(--jc-ink);
          }
          .qc-print-writable {
            min-height: 5mm;
          }
          .jc-qc-sheet .qc-print-writable {
            min-height: 9mm;
          }
          .jc-footnote {
            margin-top: 0.6mm;
            font-size: 6.4pt;
            line-height: 1.1;
            color: var(--jc-muted);
          }

          @media print {
            @page {
              size: A4 portrait;
              margin: 5mm;
            }
            html,
            body {
              background: #fff !important;
              -webkit-print-color-adjust: exact;
              print-color-adjust: exact;
            }
            .no-print,
            header:not(.spec-print-header),
            aside,
            nav {
              display: none !important;
            }
            /* Strip the dashboard shell (sidebar offset, padding, mesh) so the
               card sits flush inside the A4 portrait print margins. */
            .bg-dashboard-mesh {
              background: #fff !important;
            }
            .bg-dashboard-mesh > div,
            .bg-dashboard-mesh main {
              padding: 0 !important;
              margin: 0 !important;
              max-width: none !important;
            }
            .jc-print-host {
              width: auto;
            }
            .jc-root {
              width: 200mm;
              max-width: none !important;
              zoom: 1 !important;
            }
            .jc-page {
              width: 200mm;
              min-height: 0;
              height: 287mm;
              max-height: none;
              overflow: visible;
              padding: 0;
              box-shadow: none !important;
              break-inside: auto;
              page-break-inside: auto;
            }
            .jc-log-page,
            .jc-qc-sheet {
              height: auto;
              min-height: 0;
              break-before: page;
              page-break-before: always;
            }
            .jc-page + .jc-page {
              margin-top: 0;
            }
            .jc-front { height: 287mm; min-height: 0; overflow: visible; }
            .jc-spec-back {
              width: 200mm;
              height: 287mm;
              min-height: 0;
              overflow: hidden;
            }
            /* The back carries the landscape spec sheet turned a quarter onto the portrait page. */
            .jc-spec-wrap .spec-print-preview,
            .jc-spec-wrap .spec-print-sheet {
              width: 287mm !important;
              height: 200mm !important;
              box-shadow: none !important;
            }
            .jc-front,
            .jc-back {
              break-after: page !important;
              page-break-after: always !important;
            }
            .jc-root > .jc-page:last-of-type {
              break-after: auto !important;
              page-break-after: auto !important;
            }
          }
        `}</style>
      </div>
    )
  }

  if (!jobCardId) {
    return (
      <div className="rounded-xl border border-dashed border-border bg-card p-8 text-sm text-muted-foreground">
        Select a job card to load the document.
      </div>
    )
  }

  if (jobCardQuery.isLoading || printPlant.probing) {
    return <div className="rounded-xl border border-border bg-card p-8 text-sm text-muted-foreground">Loading job card...</div>
  }

  if (mode === "print" && printPlant.missing) {
    return (
      <div role="alert" className="rounded-xl border border-signal-rose-line bg-signal-rose-soft p-8 text-sm text-signal-rose-ink" data-testid="print-card-missing">
        <b>No such job card {printPlant.multiPlant ? "in your plants" : "in this plant"}.</b> Open the card from the{" "}
        <Link href="/production/job-cards" className="font-semibold underline underline-offset-2">
          job cards list
        </Link>{" "}
        and print it from there.
      </div>
    )
  }

  if (jobCardQuery.isError || !card) {
    return <div className="rounded-xl border border-signal-rose-line bg-signal-rose-soft p-8 text-sm text-signal-rose-ink">Unable to load job card.</div>
  }

  // Print of a card found in another plant: say which plant the page switched to (not printed).
  const printWithNotice = () => (
    <>
      {printPlant.switchedTo ? (
        <p role="status" className="no-print mx-auto mb-3 flex max-w-[210mm] items-center gap-2 rounded-xl border border-signal-blue-line bg-signal-blue-soft px-3.5 py-2.5 text-[13px] font-medium text-signal-blue-ink" data-testid="print-plant-switched">
          <ArrowLeftRight className="h-4 w-4 shrink-0" aria-hidden="true" /> Switched to {printPlant.switchedToName} for this card
        </p>
      ) : null}
      {renderReleasePrintLayout()}
    </>
  )

  if (seasonalCard) {
    // Seasonal cards keep the same job card layout (page 3 adds the production & QC log);
    // only stage logging uses continuous entries.
    if (mode === "print") return printWithNotice()
    return renderCompactExecutionLayout()
  }

  if (mode === "print") {
    return printWithNotice()
  }

  if (mode === "view" || mode === "supervisor") {
    return renderCompactExecutionLayout()
  }

  return (
    <div className="mx-auto max-w-6xl space-y-4 print:max-w-none">
      <div className="no-print flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted-foreground">
          Snapshot Mode: <span className="font-semibold text-foreground">{card.snapshot_mode}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {mode === "view" && (
            <>
              <Link
                href={`/production/job-cards/${jobCardId}/print`}
                className="inline-flex items-center gap-2 border border-slate-900 px-4 py-2 text-sm font-semibold text-foreground"
              >
                <Printer className="h-4 w-4" />
                Print
              </Link>
              <Link
                href={`/production/entry/${jobCardId}`}
                className="inline-flex items-center gap-2 bg-slate-900 px-4 py-2 text-sm font-semibold text-white"
              >
                Open floor entry
              </Link>
            </>
          )}
        </div>
      </div>

      <section className="border-2 border-slate-900 bg-card p-4 print:p-3">
        <div className="grid gap-4 border-b border-slate-400 pb-4 md:grid-cols-[minmax(0,1.3fr)_220px]">
          <div>
            <div className="text-xs font-semibold uppercase tracking-[0.25em] text-muted-foreground">
              {documentSnapshot?.header?.company_name || "Hari Om Paper"}
            </div>
            <h1 className="mt-2 text-3xl font-bold uppercase tracking-wide text-foreground">Job Card</h1>
            {card?.spec_snapshot?.provisional ? <p className="mt-1 inline-block rounded border-2 border-signal-amber-line bg-signal-amber-soft px-2 text-sm font-extrabold uppercase tracking-wider text-signal-amber-ink" data-testid="doc-provisional">Provisional spec · theory numbers not final</p> : null}
            <div className="mt-3 grid gap-2 md:grid-cols-3">
              <LabeledValue label="Date" value={documentSnapshot?.header?.date || ""} />
              <LabeledValue label="Shift" value={documentSnapshot?.header?.shift || ""} />
              <LabeledValue label="Plant" value={displayPlantScope(documentSnapshot?.header?.plant_id, "")} />
            </div>
          </div>
          <div className="justify-self-end border border-border p-3 text-center">
            <div className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">QR Lookup</div>
            <div className="mt-2 inline-flex justify-center">
              <QRCodeSVG value={qrValue} size={108} />
            </div>
            <div className="mt-2 text-[11px] text-muted-foreground">{qrValue}</div>
          </div>
        </div>

        <div className="mt-4 grid gap-2 md:grid-cols-4">
          <LabeledValue label="Planned Machine" value={lineMachineLabel} />
          <LabeledValue label="Job Card Number" value={card.job_card_ref} />
          <LabeledValue label="Sales Order Number" value={salesOrderNoOf(card, documentSnapshot?.header)} />
          <LabeledValue label="Customer Name" value={documentSnapshot?.header?.customer_name || ""} />
          <LabeledValue label="Product Size" value={documentSnapshot?.header?.product_size_label || ""} />
          <LabeledValue label="Parchment" value={parchmentLabel} />
          <LabeledValue label="Mandrel Size" value={mandrelLabel} />
          <LabeledValue label="Planned Shift" value={primaryStageAssignment.shiftLabel || documentSnapshot?.header?.shift || ""} />
          <LabeledValue label="Order Quantity (pcs)" value={formatNumber(documentSnapshot?.header?.order_quantity_pcs, 0)} />
          <LabeledValue label="Required C.S" value={formatNumber(documentSnapshot?.header?.required_cs)} />
          <LabeledValue label="Pcs per Bamboo" value={formatNumber(documentSnapshot?.header?.pcs_per_bamboo, 0)} />
          <LabeledValue label="Target Bamboo Count" value={formatNumber(documentSnapshot?.header?.target_bamboo_count, 0)} />
        </div>

        <section className="mt-4 grid gap-3 md:grid-cols-4">
          <div className="rounded-xl border border-border bg-muted px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">Execution Setup</p>
            <p className="mt-2 text-base font-semibold text-foreground">{primaryStageAssignment.machineLabel || lineMachineLabel}</p>
            <p className="mt-1 text-xs text-muted-foreground">{primaryStageAssignment.shiftLabel || "Planner assignment pending"}</p>
          </div>
          <div className="rounded-xl border border-border bg-muted px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">Mandrel + Size</p>
            <p className="mt-2 text-base font-semibold text-foreground">{mandrelLabel}</p>
            <p className="mt-1 text-xs text-muted-foreground">{documentSnapshot?.header?.product_size_label || "-"}</p>
          </div>
          <div className="rounded-xl border border-border bg-muted px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">Parchment</p>
            <p className="mt-2 text-base font-semibold text-foreground">{parchmentLabel}</p>
            <p className="mt-1 text-xs text-muted-foreground">Chosen on the sales order line</p>
          </div>
          <div className="rounded-xl border border-border bg-muted px-4 py-3">
            <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">Packaging</p>
            <p className="mt-2 text-base font-semibold text-foreground">{packagingSummary || "-"}</p>
            <p className="mt-1 text-xs text-muted-foreground">{documentSnapshot?.setup_tooling?.packing_instructions || "No extra packing instructions"}</p>
          </div>
        </section>

        {renderRestrictedPhysicalOutput()}
        {renderLateQualityException()}
        <section className="mt-4 border border-slate-800">
          <div className="border-b border-slate-800 bg-muted px-3 py-2 text-sm font-bold uppercase tracking-wide text-foreground">
            Material Truth
          </div>
          <div className="grid gap-2 p-3 md:grid-cols-5">
            <LabeledValue label="Planned Output" value={formatNumber(documentSnapshot?.material_truth?.planned_output_qty, 0)} />
            <LabeledValue label="Issued to Winder" value={formatNumber(documentSnapshot?.material_truth?.issued_input_qty, 0)} />
            <LabeledValue label="Produced" value={formatNumber(documentSnapshot?.material_truth?.produced_output_qty, 0)} />
            <LabeledValue label="Packed" value={formatNumber(documentSnapshot?.material_truth?.packed_qty, 0)} />
            <LabeledValue label="Dispatched" value={formatNumber(documentSnapshot?.material_truth?.dispatched_qty, 0)} />
          </div>
        </section>

        <section className="mt-4 grid gap-3 md:grid-cols-3">
          <div className="rounded-xl border border-signal-cyan-line bg-signal-cyan-soft p-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-signal-cyan-ink">WIP</div>
            <div className="mt-2 text-2xl font-semibold text-foreground">{formatNumber(wipQty, 0)}</div>
            <div className="mt-1 text-sm text-muted-foreground">Open quantity still in process for this job card.</div>
          </div>
          <div className="rounded-xl border border-signal-amber-line bg-signal-amber-soft p-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-signal-amber-ink">Carry Forward</div>
            <div className="mt-2 text-2xl font-semibold text-foreground">{formatNumber(carryForward.remaining_qty || 0, 0)}</div>
            <div className="mt-1 text-sm text-muted-foreground">
              {carryForward.suggested ? carryForward.reason : "No remainder suggestion from completed stages yet."}
            </div>
          </div>
          <div className={`rounded-xl border p-4 ${dispatchGateBlocked ? "border-signal-rose-line bg-signal-rose-soft" : "border-signal-emerald-line bg-signal-emerald-soft"}`} data-testid="dispatch-gate">
            <div className={`text-xs font-semibold uppercase tracking-wide ${dispatchGateBlocked ? "text-signal-rose-ink" : "text-signal-emerald-ink"}`}>Dispatch Gate</div>
            <div className="mt-2 text-2xl font-semibold text-foreground">{dispatchGateBlocked ? "Blocked" : "Ready"}</div>
            <div className="mt-1 text-sm text-muted-foreground">
              {dispatchGateBlocked
                ? `Pending: ${incompleteUpstreamStages.join(", ")}${activeHoldCount > 0 ? ` | QC holds ${activeHoldCount}` : ""}`
                : "Packing and QC are complete with no active hold."}
            </div>
          </div>
        </section>

        <div className="mt-5 grid gap-4 lg:grid-cols-2">
          <MatrixBlock title="Client Specifications" ranges={documentSnapshot?.client_spec} />
          <section className="border border-slate-800">
            <div className="border-b border-slate-800 bg-muted px-3 py-2 text-sm font-bold uppercase tracking-wide text-foreground">
              Manufacturing Specifications
            </div>
            <div className="grid gap-2 p-3 md:grid-cols-2">
              <LabeledValue label="Oven Dry Weight" value={formatNumber(documentSnapshot?.manufacturing_spec?.oven_dry_weight)} />
              <LabeledValue label="With Mandrel Weight" value={formatNumber(documentSnapshot?.manufacturing_spec?.with_mandrel_weight)} />
              <LabeledValue label="Winder Pre-Dry C.S" value={formatNumber(documentSnapshot?.manufacturing_spec?.winder_pre_dry_cs)} />
              <LabeledValue label="Final Required C.S" value={formatNumber(documentSnapshot?.manufacturing_spec?.final_required_cs)} />
              <LabeledValue label="GSM (derived)" value={formatNumber(documentSnapshot?.manufacturing_spec?.gsm_derived)} />
            </div>
          </section>
        </div>

        <section className="mt-4 border border-slate-800">
          <div className="border-b border-slate-800 bg-muted px-3 py-2 text-sm font-bold uppercase tracking-wide text-foreground">
            Setup / Tooling
          </div>
          <div className="grid gap-2 p-3 md:grid-cols-3">
            <LabeledValue label="Mandrel" value={mandrelLabel} />
            <LabeledValue label="Notch" value={documentSnapshot?.setup_tooling?.notch_type || ""} />
            <LabeledValue label="Blade" value={documentSnapshot?.setup_tooling?.blade || ""} />
            <LabeledValue label="Holder" value={documentSnapshot?.setup_tooling?.notching_holder || documentSnapshot?.setup_tooling?.holder || ""} />
            <LabeledValue label="V + Flat" value={documentSnapshot?.setup_tooling?.v_flat || ""} />
            <LabeledValue label="Punch" value={documentSnapshot?.setup_tooling?.punch || ""} />
            <LabeledValue label="Direction" value={documentSnapshot?.setup_tooling?.notch_direction || documentSnapshot?.setup_tooling?.tube_direction || ""} />
            <LabeledValue label="Notch Distance" value={documentSnapshot?.setup_tooling?.notch_distance || ""} />
            <LabeledValue label="Notch Deep" value={documentSnapshot?.setup_tooling?.notch_depth || ""} />
            <LabeledValue label="Qty / Box" value={documentSnapshot?.setup_tooling?.qty_per_box || ""} />
            <LabeledValue label="Box" value={documentSnapshot?.setup_tooling?.box || ""} />
            <LabeledValue
              label="Tool Trail"
              value={toolingUsage.map((row: any) => `${row.label || row.category}: ${row.tool_name}`).filter(Boolean).join(" | ")}
              className="md:col-span-3"
            />
            <LabeledValue label="Special Instructions" value={documentSnapshot?.setup_tooling?.special_instructions || ""} className="md:col-span-3" />
            <LabeledValue label="Packing Instructions" value={documentSnapshot?.setup_tooling?.packing_instructions || ""} className="md:col-span-3" />
          </div>
        </section>

        <div className="mt-4 space-y-4">
          {renderSlittingSection()}
          {renderWinderSection()}
          {renderOvenSection()}
          {renderProcessSection()}
          {renderPackingSection()}
          {renderQcSection()}
          {renderDispatchSection()}
        </div>

        {(documentSnapshot?.sections_meta?.legacy_notes?.length > 0 || documentSnapshot?.sections_meta?.missing_fields?.length > 0) && (
          <section className="mt-4 border border-dashed border-slate-400 px-3 py-3 text-xs text-muted-foreground">
            {documentSnapshot?.sections_meta?.legacy_notes?.length > 0 && (
              <div>{documentSnapshot.sections_meta.legacy_notes.join(" ")}</div>
            )}
            {documentSnapshot?.sections_meta?.missing_fields?.length > 0 && (
              <div className="mt-1">
                Missing fields: {documentSnapshot.sections_meta.missing_fields.join(", ")}
              </div>
            )}
          </section>
        )}
      </section>

      <style jsx global>{`
        @media print {
          .no-print {
            display: none !important;
          }

          header:not(.spec-print-header),
          aside,
          nav {
            display: none !important;
          }

          body {
            background: #fff !important;
          }

          .qc-exception,
          .qc-exception-fail,
          .qc-exception-fail * {
            color: #000 !important;
            background: #fff !important;
            border-color: #000 !important;
          }

          section,
          table,
          tr {
            break-inside: avoid;
          }
        }
      `}</style>
    </div>
  )
}


/** The card's denier on the print toolbar (never printed itself): shown, and editable for planning roles. */
function DenierEditor({ jobCardId, value, canEdit, onSaved }: { jobCardId: string; value: string; canEdit: boolean; onSaved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(value)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => { if (!editing) setText(value) }, [value, editing])
  if (!jobCardId) return null
  const save = async () => {
    setSaving(true)
    setError("")
    try {
      await api.put(`/api/production/job-cards/${jobCardId}/denier`, { denier: text.trim() })
      setEditing(false)
      onSaved()
    } catch (err: any) {
      setError(describeApiError(err, "Denier was not saved."))
    } finally {
      setSaving(false)
    }
  }
  if (!editing) {
    return (
      <span className="inline-flex min-h-11 items-center gap-2" data-testid="print-denier">
        <span>Denier <strong className="text-foreground">{value || "not set"}</strong></span>
        {canEdit ? <button type="button" className="font-semibold text-primary hover:underline" onClick={() => setEditing(true)} data-testid="print-denier-edit">{value ? "Change" : "Add"}</button> : null}
      </span>
    )
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <label className="inline-flex items-center gap-2">
        <span>Denier</span>
        <input value={text} maxLength={40} autoFocus onChange={(event) => setText(event.target.value)} placeholder="e.g. 75D/36F" className="h-11 w-36 rounded-xl border border-border bg-card px-3 text-sm font-semibold text-foreground sm:h-9" data-testid="print-denier-input" />
      </label>
      <button type="button" className="erp-btn-primary !h-11 sm:!h-9" disabled={saving} onClick={save} data-testid="print-denier-save">{saving ? "Saving…" : "Save"}</button>
      <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" disabled={saving} onClick={() => { setEditing(false); setError("") }}>Cancel</button>
      {error ? <span className="text-signal-rose-ink">{error}</span> : null}
    </span>
  )
}

/** The card's release remark on the print toolbar (never printed itself): editable pre-print. */
function RemarkEditor({ jobCardId, value, canEdit, onSaved }: { jobCardId: string; value: string; canEdit: boolean; onSaved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(value)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => { if (!editing) setText(value) }, [value, editing])
  if (!jobCardId) return null
  const save = async () => {
    setSaving(true)
    setError("")
    try {
      await api.put(`/api/production/job-cards/${jobCardId}/remark`, { release_remark: text.trim() })
      setEditing(false)
      onSaved()
    } catch (err: any) {
      setError(describeApiError(err, "Remark was not saved."))
    } finally {
      setSaving(false)
    }
  }
  if (!editing) {
    return (
      <span className="inline-flex min-h-11 items-center gap-2" data-testid="print-remark">
        <span>Remark <strong className="text-foreground">{value ? (value.length > 28 ? `${value.slice(0, 28)}…` : value) : "empty"}</strong></span>
        {canEdit ? <button type="button" className="font-semibold text-primary hover:underline" onClick={() => setEditing(true)} data-testid="print-remark-edit">{value ? "Edit" : "Add"}</button> : null}
      </span>
    )
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <label className="inline-flex items-center gap-2">
        <span>Remark</span>
        <input value={text} maxLength={200} autoFocus onChange={(event) => setText(event.target.value)} placeholder="Optional remark" className="h-11 w-56 rounded-xl border border-border bg-card px-3 text-sm font-semibold text-foreground sm:h-9" data-testid="print-remark-input" />
      </label>
      <button type="button" className="erp-btn-primary !h-11 sm:!h-9" disabled={saving} onClick={save} data-testid="print-remark-save">{saving ? "Saving…" : "Save"}</button>
      <button type="button" className="erp-btn-secondary !h-11 sm:!h-9" disabled={saving} onClick={() => { setEditing(false); setError("") }}>Cancel</button>
      {error ? <span className="text-signal-rose-ink">{error}</span> : null}
    </span>
  )
}
