"use client"

import { useEffect, useMemo, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import {
  AlertTriangle,
  ArrowRight,
  Box,
  CheckCircle2,
  Clock3,
  Eye,
  Layers,
  PackageCheck,
  Scale,
  ShieldCheck,
  Sparkles,
  Wrench,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"
import { describeApiError } from "@/lib/api-error"
import {
  jobCardEditsApi,
  type CardEditEligibilityResponse,
  type EntryEditEligibility,
  type EntryPatchPayload,
  type ImpactPreview,
} from "@/lib/job-card-edits"
import { cardKeys } from "./data"
import { fmt, runNo, stageLabel, toneClass } from "./model"

type DraftPatch = {
  entry_id: string
  stage: string
  entry_no: number
  expected_version: number
  produced: string
  accepted: string
  input_quantity: string
  cutting_loss_pcs: string
  business_date: string
  shift_code: string
  operator_name: string
  remarks: string
}

const toDraft = (e: any): DraftPatch => ({
  entry_id: String(e.id),
  stage: String(e.stage || ""),
  entry_no: Number(e.entry_no || 0),
  expected_version: Number(e.row_version || 1),
  produced: String(e.produced ?? 0),
  accepted: String(e.accepted ?? 0),
  input_quantity: String(e.input_quantity ?? 0),
  cutting_loss_pcs: String(e.cutting_loss_pcs ?? 0),
  business_date: String(e.business_date || "").slice(0, 10),
  shift_code: String(e.shift_code || "SHIFT_A"),
  operator_name: String(e.operator_name || ""),
  remarks: String(e.details?.remarks || ""),
})

function buildChangedPatches(selectedIds: string[], drafts: Record<string, DraftPatch>, entryMap: Map<string, any>): EntryPatchPayload[] {
  const out: EntryPatchPayload[] = []
  for (const eid of selectedIds) {
    const d = drafts[eid]
    const orig = entryMap.get(eid)
    if (!d || !orig) continue
    const patch: EntryPatchPayload = {
      entry_id: eid,
      expected_version: Number(orig.row_version || d.expected_version),
    }
    let changed = false
    const prod = Math.max(0, Math.round(Number(d.produced || 0)))
    const acc = Math.max(0, Math.round(Number(d.accepted || 0)))
    const inp = Math.max(0, Math.round(Number(d.input_quantity || 0)))
    const cut = Math.max(0, Math.round(Number(d.cutting_loss_pcs || 0)))

    if (prod !== Number(orig.produced || 0)) {
      patch.produced = prod
      changed = true
    }
    if (acc !== Number(orig.accepted || 0)) {
      patch.accepted = acc
      changed = true
    }
    if (inp !== Number(orig.input_quantity || 0)) {
      patch.input_quantity = inp
      changed = true
    }
    if (cut !== Number(orig.cutting_loss_pcs || 0)) {
      patch.cutting_loss_pcs = cut
      changed = true
    }
    if (d.business_date && d.business_date !== String(orig.business_date || "").slice(0, 10)) {
      patch.business_date = d.business_date
      changed = true
    }
    if (d.shift_code && d.shift_code !== String(orig.shift_code || "")) {
      patch.shift_code = d.shift_code
      changed = true
    }
    if (d.operator_name.trim() !== String(orig.operator_name || "").trim()) {
      patch.operator_name = d.operator_name.trim()
      changed = true
    }
    if (d.remarks.trim() !== String(orig.details?.remarks || "").trim()) {
      patch.remarks = d.remarks.trim()
      changed = true
    }
    if (changed) out.push(patch)
  }
  return out
}

export function LogEditRequestModal({
  open,
  onOpenChange,
  card,
  entries,
  eligibility,
  initialEntry,
  onSuccess,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  card: any
  entries: any[]
  eligibility: CardEditEligibilityResponse | undefined
  initialEntry: any | null
  onSuccess?: (message: string) => void
}) {
  const qc = useQueryClient()
  const plantId = card?.plant_id ? String(card.plant_id) : undefined
  const isOwner = Boolean(eligibility?.is_owner)

  const eligById = useMemo(() => {
    const m = new Map<string, EntryEditEligibility>()
    for (const row of eligibility?.entries || []) m.set(row.entry_id, row)
    return m
  }, [eligibility])

  const eligibleEntries = useMemo(
    () =>
      entries
        .filter((e) => e.status === "SUBMITTED" && e.kind !== "QC_ONLY" && eligById.get(String(e.id))?.eligible)
        .sort((a, b) => {
          const order: Record<string, number> = { WINDER: 1, OVEN: 2, PROCESS: 3 }
          return (order[a.stage] || 9) - (order[b.stage] || 9) || Number(a.entry_no) - Number(b.entry_no)
        }),
    [entries, eligById],
  )

  const entryMap = useMemo(() => {
    const m = new Map<string, any>()
    for (const e of eligibleEntries) m.set(String(e.id), e)
    return m
  }, [eligibleEntries])

  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [drafts, setDrafts] = useState<Record<string, DraftPatch>>({})
  const [reasonNote, setReasonNote] = useState("")
  const [applyDirectly, setApplyDirectly] = useState(true)
  const [preview, setPreview] = useState<ImpactPreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState("")

  useEffect(() => {
    if (!open) return
    const initDrafts: Record<string, DraftPatch> = {}
    for (const e of eligibleEntries) initDrafts[String(e.id)] = toDraft(e)
    setDrafts(initDrafts)
    if (initialEntry && eligById.get(String(initialEntry.id))?.eligible) {
      setSelectedIds([String(initialEntry.id)])
    } else if (eligibleEntries.length) {
      setSelectedIds([String(eligibleEntries[0].id)])
    } else {
      setSelectedIds([])
    }
    setReasonNote("")
    setPreview(null)
    setError("")
    setApplyDirectly(isOwner)
  }, [open, initialEntry, eligibleEntries, eligById, isOwner])

  const toggleEntry = (id: string) => {
    setPreview(null)
    setError("")
    setSelectedIds((prev) => (prev.includes(id) ? (prev.length > 1 ? prev.filter((x) => x !== id) : prev) : [...prev, id]))
  }

  const updateDraft = (id: string, field: keyof DraftPatch, value: string) => {
    setPreview(null)
    setError("")
    setDrafts((prev) => ({
      ...prev,
      [id]: { ...prev[id], [field]: value },
    }))
  }

  const changedPatches = useMemo(
    () => buildChangedPatches(selectedIds, drafts, entryMap),
    [selectedIds, drafts, entryMap],
  )

  const runPreview = async () => {
    setError("")
    if (!changedPatches.length) {
      setError("Change at least one number or field before running Impact Preview.")
      return
    }
    setPreviewLoading(true)
    try {
      const res = await jobCardEditsApi.preview(String(card.id), changedPatches, plantId)
      setPreview(res.data.impact_preview)
    } catch (err) {
      setPreview(null)
      setError(describeApiError(err, "Could not preview this edit"))
    } finally {
      setPreviewLoading(false)
    }
  }

  const submitEdit = async () => {
    setError("")
    if (!changedPatches.length) {
      setError("Modify at least one field before submitting.")
      return
    }
    if (reasonNote.trim().length < 3) {
      setError("Please explain why this Job Card log is being corrected (at least 3 characters).")
      return
    }
    setSubmitting(true)
    try {
      const res = await jobCardEditsApi.create(
        String(card.id),
        {
          patches: changedPatches,
          reason_code: "ENTRY_CORRECTION",
          reason_label: changedPatches.length > 1 ? "Bundled multi-stage log edit" : "Job card log edit",
          reason_note: reasonNote.trim(),
          apply_immediately: isOwner && applyDirectly,
        },
        plantId,
      )
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["job-card-edit-eligibility", String(card.id)] }),
        qc.invalidateQueries({ queryKey: ["job-card-edit-queue"] }),
        qc.invalidateQueries({ queryKey: cardKeys.flow(String(card.id)) }),
        qc.invalidateQueries({ queryKey: cardKeys.card(String(card.id)) }),
        qc.invalidateQueries({ queryKey: cardKeys.history(String(card.id)) }),
        qc.invalidateQueries({ queryKey: ["continuous-entries", String(card.id)] }),
      ])
      onOpenChange(false)
      onSuccess?.(
        res.data.applied
          ? "Job Card log updated & all Theory, Packing, FG Box & WIP figures synced."
          : "Edit request submitted to the Owner Approval Queue.",
      )
    } catch (err) {
      setError(describeApiError(err, "Could not submit log edit"))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[92dvh] w-full max-w-4xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-border bg-primary/[.04] px-5 py-4">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle className="text-[17px] font-semibold">
              {isOwner ? "Edit Submitted Job Card Log" : "Request Job Card Log Edit"} · {card?.job_card_no}
            </DialogTitle>
            {isOwner ? (
              <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("emerald"))}>
                <ShieldCheck className="h-3 w-3" /> Owner · 1-Step Preview &amp; Apply
              </span>
            ) : (
              <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("amber"))}>
                <Clock3 className="h-3 w-3" /> Requires Owner Approval
              </span>
            )}
          </div>
          <DialogDescription className="text-[12.5px]">
            Editable only inside the 7-day save window or while a Month-End Stock Count for that month is OPEN. Select multiple runs to bundle Winder → Oven → Process fixes into one atomic approval.
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {error ? (
            <div role="alert" className="flex items-start gap-2 rounded-xl border border-signal-rose-line bg-signal-rose-soft px-3.5 py-2.5 text-[13px] text-signal-rose-ink">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          ) : null}

          {!eligibleEntries.length ? (
            <div className="rounded-xl border border-dashed border-border p-6 text-center text-[13px] text-muted-foreground">
              No submitted runs on this card are inside an active edit window right now.
            </div>
          ) : (
            <>
              {/* Step 1: Select 1 or multiple runs (Bundled Multi-Stage Support) */}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="flex items-center gap-1.5 text-[13px] font-semibold">
                    <Layers className="h-4 w-4 text-primary" />
                    1. Runs included in this edit ({selectedIds.length} selected)
                  </h4>
                  <span className="text-[12px] text-muted-foreground">Click chips to bundle multiple stages together</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {eligibleEntries.map((e) => {
                    const eid = String(e.id)
                    const active = selectedIds.includes(eid)
                    const el = eligById.get(eid)
                    return (
                      <button
                        key={eid}
                        type="button"
                        onClick={() => toggleEntry(eid)}
                        className={cn(
                          "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition",
                          active
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-card hover:bg-muted",
                        )}
                      >
                        <span>{runNo(e)}</span>
                        <span className="opacity-80">· {fmt(e.accepted)} good</span>
                        {el?.window_type === "OPEN_STOCK_COUNT" ? (
                          <span className={cn("rounded px-1 text-[10.5px]", active ? "bg-background/20" : "bg-signal-amber-soft text-signal-amber-ink")}>
                            Count Open
                          </span>
                        ) : (
                          <span className={cn("rounded px-1 text-[10.5px]", active ? "bg-background/20" : "bg-signal-emerald-soft text-signal-emerald-ink")}>
                            {el?.days_remaining}d left
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Step 2: Editable Form Cards per Selected Run */}
              <div className="space-y-3">
                {selectedIds.map((eid) => {
                  const d = drafts[eid]
                  const orig = entryMap.get(eid)
                  const el = eligById.get(eid)
                  if (!d || !orig) return null
                  const prodNum = Math.max(0, Math.round(Number(d.produced || 0)))
                  const accNum = Math.max(0, Math.round(Number(d.accepted || 0)))
                  const rejNum = prodNum - accNum
                  const unit = orig.stage === "PROCESS" ? "pcs" : "bamboo"
                  const inputUnit = orig.stage === "PROCESS" ? "bamboo" : "bamboo"
                  return (
                    <div key={eid} className="rounded-xl border border-border bg-card p-3.5 space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[13.5px]">
                            {stageLabel(orig.stage)} · {runNo(orig)}
                          </span>
                          <span className="text-[12px] text-muted-foreground">v{orig.row_version}</span>
                          {el?.window_type === "OPEN_STOCK_COUNT" ? (
                            <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("amber"))}>
                              Month-End Count Open ({el.stock_count?.count_no || el.stock_count?.month})
                            </span>
                          ) : (
                            <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("emerald"))}>
                              7-Day Window · {el?.days_remaining}d remaining
                            </span>
                          )}
                        </div>
                        <span className="text-[12px] text-muted-foreground tabular-nums">
                          Current: {fmt(orig.produced)} made · <b>{fmt(orig.accepted)} good</b> · {fmt(orig.rejected)} rej
                        </span>
                      </div>

                      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        <label className="space-y-1 text-[12px]">
                          <span className="font-medium text-muted-foreground">Produced ({unit})</span>
                          <input
                            type="number"
                            min={0}
                            value={d.produced}
                            onChange={(ev) => updateDraft(eid, "produced", ev.target.value)}
                            className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px] tabular-nums"
                          />
                        </label>
                        <label className="space-y-1 text-[12px]">
                          <span className="font-medium text-muted-foreground">Good / Accepted ({unit})</span>
                          <input
                            type="number"
                            min={0}
                            value={d.accepted}
                            onChange={(ev) => updateDraft(eid, "accepted", ev.target.value)}
                            className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px] font-semibold tabular-nums"
                          />
                        </label>
                        <div className="space-y-1 text-[12px]">
                          <span className="font-medium text-muted-foreground">Rejected (auto)</span>
                          <div className={cn("flex h-9 items-center rounded-lg border px-2.5 text-[13px] tabular-nums", rejNum < 0 ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink font-semibold" : "border-border bg-muted/50")}>
                            {rejNum < 0 ? "Accepted > Produced!" : `${fmt(rejNum)} ${unit}`}
                          </div>
                        </div>
                        {orig.stage !== "WINDER" ? (
                          <label className="space-y-1 text-[12px]">
                            <span className="font-medium text-muted-foreground">Input ({inputUnit})</span>
                            <input
                              type="number"
                              min={0}
                              value={d.input_quantity}
                              onChange={(ev) => updateDraft(eid, "input_quantity", ev.target.value)}
                              className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px] tabular-nums"
                            />
                          </label>
                        ) : (
                          <label className="space-y-1 text-[12px]">
                            <span className="font-medium text-muted-foreground">Shift Date</span>
                            <input
                              type="date"
                              value={d.business_date}
                              onChange={(ev) => updateDraft(eid, "business_date", ev.target.value)}
                              className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px]"
                            />
                          </label>
                        )}
                      </div>

                      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        {orig.stage !== "WINDER" ? (
                          <label className="space-y-1 text-[12px]">
                            <span className="font-medium text-muted-foreground">Shift Date</span>
                            <input
                              type="date"
                              value={d.business_date}
                              onChange={(ev) => updateDraft(eid, "business_date", ev.target.value)}
                              className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px]"
                            />
                          </label>
                        ) : null}
                        <label className="space-y-1 text-[12px]">
                          <span className="font-medium text-muted-foreground">Shift</span>
                          <select
                            value={d.shift_code}
                            onChange={(ev) => updateDraft(eid, "shift_code", ev.target.value)}
                            className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px]"
                          >
                            <option value="SHIFT_A">Shift A (08–20)</option>
                            <option value="SHIFT_B">Shift B (20–08)</option>
                          </select>
                        </label>
                        {orig.stage === "PROCESS" ? (
                          <label className="space-y-1 text-[12px]">
                            <span className="font-medium text-muted-foreground">Cutting Loss (pcs)</span>
                            <input
                              type="number"
                              min={0}
                              value={d.cutting_loss_pcs}
                              onChange={(ev) => updateDraft(eid, "cutting_loss_pcs", ev.target.value)}
                              className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px] tabular-nums"
                            />
                          </label>
                        ) : null}
                        <label className="space-y-1 text-[12px] sm:col-span-2">
                          <span className="font-medium text-muted-foreground">Run Remarks</span>
                          <input
                            type="text"
                            value={d.remarks}
                            placeholder="Optional run note"
                            onChange={(ev) => updateDraft(eid, "remarks", ev.target.value)}
                            className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-[13px]"
                          />
                        </label>
                      </div>
                    </div>
                  )
                })}
              </div>

              {/* Reason + Preview Trigger */}
              <div className="rounded-xl border border-border bg-muted/30 p-3.5 space-y-3">
                <label className="block space-y-1 text-[12.5px]">
                  <span className="font-semibold">Correction reason (mandatory for audit trail)</span>
                  <textarea
                    rows={2}
                    value={reasonNote}
                    onChange={(ev) => setReasonNote(ev.target.value)}
                    placeholder="e.g., Operator typed 5,500 pcs instead of 5,000 pcs on Shift A sheet — verified against physical count and job card copy."
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-[13px]"
                  />
                </label>

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={previewLoading || !changedPatches.length}
                    onClick={() => void runPreview()}
                  >
                    <Eye className="h-4 w-4" />
                    {previewLoading ? "Calculating Impact…" : "Preview Live Impact (Boxes · Packing · Theory · WIP)"}
                  </Button>
                  {isOwner ? (
                    <label className="flex items-center gap-2 text-[12.5px]">
                      <input
                        type="checkbox"
                        checked={applyDirectly}
                        onChange={(ev) => setApplyDirectly(ev.target.checked)}
                      />
                      <span>Apply immediately as Owner (1-step)</span>
                    </label>
                  ) : null}
                </div>
              </div>

              {/* Step 3: Live Impact Preview Card */}
              {preview ? (
                <div className="rounded-xl border border-primary/30 bg-primary/[.03] p-4 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="flex items-center gap-1.5 text-[14px] font-semibold">
                      <Sparkles className="h-4 w-4 text-primary" /> Live Reversal &amp; Re-Application Impact Preview
                    </h4>
                    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass(preview.window_type === "OPEN_STOCK_COUNT" ? "amber" : "emerald"))}>
                      {preview.window_type === "OPEN_STOCK_COUNT"
                        ? `Month-End Count Open (${preview.stock_count?.count_no || preview.stock_count?.month})`
                        : "Within 7-Day Window"}
                    </span>
                  </div>

                  {/* FG Boxes & WIP Strip */}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="rounded-lg border border-border bg-card p-3 space-y-1.5">
                      <div className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
                        <Box className="h-3.5 w-3.5" /> FG Boxes &amp; Stock Impact
                      </div>
                      <div className="text-[13px] tabular-nums">
                        Packed FG: <b>{fmt(preview.fg_boxes.before_boxed_pcs)}</b> <ArrowRight className="inline h-3.5 w-3.5" />{" "}
                        <b className="text-primary">{fmt(preview.fg_boxes.after_boxed_pcs)} pcs</b>{" "}
                        <span className="text-[12px] text-muted-foreground">
                          ({preview.fg_boxes.net_fg_pcs_delta >= 0 ? "+" : ""}
                          {fmt(preview.fg_boxes.net_fg_pcs_delta)} pcs)
                        </span>
                      </div>
                      {preview.fg_boxes.voided_boxes.length ? (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {preview.fg_boxes.voided_boxes.map((b) => (
                            <span key={b.id} className={cn("rounded border px-1.5 py-0.5 text-[11px] font-semibold", toneClass("rose"))}>
                              VOID {b.box_code} ({fmt(b.qty)} pcs)
                            </span>
                          ))}
                        </div>
                      ) : null}
                      {preview.fg_boxes.new_boxes.length ? (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {preview.fg_boxes.new_boxes.map((b) => (
                            <span key={b.seq_no} className={cn("rounded border px-1.5 py-0.5 text-[11px] font-semibold", toneClass("emerald"))}>
                              NEW {b.box_code} ({fmt(b.qty)} pcs{b.is_part ? " part" : ""})
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>

                    <div className="rounded-lg border border-border bg-card p-3 space-y-1.5">
                      <div className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
                        <Scale className="h-3.5 w-3.5" /> Floor WIP &amp; Tool Usage Impact
                      </div>
                      <div className="text-[13px] tabular-nums">
                        Stuck WIP: <b>{fmt(preview.wip.before.total_wip_pcs)}</b> <ArrowRight className="inline h-3.5 w-3.5" />{" "}
                        <b>{fmt(preview.wip.after.total_wip_pcs)} pcs</b> ({preview.wip.delta_kg >= 0 ? "+" : ""}
                        {preview.wip.delta_kg.toFixed(2)} kg)
                      </div>
                      {preview.tool_usage_stages.length ? (
                        <div className="flex items-center gap-1 text-[12px] text-muted-foreground">
                          <Wrench className="h-3.5 w-3.5" /> Tool usage re-posts for: <b>{preview.tool_usage_stages.join(", ")}</b>
                        </div>
                      ) : (
                        <div className="text-[12px] text-muted-foreground">No closed-stage tool usage changes.</div>
                      )}
                    </div>
                  </div>

                  {/* Packing Auto-Consumption Reversal/Consume Table */}
                  {preview.packing_stock_deltas.length ? (
                    <div className="rounded-lg border border-border bg-card p-3 space-y-2">
                      <div className="flex items-center gap-1.5 text-[12px] font-semibold text-muted-foreground">
                        <PackageCheck className="h-3.5 w-3.5" /> Auto-Consumed Packing Stock Adjustments (Original Box Date)
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-[12.5px]">
                          <thead>
                            <tr className="border-b border-border text-left text-[11px] uppercase text-muted-foreground">
                              <th className="py-1.5 pr-3">Packing Item</th>
                              <th className="py-1.5 pr-3 text-right">Restored (Voided Boxes)</th>
                              <th className="py-1.5 pr-3 text-right">Consumed (New Boxes)</th>
                              <th className="py-1.5 text-right">Net Store Stock Δ</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border">
                            {preview.packing_stock_deltas.map((row) => (
                              <tr key={row.item_code}>
                                <td className="py-1.5 pr-3 font-medium">
                                  {row.item_code} <span className="text-muted-foreground">({row.kind})</span>
                                </td>
                                <td className="py-1.5 pr-3 text-right tabular-nums text-signal-emerald-ink">
                                  +{row.reversed_from_voided_boxes} {row.uom}
                                </td>
                                <td className="py-1.5 pr-3 text-right tabular-nums text-signal-rose-ink">
                                  −{row.consumed_by_new_boxes} {row.uom}
                                </td>
                                <td className="py-1.5 text-right font-semibold tabular-nums">
                                  {row.net_store_stock_delta >= 0 ? "+" : ""}
                                  {row.net_store_stock_delta} {row.uom}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : null}

                  {/* BOM Theory Delta Table */}
                  {preview.theory_deltas.length ? (
                    <div className="rounded-lg border border-border bg-card p-3 space-y-2">
                      <div className="text-[12px] font-semibold text-muted-foreground">
                        Monthly BOM Theory Recalculation (Paper · Adhesive · Parchment · Packing)
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-[12.5px]">
                          <thead>
                            <tr className="border-b border-border text-left text-[11px] uppercase text-muted-foreground">
                              <th className="py-1.5 pr-3">Material</th>
                              <th className="py-1.5 pr-3 text-right">Before</th>
                              <th className="py-1.5 pr-3 text-right">After</th>
                              <th className="py-1.5 text-right">Theory Δ</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border">
                            {preview.theory_deltas.map((row) => (
                              <tr key={row.item_code}>
                                <td className="py-1.5 pr-3">
                                  <span className="font-medium">{row.item_name}</span>{" "}
                                  <span className="text-[11px] text-muted-foreground">{row.item_code}</span>
                                </td>
                                <td className="py-1.5 pr-3 text-right tabular-nums">
                                  {row.before_qty} {row.uom}
                                </td>
                                <td className="py-1.5 pr-3 text-right tabular-nums font-medium">
                                  {row.after_qty} {row.uom}
                                </td>
                                <td className={cn("py-1.5 text-right font-semibold tabular-nums", row.delta_qty > 0 ? "text-signal-amber-ink" : row.delta_qty < 0 ? "text-signal-emerald-ink" : "text-muted-foreground")}>
                                  {row.delta_qty > 0 ? "+" : ""}
                                  {row.delta_qty} {row.uom}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ) : null}

                  {/* Warnings */}
                  <ul className="space-y-1 text-[12px] text-muted-foreground">
                    {preview.warnings.map((w, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-signal-amber-ink" />
                        <span>{w}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-card px-5 py-3">
          <span className="text-[12px] text-muted-foreground">
            {changedPatches.length ? `${changedPatches.length} run${changedPatches.length === 1 ? "" : "s"} modified` : "No changes yet"}
          </span>
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              disabled={submitting || !changedPatches.length || reasonNote.trim().length < 3}
              onClick={() => void submitEdit()}
            >
              <CheckCircle2 className="h-4 w-4" />
              {submitting
                ? "Processing…"
                : isOwner && applyDirectly
                  ? "Approve & Apply Now"
                  : "Submit for Owner Approval"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
