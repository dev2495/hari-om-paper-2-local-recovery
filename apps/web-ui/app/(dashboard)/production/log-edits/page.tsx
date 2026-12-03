"use client"

import Link from "next/link"
import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import {
  AlertTriangle,
  ArrowRight,
  Box,
  CheckCircle2,
  Clock3,
  ExternalLink,
  FileEdit,
  PackageCheck,
  RefreshCw,
  Scale,
  ShieldCheck,
  XCircle,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { PageHeader } from "@/components/workspace/page-header"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { cn } from "@/lib/utils"
import { describeApiError } from "@/lib/api-error"
import { jobCardEditsApi, useJobCardEditQueue, type JobCardEditRequestItem } from "@/lib/job-card-edits"
import { fmt, stageLabel, stampLabel, toneClass } from "@/components/production/card/model"

const ALLOWED_ROLES = ["Owner", "Admin", "PlantManager", "Production", "SupervisorEntry", "Operator"]
const STATUS_FILTERS = [
  { key: "PENDING_OWNER", label: "Pending Owner" },
  { key: "APPROVED", label: "Approved" },
  { key: "REJECTED", label: "Rejected" },
  { key: "ALL", label: "All History" },
] as const

export default function JobCardLogEditsPage() {
  return (
    <RoleGate allow={ALLOWED_ROLES}>
      <LogEditsQueueContent />
    </RoleGate>
  )
}

function LogEditsQueueContent() {
  const qc = useQueryClient()
  const [statusFilter, setStatusFilter] = useState<string>("PENDING_OWNER")
  const [decisionNotes, setDecisionNotes] = useState<Record<string, string>>({})
  const [busyId, setBusyId] = useState<string | null>(null)
  const [banner, setBanner] = useState<{ tone: "emerald" | "rose"; text: string } | null>(null)

  const queue = useJobCardEditQueue(statusFilter)
  const isOwner = Boolean(queue.data?.is_owner)
  const summary = queue.data?.summary || { PENDING_OWNER: 0, APPROVED: 0, REJECTED: 0, CANCELLED: 0 }
  const items: JobCardEditRequestItem[] = queue.data?.items || []

  const decide = async (req: JobCardEditRequestItem, action: "approve" | "reject") => {
    setBanner(null)
    const note = (decisionNotes[req.id] || "").trim()
    if (action === "reject" && note.length < 3) {
      setBanner({ tone: "rose", text: "Please enter a short rejection note (at least 3 characters) before rejecting." })
      return
    }
    setBusyId(req.id)
    try {
      if (action === "approve") {
        await jobCardEditsApi.approve(req.id, note || "Approved by Owner")
        setBanner({
          tone: "emerald",
          text: `Approved & applied edit on ${req.job_card_no || "Job Card"} — Theory, Packing, FG Boxes & WIP updated atomically.`,
        })
      } else {
        await jobCardEditsApi.reject(req.id, note)
        setBanner({ tone: "emerald", text: `Rejected edit request on ${req.job_card_no || "Job Card"} (zero log or stock changes).` })
      }
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["job-card-edit-queue"] }),
        qc.invalidateQueries({ queryKey: ["job-card-edit-eligibility", req.job_card_id] }),
      ])
    } catch (err) {
      setBanner({ tone: "rose", text: describeApiError(err, `Could not ${action} request`) })
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-5 pb-10">
      <PageHeader
        title="Job Card Log Edit Approvals"
        description="Owner-governed log corrections inside the 7-day save window or while a Month-End Stock Count is OPEN — with full Theory, Packing, FG Box & WIP reversal."
        actions={
          <Button variant="outline" size="sm" onClick={() => void queue.refetch()}>
            <RefreshCw className="h-4 w-4" /> Refresh
          </Button>
        }
      />

      {/* KPI Strip */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-signal-amber-line bg-card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Waiting for Owner</div>
          <div className="mt-1 text-[26px] font-bold tabular-nums text-signal-amber-ink">{summary.PENDING_OWNER}</div>
          <div className="text-[12px] text-muted-foreground">Pending impact review &amp; approval</div>
        </div>
        <div className="rounded-xl border border-signal-emerald-line bg-card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Approved &amp; Applied</div>
          <div className="mt-1 text-[26px] font-bold tabular-nums text-signal-emerald-ink">{summary.APPROVED}</div>
          <div className="text-[12px] text-muted-foreground">Synced across Theory, Packing, FG &amp; WIP</div>
        </div>
        <div className="rounded-xl border border-border bg-card p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Rejected</div>
          <div className="mt-1 text-[26px] font-bold tabular-nums">{summary.REJECTED}</div>
          <div className="text-[12px] text-muted-foreground">Zero mutation · rejection logged permanently</div>
        </div>
      </div>

      {banner ? (
        <div
          role="status"
          className={cn(
            "flex items-center justify-between gap-2 rounded-xl border px-4 py-3 text-[13px]",
            toneClass(banner.tone),
          )}
        >
          <span>{banner.text}</span>
          <button type="button" className="text-[12px] underline" onClick={() => setBanner(null)}>
            Dismiss
          </button>
        </div>
      ) : null}

      {/* Filter Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-4 py-2.5">
        <div className="flex flex-wrap gap-1.5">
          {STATUS_FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              onClick={() => setStatusFilter(f.key)}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-[12.5px] font-medium transition",
                statusFilter === f.key
                  ? "border-foreground bg-foreground text-background"
                  : "border-border bg-card hover:bg-muted",
              )}
            >
              {f.label}
              {f.key === "PENDING_OWNER" && summary.PENDING_OWNER > 0 ? (
                <span className={cn("rounded-full px-1.5 text-[11px] tabular-nums", statusFilter === f.key ? "bg-background/20" : "bg-signal-amber-soft text-signal-amber-ink")}>
                  {summary.PENDING_OWNER}
                </span>
              ) : null}
            </button>
          ))}
        </div>
        {!isOwner ? (
          <span className="text-[12px] text-muted-foreground">
            Read-only tracking view · only the <b>Owner</b> can approve or reject requests.
          </span>
        ) : (
          <span className={cn("inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11.5px] font-semibold", toneClass("emerald"))}>
            <ShieldCheck className="h-3.5 w-3.5" /> Owner Approval Mode Active
          </span>
        )}
      </div>

      {queue.isLoading ? <LoadingState label="Loading Job Card log edit requests…" /> : null}
      {queue.isError ? <ErrorState title="Could not load edit requests" message={describeApiError(queue.error)} onRetry={() => void queue.refetch()} /> : null}

      {queue.isSuccess && !items.length ? (
        <div className="rounded-xl border border-dashed border-border bg-card p-10 text-center space-y-1">
          <FileEdit className="mx-auto h-7 w-7 text-muted-foreground/60" />
          <p className="text-[14px] font-semibold">No {statusFilter === "PENDING_OWNER" ? "pending" : ""} Job Card edit requests</p>
          <p className="text-[12.5px] text-muted-foreground">
            Open any Job Card&apos;s Output Log to edit or request a correction within 7 days of saving or while a Month-End Stock Count is open.
          </p>
        </div>
      ) : null}

      <div className="space-y-4">
        {items.map((req) => {
          const preview = req.impact_preview
          const isPending = req.status === "PENDING_OWNER"
          const statusTone = req.status === "APPROVED" ? "emerald" : req.status === "REJECTED" ? "rose" : "amber"
          const patchByEntry = new Map<string, Record<string, any>>()
          for (const p of req.proposed_patches || []) patchByEntry.set(String(p.entry_id), p)

          return (
            <article key={req.id} className="overflow-hidden rounded-xl border border-border bg-card shadow-sm">
              {/* Card Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-muted/30 px-4 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/production/job-cards/${req.job_card_id}`}
                    className="inline-flex items-center gap-1 text-[15px] font-bold text-primary hover:underline"
                  >
                    {req.job_card_no || req.job_card_id.slice(0, 8)}
                    <ExternalLink className="h-3.5 w-3.5" />
                  </Link>
                  <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass(statusTone))}>
                    {req.status === "PENDING_OWNER" ? "Waiting for Owner" : req.status}
                  </span>
                  <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass(req.window_type === "OPEN_STOCK_COUNT" ? "amber" : "blue"))}>
                    {req.window_type === "OPEN_STOCK_COUNT"
                      ? `Month-End Count Open (${req.stock_count_no || req.stock_count_month || "Open"})`
                      : "Within 7-Day Window"}
                  </span>
                  {req.owner_direct ? (
                    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("violet"))}>
                      Owner Direct 1-Step
                    </span>
                  ) : null}
                  {req.stages.length > 1 ? (
                    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("violet"))}>
                      Bundled: {req.stages.map((s) => stageLabel(s)).join(" + ")}
                    </span>
                  ) : null}
                </div>
                <div className="text-[12px] text-muted-foreground">
                  Requested by <b>{req.requested_by_name || req.requested_by}</b> ({req.requested_by_role || "User"}) ·{" "}
                  {req.requested_at ? stampLabel(req.requested_at) : ""}
                </div>
              </div>

              <div className="space-y-4 p-4">
                {/* Reason */}
                <div className="rounded-lg border border-border bg-muted/20 px-3.5 py-2.5 text-[13px]">
                  <span className="font-semibold text-muted-foreground">Reason: </span>
                  <span>{req.reason_note}</span>
                </div>

                {/* Before -> After Entry Diff Table */}
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full text-[12.5px]">
                    <thead className="bg-[hsl(var(--surface-2))] text-[11px] uppercase text-muted-foreground">
                      <tr>
                        <th className="px-3 py-2 text-left">Stage &amp; Run</th>
                        <th className="px-3 py-2 text-right">Produced</th>
                        <th className="px-3 py-2 text-right">Good / Accepted</th>
                        <th className="px-3 py-2 text-right">Input</th>
                        <th className="px-3 py-2 text-left">Date · Shift</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {(req.before_snapshot || []).map((b) => {
                        const p = patchByEntry.get(String(b.entry_id)) || {}
                        const afterProd = p.produced ?? b.produced
                        const afterAcc = p.accepted ?? b.accepted
                        const afterInp = p.input_quantity ?? b.input_quantity
                        const afterDate = p.business_date ?? b.business_date
                        const afterShift = p.shift_code ?? b.shift_code
                        return (
                          <tr key={String(b.entry_id)}>
                            <td className="px-3 py-2 font-semibold">
                              {stageLabel(String(b.stage))} #{b.entry_no}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums">
                              {afterProd !== b.produced ? (
                                <>
                                  <span className="text-muted-foreground line-through">{fmt(b.produced)}</span>{" "}
                                  <ArrowRight className="inline h-3 w-3" /> <b className="text-primary">{fmt(afterProd)}</b>
                                </>
                              ) : (
                                fmt(b.produced)
                              )}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums">
                              {afterAcc !== b.accepted ? (
                                <>
                                  <span className="text-muted-foreground line-through">{fmt(b.accepted)}</span>{" "}
                                  <ArrowRight className="inline h-3 w-3" /> <b className="text-primary">{fmt(afterAcc)}</b>
                                </>
                              ) : (
                                <b>{fmt(b.accepted)}</b>
                              )}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums">
                              {afterInp !== b.input_quantity ? (
                                <>
                                  <span className="text-muted-foreground line-through">{fmt(b.input_quantity)}</span>{" "}
                                  <ArrowRight className="inline h-3 w-3" /> <b className="text-primary">{fmt(afterInp)}</b>
                                </>
                              ) : (
                                fmt(b.input_quantity)
                              )}
                            </td>
                            <td className="px-3 py-2 text-[12px] text-muted-foreground">
                              {afterDate || "—"} · {afterShift || "—"}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>

                {/* Impact Summary Grid */}
                {preview ? (
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                    <div className="rounded-lg border border-border bg-muted/20 p-3 text-[12.5px] space-y-1">
                      <div className="flex items-center gap-1.5 font-semibold text-muted-foreground">
                        <Box className="h-3.5 w-3.5" /> FG Boxes Impact
                      </div>
                      <div className="tabular-nums">
                        {fmt(preview.fg_boxes?.before_boxed_pcs)} → <b>{fmt(preview.fg_boxes?.after_boxed_pcs)} pcs</b>
                      </div>
                      {preview.fg_boxes?.voided_boxes?.length ? (
                        <div className="text-[11.5px] text-signal-rose-ink">
                          Voided: {preview.fg_boxes.voided_boxes.map((b) => b.box_code).join(", ")}
                        </div>
                      ) : null}
                      {preview.fg_boxes?.new_boxes?.length ? (
                        <div className="text-[11.5px] text-signal-emerald-ink">
                          Minted: {preview.fg_boxes.new_boxes.map((b) => `${b.box_code} (${b.qty})`).join(", ")}
                        </div>
                      ) : null}
                    </div>

                    <div className="rounded-lg border border-border bg-muted/20 p-3 text-[12.5px] space-y-1">
                      <div className="flex items-center gap-1.5 font-semibold text-muted-foreground">
                        <PackageCheck className="h-3.5 w-3.5" /> Theory &amp; Packing Δ
                      </div>
                      {(preview.theory_deltas || []).filter((t) => Math.abs(t.delta_qty) > 0.0001).length ? (
                        <ul className="space-y-0.5 text-[12px] tabular-nums">
                          {preview.theory_deltas
                            .filter((t) => Math.abs(t.delta_qty) > 0.0001)
                            .slice(0, 4)
                            .map((t) => (
                              <li key={t.item_code}>
                                {t.item_code}:{" "}
                                <b className={t.delta_qty < 0 ? "text-signal-emerald-ink" : "text-signal-amber-ink"}>
                                  {t.delta_qty > 0 ? "+" : ""}
                                  {t.delta_qty} {t.uom}
                                </b>
                              </li>
                            ))}
                        </ul>
                      ) : (
                        <div className="text-[12px] text-muted-foreground">No BOM theory change (WIP-only stage edit).</div>
                      )}
                    </div>

                    <div className="rounded-lg border border-border bg-muted/20 p-3 text-[12.5px] space-y-1">
                      <div className="flex items-center gap-1.5 font-semibold text-muted-foreground">
                        <Scale className="h-3.5 w-3.5" /> Floor WIP Δ
                      </div>
                      <div className="tabular-nums">
                        {fmt(preview.wip?.before?.total_wip_pcs)} → <b>{fmt(preview.wip?.after?.total_wip_pcs)} pcs</b>
                      </div>
                      <div className="text-[12px] text-muted-foreground tabular-nums">
                        Weight Δ: {Number(preview.wip?.delta_kg || 0) >= 0 ? "+" : ""}
                        {Number(preview.wip?.delta_kg || 0).toFixed(2)} kg
                      </div>
                    </div>
                  </div>
                ) : null}

                {/* Owner Action Row OR Decision Record */}
                {isPending ? (
                  isOwner ? (
                    <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                      <input
                        type="text"
                        value={decisionNotes[req.id] || ""}
                        onChange={(ev) => setDecisionNotes((prev) => ({ ...prev, [req.id]: ev.target.value }))}
                        placeholder="Owner decision note (optional for approve, required for reject)…"
                        className="h-9 min-w-[240px] flex-1 rounded-lg border border-border bg-background px-3 text-[13px]"
                      />
                      <Button
                        type="button"
                        size="sm"
                        disabled={busyId === req.id}
                        onClick={() => void decide(req, "approve")}
                      >
                        <CheckCircle2 className="h-4 w-4" />
                        {busyId === req.id ? "Applying…" : "Approve & Apply"}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="border-signal-rose-line text-signal-rose-ink hover:bg-signal-rose-soft"
                        disabled={busyId === req.id}
                        onClick={() => void decide(req, "reject")}
                      >
                        <XCircle className="h-4 w-4" /> Reject
                      </Button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5 border-t border-border pt-2.5 text-[12.5px] text-signal-amber-ink">
                      <Clock3 className="h-4 w-4" /> Waiting for Owner approval — no logs or stock have changed yet.
                    </div>
                  )
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-[12px] text-muted-foreground">
                    <span>
                      {req.status === "APPROVED" ? "Approved" : "Rejected"} by <b>{req.decided_by_name || req.decided_by}</b>{" "}
                      {req.decided_at ? `on ${stampLabel(req.decided_at)}` : ""}
                      {req.decision_note ? ` · "${req.decision_note}"` : ""}
                    </span>
                    {req.execution_result?.theory_refreshed ? (
                      <span className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold", toneClass("emerald"))}>
                        <CheckCircle2 className="h-3 w-3" /> Theory &amp; Inventory Reconciled
                      </span>
                    ) : null}
                  </div>
                )}
              </div>
            </article>
          )
        })}
      </div>
    </div>
  )
}
