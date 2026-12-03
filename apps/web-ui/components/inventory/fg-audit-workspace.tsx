"use client"

import { useEffect, useMemo, useRef, useState } from "react"
import Link from "next/link"
import {
  AlertTriangle,
  ArrowLeft,
  BadgeCheck,
  BookOpenText,
  Box,
  CheckCircle2,
  ClipboardCheck,
  Download,
  History,
  Layers,
  Loader2,
  Plus,
  QrCode,
  RefreshCw,
  ScanLine,
  Search,
  ShieldCheck,
  Wrench,
  XCircle,
} from "lucide-react"

import { useAuth } from "@/context/AuthContext"
import {
  fgAuditApi,
  type FgAuditDetail,
  type FgAuditExpectedRow,
  type FgAuditLedgerRow,
  type FgAuditScanRow,
  type FgAuditSessionSummary,
} from "@/lib/api"
import { businessDate } from "@/lib/business-date"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

type WorkspaceTab = "audit" | "ledger"
type BoxFilter = "ALL" | "MISSING" | "VERIFIED" | "RECONCILED" | "EXCEPTIONS"

const fmtInt = (n: number) => Number(n || 0).toLocaleString("en-IN")
const fmtKg = (n: number) => `${Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kg`
const fmtTime = (iso?: string | null) =>
  iso
    ? new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })
    : "—"

const ENTRY_TYPE_BADGE: Record<string, { label: string; cls: string }> = {
  AUDIT_STARTED: { label: "Audit Started", cls: "bg-slate-100 text-slate-800 border-slate-200" },
  MISSING_RECONCILED: { label: "Missing Reconciled", cls: "bg-amber-100 text-amber-900 border-amber-200" },
  EXCEPTION_RECONCILED: { label: "Exception Reconciled", cls: "bg-violet-100 text-violet-900 border-violet-200" },
  AUDIT_SIGNED_OFF: { label: "Audit Signed Off", cls: "bg-emerald-100 text-emerald-900 border-emerald-200" },
}

const SCAN_RESULT_META: Record<string, { label: string; tone: string }> = {
  VERIFIED: { label: "Verified", tone: "border-emerald-300 bg-emerald-50 text-emerald-900" },
  DUPLICATE: { label: "Already Verified", tone: "border-sky-300 bg-sky-50 text-sky-900" },
  DISPATCHED_ON_FLOOR: { label: "Dispatched on Floor", tone: "border-amber-300 bg-amber-50 text-amber-950" },
  VOID_ON_FLOOR: { label: "Void Box on Floor", tone: "border-rose-300 bg-rose-50 text-rose-900" },
  RETAINED_ON_FLOOR: { label: "Retained Surplus", tone: "border-violet-300 bg-violet-50 text-violet-900" },
  UNKNOWN: { label: "Unknown QR Code", tone: "border-rose-300 bg-rose-50 text-rose-900" },
}

function exportLedgerCsv(rows: FgAuditLedgerRow[]) {
  const headers = [
    "Timestamp",
    "Audit No",
    "Month",
    "Entry Type",
    "Box Code",
    "Job Card",
    "Customer",
    "Action",
    "Box Delta",
    "Pcs Delta",
    "Weight Delta (kg)",
    "Reason / Note",
    "Actor",
  ]
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`
  const csv = [
    headers.map(esc).join(","),
    ...rows.map((r) =>
      [
        r.occurred_at || "",
        r.audit_no,
        r.audit_month,
        r.entry_type,
        r.box_code || "",
        r.job_card_no || "",
        r.customer_name || "",
        r.reconcile_label || r.reconcile_action || "",
        r.delta_boxes,
        r.delta_pcs,
        r.delta_weight_kg,
        r.reason_note || "",
        r.actor || "",
      ]
        .map(esc)
        .join(","),
    ),
  ].join("\n")
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" })
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = `fg-audit-ledger-${businessDate()}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

export function FgAuditWorkspace({
  origin = "dispatch",
}: {
  origin?: "dispatch" | "stores"
}) {
  const { activePlant, user, activeRole } = useAuth()
  const plantId = activePlant && activePlant !== "ALL" ? activePlant : undefined
  const [notice, setNotice] = useState<{ tone: "ok" | "warn" | "err"; text: string } | null>(null)
  const toast = {
    success: (text: string) => setNotice({ tone: "ok", text }),
    info: (text: string) => setNotice({ tone: "warn", text }),
    warning: (text: string) => setNotice({ tone: "warn", text }),
    error: (text: string) => setNotice({ tone: "err", text }),
  }
  const viewerRoles = useMemo(
    () => new Set([user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[]),
    [user, activeRole],
  )
  const canWrite = ["Owner", "Admin", "PlantManager", "Dispatch", "Store"].some((r) => viewerRoles.has(r))
  const canSignOff = ["Owner", "Admin", "PlantManager", "Dispatch"].some((r) => viewerRoles.has(r))

  const [tab, setTab] = useState<WorkspaceTab>("audit")
  const [loading, setLoading] = useState(true)
  const [sessions, setSessions] = useState<FgAuditSessionSummary[]>([])
  const [livePacked, setLivePacked] = useState({ boxes: 0, pcs: 0 })
  const [activeId, setActiveId] = useState<string | null>(null)
  const [detail, setDetail] = useState<FgAuditDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  // Start audit state
  const [startMonth, setStartMonth] = useState(() => businessDate().slice(0, 7))
  const [startNotes, setStartNotes] = useState("")
  const [starting, setStarting] = useState(false)
  const [startDialogOpen, setStartDialogOpen] = useState(false)

  // Scanner state
  const [scanInput, setScanInput] = useState("")
  const [scanning, setScanning] = useState(false)
  const [lastScanBanner, setLastScanBanner] = useState<{ result: string; message: string; code: string } | null>(null)
  const scanRef = useRef<HTMLInputElement>(null)

  // Filter & view state
  const [boxFilter, setBoxFilter] = useState<BoxFilter>("ALL")
  const [boxSearch, setBoxSearch] = useState("")
  const [groupByCard, setGroupByCard] = useState(false)

  // Reconcile dialog state
  const [reconcileTarget, setReconcileTarget] = useState<
    | { kind: "MISSING_BOX"; row: FgAuditExpectedRow }
    | { kind: "EXCEPTION_SCAN"; scan: FgAuditScanRow }
    | null
  >(null)
  const [recAction, setRecAction] = useState("")
  const [recNote, setRecNote] = useState("")
  const [reconciling, setReconciling] = useState(false)

  // Sign-off dialog state
  const [signOffOpen, setSignOffOpen] = useState(false)
  const [signOffNote, setSignOffNote] = useState("")
  const [signingOff, setSigningOff] = useState(false)

  // Ledger state
  const [ledgerLoading, setLedgerLoading] = useState(false)
  const [ledgerRows, setLedgerRows] = useState<FgAuditLedgerRow[]>([])
  const [ledgerSummary, setLedgerSummary] = useState({
    total_entries: 0,
    audits_signed_off: 0,
    reconciled_boxes: 0,
    net_delta_boxes: 0,
    net_delta_pcs: 0,
    net_delta_weight_kg: 0,
  })
  const [ledgerMonth, setLedgerMonth] = useState("")
  const [ledgerType, setLedgerType] = useState("ALL")
  const [ledgerSearch, setLedgerSearch] = useState("")

  const loadList = async (selectId?: string) => {
    if (!plantId) return
    setLoading(true)
    try {
      const res = await fgAuditApi.listAudits(plantId)
      setSessions(res.data.sessions || [])
      setLivePacked({ boxes: res.data.live_packed_boxes || 0, pcs: res.data.live_packed_pcs || 0 })
      const nextId =
        selectId ||
        res.data.open_session?.id ||
        (res.data.sessions?.[0]?.id ?? null)
      setActiveId(nextId)
      if (nextId) {
        await loadDetail(nextId)
      } else {
        setDetail(null)
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not load FG audits")
    } finally {
      setLoading(false)
    }
  }

  const loadDetail = async (id: string) => {
    if (!plantId) return
    setDetailLoading(true)
    try {
      const res = await fgAuditApi.getAudit(id, plantId)
      setDetail(res.data)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not open FG audit session")
    } finally {
      setDetailLoading(false)
    }
  }

  const loadLedger = async () => {
    if (!plantId) return
    setLedgerLoading(true)
    try {
      const res = await fgAuditApi.listLedger(
        {
          month: ledgerMonth || undefined,
          entry_type: ledgerType !== "ALL" ? ledgerType : undefined,
          q: ledgerSearch.trim() || undefined,
        },
        plantId,
      )
      setLedgerRows(res.data.items || [])
      setLedgerSummary(res.data.summary)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not load FG audit ledger")
    } finally {
      setLedgerLoading(false)
    }
  }

  useEffect(() => {
    void loadList()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plantId])

  useEffect(() => {
    if (tab === "ledger") {
      void loadLedger()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, plantId, ledgerMonth, ledgerType])

  const handleStartAudit = async () => {
    if (!plantId) return
    setStarting(true)
    try {
      const res = await fgAuditApi.startAudit({ audit_month: startMonth, notes: startNotes || undefined }, plantId)
      setStartDialogOpen(false)
      setStartNotes("")
      setDetail(res.data)
      setActiveId(res.data.id)
      toast.success(`Started FG Audit ${res.data.audit_no} (${res.data.expected_boxes} packed boxes)`)
      await loadList(res.data.id)
      setTimeout(() => scanRef.current?.focus(), 120)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not start FG audit")
    } finally {
      setStarting(false)
    }
  }

  const handleScan = async (e: React.FormEvent) => {
    e.preventDefault()
    const raw = scanInput.trim()
    if (!raw || !detail || detail.status !== "OPEN") return
    setScanning(true)
    try {
      const res = await fgAuditApi.scanBox(detail.id, raw, plantId)
      setDetail(res.data.session)
      setLastScanBanner({
        result: res.data.result,
        message: res.data.message,
        code: res.data.box_code,
      })
      setScanInput("")
      if (res.data.result === "VERIFIED") {
        toast.success(res.data.message)
      } else if (res.data.result === "DUPLICATE") {
        toast.info(res.data.message)
      } else {
        toast.warning(res.data.message)
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Scan failed")
    } finally {
      setScanning(false)
      setTimeout(() => scanRef.current?.focus(), 50)
    }
  }

  const openReconcile = (
    target: { kind: "MISSING_BOX"; row: FgAuditExpectedRow } | { kind: "EXCEPTION_SCAN"; scan: FgAuditScanRow },
  ) => {
    setReconcileTarget(target)
    const actions =
      target.kind === "MISSING_BOX"
        ? detail?.reconcile_actions?.missing || []
        : detail?.reconcile_actions?.exception || []
    setRecAction(actions[0]?.code || "")
    setRecNote("")
  }

  const submitReconcile = async () => {
    if (!detail || !reconcileTarget || !recAction || recNote.trim().length < 3) return
    setReconciling(true)
    try {
      const payload =
        reconcileTarget.kind === "MISSING_BOX"
          ? {
              target_type: "MISSING_BOX" as const,
              box_code: reconcileTarget.row.box_code,
              action: recAction,
              note: recNote.trim(),
            }
          : {
              target_type: "EXCEPTION_SCAN" as const,
              scan_id: reconcileTarget.scan.id,
              box_code: reconcileTarget.scan.box_code,
              action: recAction,
              note: recNote.trim(),
            }
      const res = await fgAuditApi.reconcileItem(detail.id, payload, plantId)
      setDetail(res.data)
      setReconcileTarget(null)
      toast.success("Reconciled and recorded in the FG Audit Ledger")
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not reconcile box")
    } finally {
      setReconciling(false)
    }
  }

  const submitSignOff = async () => {
    if (!detail) return
    setSigningOff(true)
    try {
      const res = await fgAuditApi.completeAudit(detail.id, signOffNote.trim() || undefined, plantId)
      setDetail(res.data)
      setSignOffOpen(false)
      setSignOffNote("")
      toast.success(`FG Audit ${res.data.audit_no} signed off & posted to FG Audit Ledger`)
      await loadList(res.data.id)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Could not sign off FG audit")
    } finally {
      setSigningOff(false)
    }
  }

  const filteredExpected = useMemo(() => {
    const rows = detail?.expected_rows || []
    const needle = boxSearch.trim().toLowerCase()
    return rows.filter((r) => {
      if (boxFilter === "MISSING" && r.state !== "MISSING") return false
      if (boxFilter === "VERIFIED" && r.state !== "VERIFIED") return false
      if (boxFilter === "RECONCILED" && r.state !== "RECONCILED") return false
      if (needle) {
        const hay = `${r.box_code} ${r.job_card_no || ""} ${r.customer_name} ${r.size_label} ${r.colour}`.toLowerCase()
        if (!hay.includes(needle)) return false
      }
      return true
    })
  }, [detail, boxFilter, boxSearch])

  const filteredExceptions = useMemo(() => {
    const rows = detail?.exception_scans || []
    const needle = boxSearch.trim().toLowerCase()
    if (!needle) return rows
    return rows.filter((s) =>
      `${s.box_code} ${s.job_card_no || ""} ${s.customer_name || ""} ${s.result}`.toLowerCase().includes(needle),
    )
  }, [detail, boxSearch])

  if (!plantId) {
    return (
      <div className="mx-auto max-w-2xl rounded-2xl border border-border bg-card p-8 text-center">
        <QrCode className="mx-auto h-10 w-10 text-muted-foreground" />
        <h2 className="mt-3 text-lg font-semibold text-foreground">Select a plant to run FG Box Audit</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Pick one plant from the top bar so FG box QR scans and the FG Audit Ledger stay plant-scoped.
        </p>
      </div>
    )
  }

  const hasOpenSession = sessions.some((s) => s.status === "OPEN")
  const backHref = origin === "dispatch" ? "/logistics/dispatch" : "/inventory/stock-control?tab=counts"
  const backLabel = origin === "dispatch" ? "Back to Dispatch register" : "Back to Stock counts & book"

  return (
    <div className="mx-auto max-w-7xl space-y-6 pb-20">
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          href={backHref}
          className="inline-flex items-center gap-1.5 text-sm font-semibold text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" />
          {backLabel}
        </Link>

        <div className="flex flex-wrap items-center gap-2">
          <Link href="/production/reconciliation" className="erp-btn-secondary !h-9 text-xs">
            <ClipboardCheck className="h-3.5 w-3.5" />
            Month-end close
          </Link>
          {origin === "dispatch" ? (
            <Link href="/inventory/stock-control?tab=counts" className="erp-btn-secondary !h-9 text-xs">
              <Layers className="h-3.5 w-3.5" />
              RM Stock counts
            </Link>
          ) : (
            <Link href="/logistics/dispatch" className="erp-btn-secondary !h-9 text-xs">
              <Box className="h-3.5 w-3.5" />
              Dispatch register
            </Link>
          )}
        </div>
      </div>

      {/* Hero Banner */}
      {notice ? (
        <div
          className={cn(
            "flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs font-medium",
            notice.tone === "ok"
              ? "border-emerald-300 bg-emerald-50 text-emerald-900"
              : notice.tone === "warn"
                ? "border-amber-300 bg-amber-50 text-amber-950"
                : "border-rose-300 bg-rose-50 text-rose-900",
          )}
        >
          <span>{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-xs underline">
            Dismiss
          </button>
        </div>
      ) : null}
      <header className="rounded-2xl border border-border bg-gradient-to-br from-card via-card to-emerald-50/40 p-6 shadow-sm dark:to-emerald-950/15">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
                <QrCode className="mr-1 h-3 w-3" />
                Separate from RM Stock Book
              </Badge>
              <Badge variant="secondary" className="text-xs">
                Live packed floor stock: {fmtInt(livePacked.boxes)} boxes · {fmtInt(livePacked.pcs)} pcs
              </Badge>
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              Finished Goods Box Audit &amp; Audit Ledger
            </h1>
            <p className="max-w-3xl text-sm text-muted-foreground">
              Scan every packed FG box QR sticker (<code className="font-mono text-xs">B&lt;card&gt;-&lt;seq&gt;</code>),
              reconcile missing or misplaced boxes right before month-end close, and inspect the dedicated FG Audit Ledger.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {canWrite && !hasOpenSession ? (
              <Button onClick={() => setStartDialogOpen(true)} className="h-10 shadow-sm">
                <Plus className="mr-1.5 h-4 w-4" />
                Start FG Box Audit
              </Button>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              className="h-10"
              onClick={() => (tab === "audit" ? void loadList(activeId || undefined) : void loadLedger())}
            >
              <RefreshCw className="mr-1.5 h-4 w-4" />
              Refresh
            </Button>
          </div>
        </div>

        {/* 2 Primary Mode Tabs */}
        <div className="mt-5 flex flex-wrap gap-2 border-t border-border/70 pt-4">
          <button
            type="button"
            onClick={() => setTab("audit")}
            className={cn(
              "inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-semibold transition",
              tab === "audit"
                ? "bg-primary text-primary-foreground shadow-sm"
                : "bg-background/80 text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <ScanLine className="h-4 w-4" />
            FG Box QR Audit &amp; Reconcile
            {hasOpenSession ? (
              <span className="rounded-full bg-emerald-400/25 px-2 py-0.5 text-[11px] font-bold">LIVE</span>
            ) : null}
          </button>
          <button
            type="button"
            onClick={() => setTab("ledger")}
            className={cn(
              "inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-semibold transition",
              tab === "ledger"
                ? "bg-primary text-primary-foreground shadow-sm"
                : "bg-background/80 text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <BookOpenText className="h-4 w-4" />
            Separate FG Audit Ledger
          </button>
        </div>
      </header>

      {/* ───────────────────────────── TAB 1: FG BOX QR AUDIT & RECONCILE ───────────────────────────── */}
      {tab === "audit" ? (
        loading ? (
          <div className="flex items-center justify-center gap-2 rounded-2xl border border-border bg-card py-16 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Loading FG audit sessions…
          </div>
        ) : !detail ? (
          <div className="rounded-2xl border border-dashed border-border bg-card p-12 text-center">
            <QrCode className="mx-auto h-12 w-12 text-emerald-600/80" />
            <h2 className="mt-4 text-lg font-bold text-foreground">No FG Box Audit started yet</h2>
            <p className="mx-auto mt-1.5 max-w-md text-sm text-muted-foreground">
              Start a month-end or spot FG Box Audit to snapshot all{" "}
              <strong className="text-foreground">{fmtInt(livePacked.boxes)} packed boxes</strong> ({fmtInt(livePacked.pcs)}{" "}
              pcs) currently on the dispatch floor and verify each box by QR scan.
            </p>
            {canWrite ? (
              <Button className="mt-5" onClick={() => setStartDialogOpen(true)}>
                <Plus className="mr-1.5 h-4 w-4" />
                Start FG Box Audit
              </Button>
            ) : null}
          </div>
        ) : (
          <div className="space-y-5">
            {/* Session Selector Bar */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card px-4 py-3">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Session:</span>
                <select
                  value={detail.id}
                  onChange={(e) => {
                    setActiveId(e.target.value)
                    void loadDetail(e.target.value)
                  }}
                  className="h-9 rounded-lg border border-input bg-background px-3 text-sm font-semibold text-foreground"
                >
                  {sessions.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.audit_no} · {s.audit_month} · {s.status} ({s.verified_boxes}/{s.expected_boxes})
                    </option>
                  ))}
                </select>
                <Badge
                  className={cn(
                    "font-semibold",
                    detail.status === "OPEN"
                      ? "bg-emerald-600 text-white"
                      : detail.status === "COMPLETED"
                        ? "bg-sky-600 text-white"
                        : "bg-slate-500 text-white",
                  )}
                >
                  {detail.status}
                </Badge>
                <span className="text-xs text-muted-foreground">
                  Started {fmtTime(detail.started_at)} by {detail.started_by || "—"}
                </span>
              </div>

              {detail.status === "OPEN" && canSignOff ? (
                <div className="flex items-center gap-2">
                  <Button size="sm" onClick={() => setSignOffOpen(true)}>
                    <BadgeCheck className="mr-1.5 h-4 w-4" />
                    Sign off &amp; close audit
                  </Button>
                </div>
              ) : detail.completed_at ? (
                <span className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
                  Signed off {fmtTime(detail.completed_at)} by {detail.completed_by}
                </span>
              ) : null}
            </div>

            {/* 4 KPI Summary Cards */}
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border border-border bg-card p-4 shadow-sm">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Expected PACKED FG</p>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-foreground">
                  {fmtInt(detail.expected_boxes)} <span className="text-sm font-medium text-muted-foreground">boxes</span>
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {fmtInt(detail.expected_pcs)} pcs · {fmtKg(detail.expected_weight_kg)}
                </p>
              </div>

              <div className="rounded-2xl border border-emerald-200/80 bg-emerald-50/60 p-4 shadow-sm dark:border-emerald-900/60 dark:bg-emerald-950/25">
                <div className="flex items-center justify-between">
                  <p className="text-xs font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
                    QR Verified
                  </p>
                  <span className="text-xs font-bold tabular-nums text-emerald-700 dark:text-emerald-300">
                    {detail.verified_pct}%
                  </span>
                </div>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-emerald-950 dark:text-emerald-100">
                  {fmtInt(detail.verified_boxes)}{" "}
                  <span className="text-sm font-medium opacity-75">/ {fmtInt(detail.expected_boxes)}</span>
                </p>
                <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-emerald-200/70 dark:bg-emerald-900/50">
                  <div
                    className="h-full rounded-full bg-emerald-600 transition-all"
                    style={{ width: `${Math.min(100, detail.verified_pct)}%` }}
                  />
                </div>
              </div>

              <div
                className={cn(
                  "rounded-2xl border p-4 shadow-sm",
                  detail.unreconciled_missing > 0
                    ? "border-rose-200 bg-rose-50/60 dark:border-rose-900/60 dark:bg-rose-950/25"
                    : "border-border bg-card",
                )}
              >
                <p className="text-xs font-semibold uppercase tracking-wide text-rose-800 dark:text-rose-300">
                  Missing / Unscanned
                </p>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-rose-950 dark:text-rose-100">
                  {fmtInt(detail.unreconciled_missing)}{" "}
                  <span className="text-sm font-medium opacity-75">open</span>
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {fmtInt(detail.missing_boxes)} total missing · {fmtInt(detail.missing_pcs)} pcs
                </p>
              </div>

              <div className="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 shadow-sm dark:border-amber-900/60 dark:bg-amber-950/20">
                <p className="text-xs font-semibold uppercase tracking-wide text-amber-900 dark:text-amber-300">
                  Reconciled &amp; Exceptions
                </p>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-amber-950 dark:text-amber-100">
                  {fmtInt(detail.reconciled_count)}{" "}
                  <span className="text-sm font-medium opacity-75">reconciled</span>
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {fmtInt(detail.unexpected_scans)} extra/status scans ({fmtInt(detail.unreconciled_exceptions)} open)
                </p>
              </div>
            </div>

            {/* Live Handheld / Keyboard QR Scan Bar (when OPEN) */}
            {detail.status === "OPEN" && canWrite ? (
              <section className="rounded-2xl border-2 border-primary/30 bg-card p-5 shadow-sm">
                <form onSubmit={handleScan} className="flex flex-col gap-3 sm:flex-row sm:items-center">
                  <div className="flex items-center gap-2.5 text-primary">
                    <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-primary/10">
                      <ScanLine className="h-5 w-5" />
                    </div>
                    <div>
                      <p className="text-sm font-bold text-foreground">Scan FG Box QR Sticker</p>
                      <p className="text-xs text-muted-foreground">
                        Handheld scanner or type code (e.g. <code className="font-mono">B261201-001</code>) &amp; press Enter
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-1 items-center gap-2">
                    <Input
                      ref={scanRef}
                      value={scanInput}
                      onChange={(e) => setScanInput(e.target.value)}
                      placeholder="Scan or paste FG box QR…"
                      disabled={scanning}
                      autoFocus
                      className="h-11 font-mono text-sm uppercase"
                    />
                    <Button type="submit" disabled={scanning || !scanInput.trim()} className="h-11 px-5">
                      {scanning ? <Loader2 className="h-4 w-4 animate-spin" /> : "Verify Box"}
                    </Button>
                  </div>
                </form>

                {lastScanBanner ? (
                  <div
                    className={cn(
                      "mt-3 flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium",
                      SCAN_RESULT_META[lastScanBanner.result]?.tone || "border-border bg-muted",
                    )}
                  >
                    <div className="flex items-center gap-2">
                      {lastScanBanner.result === "VERIFIED" ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 shrink-0" />
                      )}
                      <span>{lastScanBanner.message}</span>
                    </div>
                    <Badge variant="outline" className="font-mono text-xs">
                      {SCAN_RESULT_META[lastScanBanner.result]?.label || lastScanBanner.result}
                    </Badge>
                  </div>
                ) : null}
              </section>
            ) : null}

            {/* Filter & View Controls */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { key: "ALL", label: `All Expected (${detail.expected_boxes})` },
                    { key: "MISSING", label: `Missing (${detail.unreconciled_missing})` },
                    { key: "VERIFIED", label: `Verified (${detail.verified_boxes})` },
                    {
                      key: "RECONCILED",
                      label: `Reconciled (${detail.expected_rows.filter((r) => r.state === "RECONCILED").length})`,
                    },
                    { key: "EXCEPTIONS", label: `Unexpected Scans (${detail.exception_scans.length})` },
                  ] as Array<{ key: BoxFilter; label: string }>
                ).map((chip) => (
                  <button
                    key={chip.key}
                    type="button"
                    onClick={() => setBoxFilter(chip.key)}
                    className={cn(
                      "rounded-full border px-3 py-1.5 text-xs font-semibold transition",
                      boxFilter === chip.key
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-card text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    {chip.label}
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {boxFilter !== "EXCEPTIONS" ? (
                  <Button
                    type="button"
                    variant={groupByCard ? "secondary" : "outline"}
                    size="sm"
                    onClick={() => setGroupByCard((v) => !v)}
                  >
                    <Layers className="mr-1.5 h-3.5 w-3.5" />
                    {groupByCard ? "Grouped by Job Card" : "Group by Job Card"}
                  </Button>
                ) : null}
                <div className="relative w-64">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    value={boxSearch}
                    onChange={(e) => setBoxSearch(e.target.value)}
                    placeholder="Filter box, card, customer…"
                    className="h-9 pl-8 text-xs"
                  />
                </div>
              </div>
            </div>

            {/* Table Content */}
            {detailLoading ? (
              <div className="flex items-center justify-center gap-2 rounded-2xl border border-border bg-card py-12 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                Refreshing audit…
              </div>
            ) : boxFilter === "EXCEPTIONS" ? (
              <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
                <div className="border-b border-border bg-muted/40 px-5 py-3">
                  <h3 className="text-sm font-bold text-foreground">
                    Unexpected &amp; Status-Mismatch Scans ({filteredExceptions.length})
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    Boxes scanned on the dispatch floor that ERP believes are already Dispatched, Void, Retained, or Unknown.
                  </p>
                </div>
                {filteredExceptions.length === 0 ? (
                  <p className="px-6 py-12 text-center text-sm text-muted-foreground">
                    No unexpected or status-mismatch scans recorded in this audit.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-border bg-muted/30 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                        <tr>
                          <th className="px-4 py-3">Box Code</th>
                          <th className="px-3 py-3">Issue Found</th>
                          <th className="px-3 py-3">Job Card / Customer</th>
                          <th className="px-3 py-3 text-right">Qty / Wt</th>
                          <th className="px-3 py-3">Scanned</th>
                          <th className="px-4 py-3 text-right">Reconciliation</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {filteredExceptions.map((s) => (
                          <tr key={s.id} className="hover:bg-muted/20">
                            <td className="px-4 py-3 font-mono text-sm font-bold text-foreground">{s.box_code}</td>
                            <td className="px-3 py-3">
                              <span
                                className={cn(
                                  "inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-semibold",
                                  SCAN_RESULT_META[s.result]?.tone || "bg-muted",
                                )}
                              >
                                {SCAN_RESULT_META[s.result]?.label || s.result}
                              </span>
                            </td>
                            <td className="px-3 py-3">
                              <p className="font-semibold text-foreground">{s.job_card_no || "—"}</p>
                              <p className="text-muted-foreground">{s.customer_name || "Unregistered"}</p>
                            </td>
                            <td className="px-3 py-3 text-right tabular-nums">
                              {s.qty > 0 ? `${fmtInt(s.qty)} pcs · ${fmtKg(s.weight_kg)}` : "—"}
                            </td>
                            <td className="px-3 py-3 text-muted-foreground">
                              {fmtTime(s.scanned_at)} · {s.scanned_by || "—"}
                            </td>
                            <td className="px-4 py-3 text-right">
                              {s.reconciled ? (
                                <div className="text-right">
                                  <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-800">
                                    {s.reconcile_action}
                                  </Badge>
                                  <p className="mt-0.5 text-[11px] text-muted-foreground">{s.reconcile_note}</p>
                                </div>
                              ) : detail.status === "OPEN" && canWrite ? (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => openReconcile({ kind: "EXCEPTION_SCAN", scan: s })}
                                >
                                  <Wrench className="mr-1.5 h-3.5 w-3.5" />
                                  Reconcile
                                </Button>
                              ) : (
                                <span className="text-muted-foreground">Unreconciled</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            ) : groupByCard ? (
              <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                      <tr>
                        <th className="px-4 py-3">Job Card &amp; Customer</th>
                        <th className="px-3 py-3">Size &amp; Colour</th>
                        <th className="px-3 py-3 text-right">Expected</th>
                        <th className="px-3 py-3 text-right">Verified</th>
                        <th className="px-3 py-3 text-right">Reconciled</th>
                        <th className="px-4 py-3 text-right">Missing</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {detail.by_job_card.map((g) => (
                        <tr key={g.job_card_no} className="hover:bg-muted/20">
                          <td className="px-4 py-3">
                            <p className="font-mono text-sm font-bold text-foreground">{g.job_card_no}</p>
                            <p className="text-muted-foreground">{g.customer_name}</p>
                          </td>
                          <td className="px-3 py-3">
                            <p className="font-medium text-foreground">{g.size_label}</p>
                            <p className="text-muted-foreground">{g.colour || "Plain"}</p>
                          </td>
                          <td className="px-3 py-3 text-right tabular-nums">
                            <p className="font-semibold text-foreground">{fmtInt(g.expected_boxes)} boxes</p>
                            <p className="text-muted-foreground">
                              {fmtInt(g.expected_pcs)} pcs · {fmtKg(g.expected_weight_kg)}
                            </p>
                          </td>
                          <td className="px-3 py-3 text-right font-bold tabular-nums text-emerald-700">
                            {fmtInt(g.verified_boxes)}
                          </td>
                          <td className="px-3 py-3 text-right font-semibold tabular-nums text-amber-700">
                            {fmtInt(g.reconciled_boxes)}
                          </td>
                          <td className="px-4 py-3 text-right font-bold tabular-nums text-rose-700">
                            {g.missing_boxes > 0 ? fmtInt(g.missing_boxes) : "0"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : (
              <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
                {filteredExpected.length === 0 ? (
                  <p className="px-6 py-12 text-center text-sm text-muted-foreground">
                    No FG boxes match this filter.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                        <tr>
                          <th className="px-4 py-3">Box QR Code</th>
                          <th className="px-3 py-3">Job Card &amp; Customer</th>
                          <th className="px-3 py-3">Size &amp; Colour</th>
                          <th className="px-3 py-3 text-right">Qty / Weight</th>
                          <th className="px-3 py-3">Status</th>
                          <th className="px-4 py-3 text-right">Action / Audit Note</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {filteredExpected.map((row) => (
                          <tr key={row.box_code} className="hover:bg-muted/20">
                            <td className="px-4 py-3">
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono text-sm font-bold text-foreground">{row.box_code}</span>
                                {row.is_part ? (
                                  <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                                    PART
                                  </span>
                                ) : null}
                              </div>
                              <p className="text-[11px] text-muted-foreground">Packed {fmtTime(row.packed_at)}</p>
                            </td>
                            <td className="px-3 py-3">
                              <p className="font-mono font-semibold text-foreground">{row.job_card_no || "—"}</p>
                              <p className="max-w-[210px] truncate text-muted-foreground">{row.customer_name}</p>
                            </td>
                            <td className="px-3 py-3">
                              <p className="font-medium text-foreground">{row.size_label}</p>
                              <p className="text-muted-foreground">{row.colour || "Plain"}</p>
                            </td>
                            <td className="px-3 py-3 text-right tabular-nums">
                              <p className="font-semibold text-foreground">{fmtInt(row.qty)} pcs</p>
                              <p className="text-muted-foreground">{fmtKg(row.weight_kg)}</p>
                            </td>
                            <td className="px-3 py-3">
                              {row.state === "VERIFIED" ? (
                                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-900">
                                  <CheckCircle2 className="h-3 w-3" />
                                  Verified
                                </span>
                              ) : row.state === "RECONCILED" ? (
                                <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-semibold text-amber-900">
                                  <ShieldCheck className="h-3 w-3" />
                                  Reconciled
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-[11px] font-semibold text-rose-900">
                                  <XCircle className="h-3 w-3" />
                                  Missing
                                </span>
                              )}
                            </td>
                            <td className="px-4 py-3 text-right">
                              {row.state === "VERIFIED" ? (
                                <span className="text-[11px] text-muted-foreground">
                                  {fmtTime(row.scanned_at)} · {row.scanned_by || "—"}
                                </span>
                              ) : row.state === "RECONCILED" ? (
                                <div className="inline-block text-right">
                                  <p className="font-semibold text-amber-900 dark:text-amber-200">
                                    {row.reconcile_label || row.reconcile_action}
                                  </p>
                                  <p className="max-w-[260px] truncate text-[11px] text-muted-foreground">
                                    {row.reconcile_note} · {row.reconciled_by}
                                  </p>
                                </div>
                              ) : detail.status === "OPEN" && canWrite ? (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => openReconcile({ kind: "MISSING_BOX", row })}
                                >
                                  <Wrench className="mr-1.5 h-3.5 w-3.5" />
                                  Reconcile
                                </Button>
                              ) : (
                                <span className="text-muted-foreground">Not scanned</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )}
          </div>
        )
      ) : (
        /* ───────────────────────────── TAB 2: SEPARATE FG AUDIT LEDGER ───────────────────────────── */
        <div className="space-y-5">
          {/* Ledger Summary Strip */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-border bg-card p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Audits Signed Off</p>
              <p className="mt-1.5 text-2xl font-bold tabular-nums text-foreground">
                {fmtInt(ledgerSummary.audits_signed_off)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">{fmtInt(ledgerSummary.total_entries)} ledger entries</p>
            </div>
            <div className="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 shadow-sm dark:border-amber-900/60 dark:bg-amber-950/20">
              <p className="text-xs font-semibold uppercase tracking-wide text-amber-900 dark:text-amber-300">
                Reconciled Boxes
              </p>
              <p className="mt-1.5 text-2xl font-bold tabular-nums text-amber-950 dark:text-amber-100">
                {fmtInt(ledgerSummary.reconciled_boxes)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">Missing &amp; exception resolutions</p>
            </div>
            <div className="rounded-2xl border border-border bg-card p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Net Box Variance</p>
              <p
                className={cn(
                  "mt-1.5 text-2xl font-bold tabular-nums",
                  ledgerSummary.net_delta_boxes < 0
                    ? "text-rose-700"
                    : ledgerSummary.net_delta_boxes > 0
                      ? "text-emerald-700"
                      : "text-foreground",
                )}
              >
                {ledgerSummary.net_delta_boxes > 0 ? `+${ledgerSummary.net_delta_boxes}` : ledgerSummary.net_delta_boxes}{" "}
                boxes
              </p>
              <p className="mt-1 text-xs text-muted-foreground">Separate from RM stock book</p>
            </div>
            <div className="rounded-2xl border border-border bg-card p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Net Pcs / Kg Variance</p>
              <p className="mt-1.5 text-2xl font-bold tabular-nums text-foreground">
                {ledgerSummary.net_delta_pcs > 0 ? `+${fmtInt(ledgerSummary.net_delta_pcs)}` : fmtInt(ledgerSummary.net_delta_pcs)}{" "}
                pcs
              </p>
              <p className="mt-1 text-xs text-muted-foreground">{fmtKg(ledgerSummary.net_delta_weight_kg)}</p>
            </div>
          </div>

          {/* Filters */}
          <div className="flex flex-wrap items-end justify-between gap-3 rounded-2xl border border-border bg-card p-4">
            <div className="flex flex-wrap items-end gap-3">
              <label className="space-y-1">
                <span className="block text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  Month
                </span>
                <Input
                  type="month"
                  value={ledgerMonth}
                  onChange={(e) => setLedgerMonth(e.target.value)}
                  className="h-9 w-40 text-xs"
                />
              </label>
              <label className="space-y-1">
                <span className="block text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  Entry Type
                </span>
                <select
                  value={ledgerType}
                  onChange={(e) => setLedgerType(e.target.value)}
                  className="h-9 rounded-md border border-input bg-background px-3 text-xs font-medium text-foreground"
                >
                  <option value="ALL">All entries</option>
                  <option value="MISSING_RECONCILED">Missing Reconciled</option>
                  <option value="EXCEPTION_RECONCILED">Exception Reconciled</option>
                  <option value="AUDIT_SIGNED_OFF">Audit Signed Off</option>
                  <option value="AUDIT_STARTED">Audit Started</option>
                </select>
              </label>
              <div className="space-y-1">
                <span className="block text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  Search
                </span>
                <div className="flex gap-1.5">
                  <Input
                    value={ledgerSearch}
                    onChange={(e) => setLedgerSearch(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && void loadLedger()}
                    placeholder="Box code, card, customer, note…"
                    className="h-9 w-60 text-xs"
                  />
                  <Button size="sm" variant="secondary" className="h-9" onClick={() => void loadLedger()}>
                    Search
                  </Button>
                </div>
              </div>
            </div>

            <Button
              variant="outline"
              size="sm"
              className="h-9"
              disabled={!ledgerRows.length}
              onClick={() => exportLedgerCsv(ledgerRows)}
            >
              <Download className="mr-1.5 h-3.5 w-3.5" />
              Export Ledger CSV
            </Button>
          </div>

          {/* Ledger Table */}
          <section className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
            {ledgerLoading ? (
              <div className="flex items-center justify-center gap-2 py-14 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" />
                Loading FG Audit Ledger…
              </div>
            ) : ledgerRows.length === 0 ? (
              <div className="px-6 py-14 text-center text-sm text-muted-foreground">
                <History className="mx-auto mb-2 h-8 w-8 text-muted-foreground/60" />
                No FG Audit Ledger entries found for this filter.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-border bg-muted/40 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th className="px-4 py-3">When / Audit #</th>
                      <th className="px-3 py-3">Entry Type</th>
                      <th className="px-3 py-3">Box &amp; Job Card</th>
                      <th className="px-3 py-3">Action / Reason</th>
                      <th className="px-3 py-3 text-right">Box / Pcs / Kg Delta</th>
                      <th className="px-4 py-3 text-right">Recorded By</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {ledgerRows.map((row) => {
                      const badge = ENTRY_TYPE_BADGE[row.entry_type] || {
                        label: row.entry_type,
                        cls: "bg-muted text-foreground border-border",
                      }
                      return (
                        <tr key={row.id} className="hover:bg-muted/20">
                          <td className="px-4 py-3">
                            <p className="font-mono font-bold text-foreground">{row.audit_no}</p>
                            <p className="text-[11px] text-muted-foreground">{fmtTime(row.occurred_at)}</p>
                          </td>
                          <td className="px-3 py-3">
                            <span className={cn("inline-flex rounded-full border px-2.5 py-0.5 text-[11px] font-semibold", badge.cls)}>
                              {badge.label}
                            </span>
                          </td>
                          <td className="px-3 py-3">
                            {row.box_code ? (
                              <>
                                <p className="font-mono font-bold text-foreground">{row.box_code}</p>
                                <p className="text-[11px] text-muted-foreground">
                                  {row.job_card_no || "—"} {row.customer_name ? `· ${row.customer_name}` : ""}
                                </p>
                              </>
                            ) : (
                              <span className="text-muted-foreground">Audit-level entry ({row.audit_month})</span>
                            )}
                          </td>
                          <td className="px-3 py-3">
                            {row.reconcile_label ? (
                              <p className="font-semibold text-foreground">{row.reconcile_label}</p>
                            ) : null}
                            <p className="max-w-md text-muted-foreground">{row.reason_note || "—"}</p>
                          </td>
                          <td className="px-3 py-3 text-right tabular-nums">
                            {row.delta_boxes !== 0 || row.delta_pcs !== 0 ? (
                              <div className={cn("font-bold", row.delta_boxes < 0 ? "text-rose-700" : "text-emerald-700")}>
                                {row.delta_boxes > 0 ? `+${row.delta_boxes}` : row.delta_boxes} box ·{" "}
                                {row.delta_pcs > 0 ? `+${fmtInt(row.delta_pcs)}` : fmtInt(row.delta_pcs)} pcs
                                {row.delta_weight_kg !== 0 ? (
                                  <p className="text-[11px] font-medium text-muted-foreground">
                                    {row.delta_weight_kg > 0 ? `+${fmtKg(row.delta_weight_kg)}` : fmtKg(row.delta_weight_kg)}
                                  </p>
                                ) : null}
                              </div>
                            ) : (
                              <span className="text-muted-foreground">0</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-right text-muted-foreground">{row.actor || "—"}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}

      {/* Start Audit Dialog */}
      <Dialog open={startDialogOpen} onOpenChange={setStartDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Start Finished Goods Box Audit</DialogTitle>
            <DialogDescription>
              Snapshots all <strong>{fmtInt(livePacked.boxes)} PACKED FG boxes</strong> ({fmtInt(livePacked.pcs)} pcs)
              currently in dispatch stock so each box can be QR-verified and reconciled cleanly before closing the month.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <label className="block space-y-1">
              <span className="text-xs font-semibold text-foreground">Audit Month</span>
              <Input type="month" value={startMonth} onChange={(e) => setStartMonth(e.target.value)} />
            </label>
            <label className="block space-y-1">
              <span className="text-xs font-semibold text-foreground">Notes (optional)</span>
              <Input
                value={startNotes}
                onChange={(e) => setStartNotes(e.target.value)}
                placeholder="e.g. Month-end FG floor check before dispatch close"
              />
            </label>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setStartDialogOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => void handleStartAudit()} disabled={starting}>
              {starting ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <QrCode className="mr-1.5 h-4 w-4" />}
              Start Audit Snapshot
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Inline Reconcile Dialog */}
      <Dialog open={Boolean(reconcileTarget)} onOpenChange={(o) => !o && setReconcileTarget(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              Reconcile{" "}
              <span className="font-mono">
                {reconcileTarget?.kind === "MISSING_BOX"
                  ? reconcileTarget.row.box_code
                  : reconcileTarget?.scan.box_code}
              </span>
            </DialogTitle>
            <DialogDescription>
              Record the month-end resolution directly in the separate <strong>FG Audit Ledger</strong>. RM Stock Book is
              untouched.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <label className="block space-y-1">
              <span className="text-xs font-semibold text-foreground">Resolution Action</span>
              <select
                value={recAction}
                onChange={(e) => setRecAction(e.target.value)}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm font-medium text-foreground"
              >
                {(reconcileTarget?.kind === "MISSING_BOX"
                  ? detail?.reconcile_actions?.missing || []
                  : detail?.reconcile_actions?.exception || []
                ).map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1">
              <span className="text-xs font-semibold text-foreground">Reason / Audit Note (required)</span>
              <textarea
                rows={3}
                value={recNote}
                onChange={(e) => setRecNote(e.target.value)}
                placeholder="Explain what happened to this box (e.g. Loaded on truck GJ-05-XX, challan pending)…"
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground"
              />
            </label>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setReconcileTarget(null)}>
              Cancel
            </Button>
            <Button onClick={() => void submitReconcile()} disabled={reconciling || !recAction || recNote.trim().length < 3}>
              {reconciling ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-1.5 h-4 w-4" />}
              Post to FG Audit Ledger
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Sign Off Audit Dialog */}
      <Dialog open={signOffOpen} onOpenChange={setSignOffOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Sign Off FG Box Audit {detail?.audit_no}</DialogTitle>
            <DialogDescription>
              Locks this audit session and writes the final verification summary into the separate FG Audit Ledger.
            </DialogDescription>
          </DialogHeader>
          {detail && (detail.unreconciled_missing > 0 || detail.unreconciled_exceptions > 0) ? (
            <div className="flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              <span>
                There are still <strong>{detail.unreconciled_missing} unreconciled missing boxes</strong> and{" "}
                <strong>{detail.unreconciled_exceptions} unreconciled exceptions</strong>. You can reconcile them first or
                add a sign-off note below.
              </span>
            </div>
          ) : null}
          <label className="block space-y-1 py-2">
            <span className="text-xs font-semibold text-foreground">Sign-off Note (optional)</span>
            <textarea
              rows={3}
              value={signOffNote}
              onChange={(e) => setSignOffNote(e.target.value)}
              placeholder="e.g. All dispatch floor racks verified for month-end closing."
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground"
            />
          </label>
          <DialogFooter>
            <Button variant="outline" onClick={() => setSignOffOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => void submitSignOff()} disabled={signingOff}>
              {signingOff ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <BadgeCheck className="mr-1.5 h-4 w-4" />}
              Sign Off Audit
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
