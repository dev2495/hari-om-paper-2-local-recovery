"use client"

import { MastersNav } from "@/components/master/masters-nav"
import { FormEvent, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { Activity, AlertTriangle, ClipboardList, Eye, MapPin, Plus, Printer, Recycle, ScanLine, Search, PackagePlus } from "lucide-react"
import { QRCodeSVG } from "qrcode.react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { ToolForm } from "@/components/forms/master-forms"
import { useAuth } from "@/context/AuthContext"
import {
  useCreateTool,
  useDeleteTool,
  useToolLogs,
  useToolOptions,
  useCreateToolOption,
  useUpdateToolOption,
  useTools,
  useUpdateTool,
  useUpdateToolStatus,
} from "@/hooks/use-master-data"
import {
  useCompleteToolMaintenance,
  useGrindingOutToolAsset,
  useGrindingReturnToolAsset,
  useInventoryItems,
  useInventoryLocations,
  useIssueToolAsset,
  useMoveToolAsset,
  useMaintainToolAsset,
  useReceiveToolAssets,
  useReturnToolAsset,
  useScrapToolAsset,
  useToolAssets,
  useToolAsset,
  useToolAssetReport,
  useUpdateItem,
} from "@/hooks/use-inventory"
import { usePlanningJobCards } from "@/hooks/use-production"
import { TOOL_CATEGORY_LABELS, formatToolMasterSpecText } from "@/lib/spec-sheet"
import { buildScanUrl } from "@/lib/app-url"
import { parseScanCode } from "@/lib/scan-code"
import { RackLabelHint } from "@/components/inventory/rack-label-hint"
import { ColumnFilterSummary, useColumnFilters, type FilterColumn } from "@/components/common/column-filter"

// Sort and filter on every column of the tool assets (client 2026-11-23).
const ASSET_COLUMNS: FilterColumn<any>[] = [
  { key: "asset", label: "Asset / QR", value: (a: any) => a.asset_no },
  { key: "definition", label: "Definition", value: (a: any) => a.definition_name },
  { key: "status", label: "Status", value: (a: any) => a.status },
  { key: "location", label: "Location", value: (a: any) => a.location_label },
  { key: "grinding", label: "Grinding", value: (a: any) => Number(a.grind_version || 0) },
  { key: "produced", label: "Produced", value: (a: any) => Number(a.produced_qty || 0) },
]

const CATEGORY_LABELS = TOOL_CATEGORY_LABELS
const CATEGORY_ORDER = Object.keys(TOOL_CATEGORY_LABELS)

function statusClass(status: string) {
  if (status === "DISCONTINUED") return "border-border bg-muted text-muted-foreground"
  return "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
}

function assetStatusClass(status: string) {
  if (status === "ISSUED") return "border-signal-cyan-line bg-signal-cyan-soft text-signal-cyan-ink"
  if (status === "MAINTENANCE") return "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink"
  if (status === "GRINDING_OUT") return "border-signal-orange-line bg-signal-orange-soft text-signal-orange-ink"
  if (status === "SCRAP") return "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink"
  return "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
}

function formatDate(value: any) {
  if (!value) return "-"
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return "-"
  return date.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })
}

/** A scanned or pasted tool label (/scan link, hariom://tool/<no> or the bare asset number) searches by asset number. */
function toolSearchText(value: string) {
  const parsed = parseScanCode(value)
  // A rack label is kept as scanned so the box can say "That is a rack label" (RackLabelHint); it matches no tool.
  return parsed.kind === "TOOL" ? parsed.code : value.trim()
}

/** The tool label's QR (hariom://tool/<no>) opened from /scan lands here as ?asset=<no>. */
function AssetFromLink({ onAsset }: { onAsset: (assetNo: string) => void }) {
  const asset = useSearchParams()?.get("asset") || ""
  useEffect(() => { if (asset) onAsset(asset) }, [asset, onAsset])
  return null
}

function toolDetailText(row: any) {
  const formatted = formatToolMasterSpecText(row?.category, row?.spec_text)
  return [formatted].map((value) => String(value || "").trim()).filter(Boolean).join(" · ") || "-"
}

export default function ToolsPage() {
  const { activePlant } = useAuth()
  const [search, setSearch] = useState("")
  const [category, setCategory] = useState("ALL")
  const [isAddOpen, setIsAddOpen] = useState(false)
  const [editTool, setEditTool] = useState<any>(null)
  const [isReceiveOpen, setIsReceiveOpen] = useState(false)
  const [receiveForm, setReceiveForm] = useState<any>({ receipt_date: new Date().toISOString().slice(0, 10), quantity: 1, location_id: "" })
  const [optionDraft, setOptionDraft] = useState<any>({ category: "NOTCH", field_key: "type", value: "" })
  const [assetSearch, setAssetSearch] = useState("")
  const [actionDialog, setActionDialog] = useState<any>(null)
  const [actionForm, setActionForm] = useState<any>({ job_card_id: "", stage_type: "PROCESS", location_id: "", value: "" })
  const [isScanOpen, setIsScanOpen] = useState(false)
  const [selectedAssetId, setSelectedAssetId] = useState("")
  const [scanError, setScanError] = useState("")
  const [linkedAsset, setLinkedAsset] = useState("")
  // The scan dialog mounts its <video> after it opens, so it arrives through a callback ref (a plain ref read too early stopped the camera).
  const [scanVideo, setScanVideo] = useState<HTMLVideoElement | null>(null)
  const scanStreamRef = useRef<MediaStream | null>(null)
  const writeBlocked = activePlant === "ALL"

  const { data = [], isLoading } = useTools({ include_unavailable: true, include_inactive: true })
  const { data: logs = [] } = useToolLogs({ limit: 30 })
  const { data: options = [] } = useToolOptions({ include_inactive: true })
  const { data: locations = [] } = useInventoryLocations()
  const { data: allInventoryItems = [] } = useInventoryItems()
  const toolStockItems = useMemo(
    () => (Array.isArray(allInventoryItems) ? allInventoryItems : []).filter((it: any) => String(it.type) === "TOOL"),
    [allInventoryItems],
  )
  const updateToolStockItem = useUpdateItem()
  const assetsQuery = useToolAssets({ search: toolSearchText(assetSearch) || undefined })
  const assets = useMemo(() => (Array.isArray(assetsQuery.data) ? assetsQuery.data : []), [assetsQuery.data])
  const assetFilter = useColumnFilters(assets as any[], ASSET_COLUMNS)
  const selectedAssetQuery = useToolAsset(selectedAssetId)
  const jobCardsQuery = usePlanningJobCards({ limit: 200 })
  const { data: assetReport = { summary: {} } } = useToolAssetReport()
  const createMutation = useCreateTool()
  const updateMutation = useUpdateTool()
  const deleteMutation = useDeleteTool()
  const statusMutation = useUpdateToolStatus()
  const receiveMutation = useReceiveToolAssets()
  const createOptionMutation = useCreateToolOption()
  const updateOptionMutation = useUpdateToolOption()
  const issueMutation = useIssueToolAsset()
  const moveMutation = useMoveToolAsset()
  const returnMutation = useReturnToolAsset()
  const grindingOutMutation = useGrindingOutToolAsset()
  const grindingReturnMutation = useGrindingReturnToolAsset()
  const maintainMutation = useMaintainToolAsset()
  const maintenanceCompleteMutation = useCompleteToolMaintenance()
  const scrapMutation = useScrapToolAsset()
  const jobCards = Array.isArray(jobCardsQuery.data) ? jobCardsQuery.data : []
  const openLinkedAsset = useCallback((assetNo: string) => { setAssetSearch(assetNo); setLinkedAsset(assetNo.toUpperCase()) }, [])
  // A scanned tool label opens that tool's details and label once the ledger search finds it.
  const linkedMissing = Boolean(linkedAsset) && assetsQuery.isSuccess && toolSearchText(assetSearch).toUpperCase() === linkedAsset && !(assets as any[]).some((asset) => String(asset.asset_no || "").toUpperCase() === linkedAsset)
  useEffect(() => {
    if (!linkedAsset || !assetsQuery.isSuccess) return
    const match = (assets as any[]).find((asset) => String(asset.asset_no || "").toUpperCase() === linkedAsset)
    if (match) { setSelectedAssetId(String(match.id)); setLinkedAsset("") }
  }, [assets, assetsQuery.isSuccess, linkedAsset])

  const canonicalData = useMemo(
    () => (data as any[]).filter((row) => CATEGORY_ORDER.includes(String(row?.category || "").toUpperCase())),
    [data],
  )

  const rows = useMemo(() => {
    const searchText = search.trim().toLowerCase()
    return canonicalData
      .filter((row) => (category === "ALL" ? true : row.category === category))
      .filter((row) => {
        if (!searchText) return true
        return [row.category, row.name, row.department, row.status, JSON.stringify(row.attribute_values || {})]
          .map((value) => String(value || "").toLowerCase())
          .some((value) => value.includes(searchText))
      })
      .sort((left, right) => {
        const categorySort = CATEGORY_ORDER.indexOf(left.category) - CATEGORY_ORDER.indexOf(right.category)
        if (categorySort !== 0) return categorySort
        return String(left.name || "").localeCompare(String(right.name || ""))
      })
  }, [canonicalData, category, search])

  const counts = useMemo(() => {
    const base = { total: 0, active: 0, discontinued: 0 }
    for (const row of canonicalData) {
      base.total += 1
      const status = String(row.status || "ACTIVE").toUpperCase()
      if (status === "DISCONTINUED") base.discontinued += 1
      else base.active += 1
    }
    return base
  }, [canonicalData])

  const handleAdd = async (payload: any) => {
    await createMutation.mutateAsync(payload)
    setIsAddOpen(false)
  }

  const handleEdit = async (payload: any) => {
    if (!editTool?.id) return
    await updateMutation.mutateAsync({ id: editTool.id, data: payload })
    setEditTool(null)
  }

  const setStatus = async (row: any, status: "ACTIVE" | "DISCONTINUED") => {
    await statusMutation.mutateAsync({
      id: row.id,
      data: {
        status,
        notes: status === "DISCONTINUED" ? "Discontinued from tooling definitions" : "Returned to active dropdown use",
      },
    })
  }

  const openReceive = (row: any) => {
    setReceiveForm({
      receipt_date: new Date().toISOString().slice(0, 10),
      quantity: 1,
      location_id: "",
      tool_definition_id: row.id,
      definition_name: row.name,
      category: row.category,
      attribute_snapshot: row.attribute_values || {},
    })
    setIsReceiveOpen(true)
  }

  const receive = async (event: FormEvent) => {
    event.preventDefault()
    await receiveMutation.mutateAsync({ ...receiveForm, quantity: Number(receiveForm.quantity) })
    setIsReceiveOpen(false)
  }

  const optionFields: Record<string, string[]> = {
    NOTCH: ["type", "design", "degree", "notch_direction"],
    BLADE: ["type"],
    HOLDER: [],
    V_FLAT: [],
    PUNCH: ["punch"],
  }

  const addOption = async (event: FormEvent) => {
    event.preventDefault()
    if (!optionDraft.value.trim()) return
    await createOptionMutation.mutateAsync({ ...optionDraft, value: optionDraft.value.trim() })
    setOptionDraft({ ...optionDraft, value: "" })
  }

  const editOption = (row: any) => {
    setActionForm({ job_card_id: "", stage_type: "PROCESS", value: row.value, active: row.active !== false })
    setActionDialog({ kind: "edit-option", option: row })
  }

  const action = async (mutation: any, asset: any, data?: any) => {
    await mutation.mutateAsync({ id: asset.id, data: data || {} })
  }

  const submitActionDialog = async (event: FormEvent) => {
    event.preventDefault()
    if (!actionDialog) return
    if (actionDialog.kind === "edit-option") {
      const value = String(actionForm.value || "").trim()
      if (!value) return
      await updateOptionMutation.mutateAsync({ id: actionDialog.option.id, data: { value, active: actionForm.active !== false } })
    } else if (actionDialog.kind === "issue") {
      const jobCardId = String(actionForm.job_card_id || "").trim()
      const stageType = String(actionForm.stage_type || "").trim()
      if (!jobCardId || !stageType) return
      await action(issueMutation, actionDialog.asset, { job_card_id: jobCardId, stage_type: stageType })
    } else if (actionDialog.kind === "move") {
      const locationId = String(actionForm.location_id || "").trim()
      if (!locationId) return
      await action(moveMutation, actionDialog.asset, { location_id: locationId, notes: "Moved from tooling ledger" })
    }
    setActionDialog(null)
  }

  useEffect(() => {
    if (!isScanOpen || !scanVideo) return
    let cancelled = false
    const video = scanVideo
    const startScan = async () => {
      setScanError("")
      const BarcodeDetectorCtor = (window as any).BarcodeDetector
      if (!BarcodeDetectorCtor) {
        setScanError("This phone's browser cannot read QR codes here. Open the phone's Camera app and point it at the label — it opens the right page. Or type or paste the code into the search box.")
        return
      }
      if (!navigator.mediaDevices?.getUserMedia) {
        setScanError("Camera access is not available. Type or paste the QR value in the search box.")
        return
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false })
        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop())
          return
        }
        scanStreamRef.current = stream
        video.srcObject = stream
        await video.play()
        const detector = new BarcodeDetectorCtor({ formats: ["qr_code"] })
        const poll = async () => {
          if (cancelled) return
          try {
            const detected = await detector.detect(video)
            const value = String(detected?.[0]?.rawValue || "").trim()
            if (value) {
              setAssetSearch(toolSearchText(value))
              setIsScanOpen(false)
              return
            }
          } catch {
            // Keep polling; camera frames can be undecodable while moving.
          }
          window.requestAnimationFrame(poll)
        }
        window.requestAnimationFrame(poll)
      } catch (error: any) {
        if (cancelled) return
        setScanError(error?.message || "Camera permission was not granted. Type or paste the QR value in the search box.")
      }
    }
    startScan()
    return () => {
      cancelled = true
      scanStreamRef.current?.getTracks().forEach((track) => track.stop())
      scanStreamRef.current = null
      video.srcObject = null
    }
  }, [isScanOpen, scanVideo])

  const printAssetLabel = (asset: any) => {
    // Names and places are typed by people; never let them become markup in the print window.
    const html = (value: unknown) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string)
    const svg = document.querySelector("[data-tool-label-qr] svg")?.outerHTML || ""
    const popup = window.open("", "_blank", "width=520,height=620")
    if (!popup) return
    popup.document.write(`<!doctype html><html><head><title>${html(asset.asset_no)}</title><style>body{font-family:Arial,sans-serif;margin:0;padding:24px;color:#0f172a}.label{width:320px;border:2px solid #0f172a;padding:20px;text-align:center}.asset{font-size:24px;font-weight:700;margin:12px 0 4px}.meta{font-size:13px;margin:5px 0;color:#334155}.qr{display:flex;justify-content:center;margin:16px 0}@media print{body{padding:0}.label{page-break-inside:avoid}}</style></head><body><div class="label"><div class="meta">HARI OM PAPER PRODUCTS</div><div class="asset">${html(asset.asset_no)}</div><div class="meta">${html(asset.definition_name)}</div><div class="meta">${html(CATEGORY_LABELS[asset.category] || asset.category)} · ${html(asset.location_label || "Unlocated")}</div><div class="qr">${svg}</div></div><script>window.onload=()=>window.print()</script></body></html>`)
    popup.document.close()
  }

  return (
    <div className="min-w-0 space-y-4 pb-10">
      <MastersNav />
      <Suspense fallback={null}><AssetFromLink onAsset={openLinkedAsset} /></Suspense>
      <section className="overflow-hidden rounded-xl border border-border bg-card">
        <div className="grid gap-4 px-4 py-4 sm:px-5 lg:grid-cols-[minmax(0,1.4fr)_360px]">
          <div>
            <h1 className="text-[22px] font-semibold tracking-tight text-foreground">Physical tools</h1>
            <p className="mt-1 max-w-3xl text-[13px] leading-5 text-muted-foreground">
              Five fixed tooling categories define the spec-sheet dropdowns. Physical units are inwarded and controlled below with QR, location, issue, return, grinding, and production usage.
            </p>
            <div className="mt-5 flex flex-wrap gap-2">
              <Link href="/specifications" className="rounded-full border border-border bg-card px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                Spec sheets
              </Link>
              <Link href="/reports/tooling" className="rounded-full border border-signal-cyan-line bg-signal-cyan-soft px-3 py-1.5 text-xs font-semibold text-signal-cyan-ink">
                Tooling report
              </Link>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            {[
              { label: "Total", value: counts.total, icon: ClipboardList, tone: "border-border bg-card" },
              { label: "Active", value: counts.active, icon: Activity, tone: "border-signal-emerald-line bg-signal-emerald-soft" },
              { label: "Discontinued", value: counts.discontinued, icon: Recycle, tone: "border-border bg-muted" },
            ].map((metric) => {
              const Icon = metric.icon
              return (
                <div key={metric.label} className={`rounded-xl border p-3 ${metric.tone}`}>
                  <div className="flex items-center justify-between">
                    <p className="text-[11.5px] font-semibold text-muted-foreground">{metric.label}</p>
                    <Icon className="h-4 w-4 text-muted-foreground" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold text-foreground">{metric.value}</p>
                </div>
              )
            })}
          </div>
        </div>
      </section>

      <section className="rounded-xl border border-border bg-card p-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-1 flex-col gap-3 md:flex-row">
            <label className="relative flex-1">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                className="pl-9"
                placeholder="Search tools, attributes, status"
              />
            </label>
            <select
              value={category}
              onChange={(event) => setCategory(event.target.value)}
              className="h-10 rounded-md border border-border bg-card px-3 text-sm font-medium text-foreground"
            >
              <option value="ALL">All categories</option>
              {CATEGORY_ORDER.map((key) => (
                <option key={key} value={key}>
                  {CATEGORY_LABELS[key]}
                </option>
              ))}
            </select>
          </div>
          <Dialog open={isAddOpen} onOpenChange={setIsAddOpen}>
            <DialogTrigger asChild>
              <Button disabled={writeBlocked} className="h-10 rounded-xl bg-primary text-primary-foreground hover:bg-primary/90">
                <Plus className="mr-2 h-4 w-4" />
                Add Tool
              </Button>
            </DialogTrigger>
            <DialogContent className="max-w-2xl">
              <DialogHeader>
                <DialogTitle>Add Tooling Master</DialogTitle>
                <DialogDescription>New active records appear in the spec sheet dropdown for the selected category.</DialogDescription>
              </DialogHeader>
              <ToolForm onSubmit={handleAdd} onCancel={() => setIsAddOpen(false)} />
            </DialogContent>
          </Dialog>
        </div>
        {writeBlocked ? (
          <div className="mt-3 flex items-center gap-2 rounded-xl border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-sm font-medium text-signal-amber-ink">
            <AlertTriangle className="h-4 w-4" />
            Pick one plant before adding or changing tooling masters.
          </div>
        ) : null}
      </section>

      <section className="overflow-hidden rounded-[1.7rem] border border-border bg-card shadow-sm">
        <div className="overflow-x-auto">
          <div className="min-w-[980px]">
            <div className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,0.9fr)_minmax(0,0.9fr)_minmax(0,1.6fr)] gap-3 border-b border-border bg-muted px-4 py-3 text-[12px] font-semibold text-muted-foreground">
              <div>Tool</div>
              <div>Category</div>
              <div>Status</div>
              <div>Usage</div>
              <div>Actions</div>
            </div>
            <div className="divide-y divide-border">
              {isLoading ? (
                <div className="px-4 py-8 text-sm text-muted-foreground">Loading tools...</div>
              ) : rows.length === 0 ? (
                <div className="px-4 py-8 text-sm text-muted-foreground">No tools found.</div>
              ) : (
                rows.map((row) => {
                  const status = String(row.status || "ACTIVE").toUpperCase()
                  return (
                    <div key={row.id} className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,0.9fr)_minmax(0,0.9fr)_minmax(0,1.6fr)] gap-3 px-4 py-4 text-sm">
                  <div>
                    <p className="font-semibold text-foreground">{row.name}</p>
                    <p className="mt-1 text-xs text-muted-foreground">{toolDetailText(row)}</p>
                  </div>
                  <div className="font-medium text-muted-foreground">{CATEGORY_LABELS[row.category] || row.category}</div>
                  <div>
                    <span className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold ${statusClass(status)}`}>{status}</span>
                  </div>
                  <div>
                    <p className="font-semibold text-foreground">{Number(row.usage_count || 0).toLocaleString("en-IN")}</p>
                    <p className="text-xs text-muted-foreground">spec/job logs</p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => setEditTool(row)} disabled={writeBlocked}>
                      Edit
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => openReceive(row)} disabled={writeBlocked || status !== "ACTIVE"}>
                      <PackagePlus className="mr-1 h-3.5 w-3.5" /> Inward
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => setStatus(row, status === "ACTIVE" ? "DISCONTINUED" : "ACTIVE")} disabled={writeBlocked}>
                      {status === "ACTIVE" ? "Discontinue" : "Reactivate"}
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => deleteMutation.mutate(row.id)} disabled={writeBlocked || row.active === false}>
                      Disable
                    </Button>
                  </div>
                </div>
                  )
                })
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="grid gap-5 xl:grid-cols-[minmax(0,1.3fr)_minmax(320px,0.7fr)]">
        <div className="rounded-[1.7rem] border border-border bg-card p-5 shadow-sm">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-[11.5px] font-semibold text-muted-foreground">Editable dropdown registry</p>
              <h2 className="mt-1 text-lg font-semibold tracking-tight text-foreground">Tool attributes</h2>
              <p className="mt-1 text-sm text-muted-foreground">Only these option values feed the five tooling definitions and the notch process fields.</p>
            </div>
            <form onSubmit={addOption} className="flex flex-wrap gap-2">
              <select
                value={optionDraft.category}
                onChange={(event) => {
                  const nextCategory = event.target.value
                  setOptionDraft({ category: nextCategory, field_key: optionFields[nextCategory]?.[0] || "", value: "" })
                }}
                className="h-9 rounded-lg border border-border bg-card px-2 text-sm"
              >
                {CATEGORY_ORDER.map((key) => <option key={key} value={key}>{CATEGORY_LABELS[key]}</option>)}
              </select>
              <select value={optionDraft.field_key} onChange={(event) => setOptionDraft({ ...optionDraft, field_key: event.target.value })} className="h-9 rounded-lg border border-border bg-card px-2 text-sm">
                {(optionFields[optionDraft.category] || []).map((key) => <option key={key} value={key}>{key}</option>)}
              </select>
              <Input value={optionDraft.value} onChange={(event) => setOptionDraft({ ...optionDraft, value: event.target.value })} placeholder="New option" className="h-9 w-32" />
              <Button type="submit" size="sm" disabled={writeBlocked || !optionDraft.field_key || !optionDraft.value.trim()}><Plus className="mr-1 h-3.5 w-3.5" /> Add</Button>
            </form>
          </div>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            {(options as any[]).map((option) => (
              <div key={option.id} className={`rounded-xl border px-3 py-3 ${option.active === false ? "border-border bg-muted text-muted-foreground" : "border-border bg-muted"}`}>
                <div>
                  <p className="text-[11.5px] font-semibold text-muted-foreground">{CATEGORY_LABELS[option.category] || option.category} · {option.field_key}</p>
                  <p className="mt-1 text-sm font-semibold text-foreground">{option.value}</p>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <span className={`rounded-full border px-2 py-1 text-[10px] font-semibold ${option.active === false ? "border-border bg-card text-muted-foreground" : "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"}`}>{option.active === false ? "DISCONTINUED" : "ACTIVE"}</span>
                  <Button type="button" size="sm" variant="outline" onClick={() => editOption(option)} disabled={writeBlocked}>Edit</Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => updateOptionMutation.mutate({ id: option.id, data: { active: option.active === false } })} disabled={writeBlocked}>{option.active === false ? "Reactivate" : "Discontinue"}</Button>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="self-start rounded-[1.7rem] border border-border bg-foreground p-5 text-background shadow-sm">
          <p className="text-[11.5px] font-semibold text-signal-cyan-ink">Physical tool control</p>
          <h2 className="mt-1 text-lg font-semibold">QR asset ledger</h2>
          <div className="mt-5 grid grid-cols-2 gap-3">
            {[
              ["Total", assetReport.summary?.total_assets || 0],
              ["Available", assetReport.summary?.available || 0],
              ["Issued", assetReport.summary?.issued || 0],
              ["Grinding", assetReport.summary?.grinding_out || 0],
            ].map(([label, value]) => <div key={label} className="rounded-xl border border-border/10 bg-card/5 p-3"><p className="text-[11.5px] text-muted-foreground">{label}</p><p className="mt-2 text-2xl font-semibold">{value}</p></div>)}
          </div>
          <p className="mt-5 text-sm leading-6 text-muted-foreground">Inward a physical unit against a definition, assign its Location Master position, and use the QR asset number for issue, return, grinding, and trace reports.</p>
        </div>
      </section>

      <section className="rounded-[1.7rem] border border-border bg-card p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-[11.5px] font-semibold text-muted-foreground">PO, GRN, UOM &amp; Incoming QC</p>
            <h2 className="mt-1 text-lg font-semibold tracking-tight text-foreground">Tool stock items &amp; QC exemption</h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              Synced tool items can be purchased via PO (OT) &amp; received via GRN (auto-registering QR tool assets). Tools are exempt from Incoming QC by default — toggle ON for any tool that needs inspection.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button asChild variant="outline" size="sm">
              <Link href="/masters/inward-qc?type=TOOL">QC Tolerances (Tools)</Link>
            </Button>
            <Button asChild variant="outline" size="sm">
              <Link href="/quality/material-standards">QC Parameter Set</Link>
            </Button>
          </div>
        </div>
        {(toolStockItems as any[]).length > 0 ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-xs">
              <thead className="border-b border-border text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="py-2 pr-3">Stock Code &amp; Name</th>
                  <th className="py-2 pr-3">Category</th>
                  <th className="py-2 pr-3">Base / Inward UOM</th>
                  <th className="py-2 pr-3">Incoming QC</th>
                  <th className="py-2 text-right">Tolerances</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {(toolStockItems as any[]).map((it: any) => {
                  const qcOn = it.qc_required === true
                  const inUom = it.inward_uom || it.uom || "PCS"
                  const factor = Number(it.inward_to_base_factor || 1)
                  return (
                    <tr key={it.id}>
                      <td className="py-2.5 pr-3">
                        <p className="font-mono font-semibold text-foreground">{it.item_code}</p>
                        <p className="text-muted-foreground">{it.name}</p>
                      </td>
                      <td className="py-2.5 pr-3 text-muted-foreground">{it.material_group || "TOOL"}</td>
                      <td className="py-2.5 pr-3 font-mono">
                        {it.uom || "PCS"}
                        {inUom !== (it.uom || "PCS") ? ` (Inward: 1 ${inUom} = ${factor} ${it.uom})` : ""}
                      </td>
                      <td className="py-2.5 pr-3">
                        <button
                          type="button"
                          disabled={writeBlocked || updateToolStockItem.isPending}
                          onClick={() => updateToolStockItem.mutate({ id: it.id, data: { qc_required: !qcOn } })}
                          className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${
                            qcOn
                              ? "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink"
                              : "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink"
                          }`}
                        >
                          {qcOn ? "QC Required (click to exempt)" : "QC Exempt (click to require)"}
                        </button>
                      </td>
                      <td className="py-2.5 text-right">
                        <Link href="/masters/inward-qc?type=TOOL" className="font-semibold text-primary hover:underline">
                          Set tolerances →
                        </Link>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-xs text-muted-foreground">
            Tool stock items sync automatically whenever you open Purchase or Goods Inward, or add them in Stores › Materials.
          </p>
        )}
      </section>

      <section className="rounded-[1.7rem] border border-border bg-card p-5 shadow-sm">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-[11.5px] font-semibold text-muted-foreground">Physical register</p>
            <h2 className="mt-1 text-lg font-semibold tracking-tight text-foreground">Inwarded tools and lifecycle</h2>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="relative flex-1 sm:flex-none">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input value={assetSearch} onChange={(event) => { setAssetSearch(event.target.value); setLinkedAsset("") }} placeholder="Search QR / asset no." className="h-9 w-64 pl-9" />
            </label>
            <RackLabelHint value={assetSearch} expected="tool's QR" className="w-full" />
            <Button type="button" variant="outline" size="sm" onClick={() => setIsScanOpen(true)} title="Scan a physical tool QR code">
              <ScanLine className="mr-1.5 h-4 w-4" /> Scan QR
            </Button>
            <Link href="/reports/tooling" className="text-sm font-semibold text-signal-cyan-ink hover:underline">Open tooling report</Link>
          </div>
        </div>
        {linkedMissing ? <p role="status" className="mt-3 rounded-xl border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-sm text-signal-amber-ink"><AlertTriangle className="mr-1.5 inline h-4 w-4 align-[-3px]" aria-hidden="true" />No tool {linkedAsset} in this plant. Check the plant at the top, or the number on the label.</p> : null}
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[920px] text-sm">
            <thead><tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground"><th scope="col" aria-sort={assetFilter.ariaSort("asset")} className="py-1 pr-2">{assetFilter.header("asset")}</th><th scope="col" aria-sort={assetFilter.ariaSort("definition")} className="py-1 pr-2">{assetFilter.header("definition")}</th><th scope="col" aria-sort={assetFilter.ariaSort("status")} className="py-1 pr-2">{assetFilter.header("status")}</th><th scope="col" aria-sort={assetFilter.ariaSort("location")} className="py-1 pr-2">{assetFilter.header("location")}</th><th scope="col" aria-sort={assetFilter.ariaSort("grinding")} className="py-1 pr-2">{assetFilter.header("grinding")}</th><th scope="col" aria-sort={assetFilter.ariaSort("produced")} className="py-1 pr-2">{assetFilter.header("produced")}</th><th className="py-2">Action</th></tr></thead>
            <tbody>{assetFilter.rows.map((asset: any) => <tr key={asset.id} className="border-b border-border"><td className="py-3 pr-3"><p className="font-semibold text-foreground">{asset.asset_no}</p><p className="text-xs text-muted-foreground">{asset.qr_value}</p>{asset.current_job_card_id ? <p className="mt-1 text-xs font-medium text-signal-cyan-ink">{asset.current_job_card_id} · {asset.current_stage_type || "Assigned"}</p> : null}</td><td className="py-3 pr-3">{asset.definition_name}<p className="text-xs text-muted-foreground">{CATEGORY_LABELS[asset.category] || asset.category}</p></td><td className="py-3 pr-3"><span className={`rounded-full border px-2 py-1 text-[11px] font-semibold ${assetStatusClass(asset.status)}`}>{asset.status}</span></td><td className="py-3 pr-3 text-muted-foreground">{asset.location_label || "-"}</td><td className="py-3 pr-3 font-semibold">V{asset.grind_version || 0}</td><td className="py-3 pr-3">{Number(asset.produced_qty || 0).toLocaleString("en-IN")}</td><td className="py-3"><div className="flex flex-wrap gap-1.5"><Button size="sm" variant="ghost" onClick={() => setSelectedAssetId(asset.id)}><Eye className="mr-1 h-3.5 w-3.5" />Details / label</Button>{asset.status !== "SCRAP" ? <Button size="sm" variant="ghost" onClick={() => { setActionForm({ job_card_id: "", stage_type: "PROCESS", location_id: asset.location_id || "", value: "" }); setActionDialog({ kind: "move", asset }) }}><MapPin className="mr-1 h-3.5 w-3.5" />Move</Button> : null}{asset.status === "AVAILABLE" ? <><Button size="sm" variant="outline" onClick={() => { setActionForm({ job_card_id: "", stage_type: "PROCESS", location_id: "", value: "" }); setActionDialog({ kind: "issue", asset }) }}>Issue</Button><Button size="sm" variant="outline" onClick={() => action(maintainMutation, asset)}>Maintain</Button><Button size="sm" variant="outline" onClick={() => action(grindingOutMutation, asset)}>Rework / Grinding out</Button><Button size="sm" variant="outline" onClick={() => action(scrapMutation, asset)}>Scrap</Button></> : null}{asset.status === "ISSUED" ? <Button size="sm" variant="outline" onClick={() => action(returnMutation, asset)}>Return</Button> : null}{asset.status === "MAINTENANCE" ? <><Button size="sm" variant="outline" onClick={() => action(maintenanceCompleteMutation, asset)}>Complete maintenance</Button><Button size="sm" variant="outline" onClick={() => action(grindingOutMutation, asset)}>Send for rework / grinding</Button></> : null}{asset.status === "GRINDING_OUT" ? <Button size="sm" variant="outline" onClick={() => action(grindingReturnMutation, asset)}>Return from rework</Button> : null}</div></td></tr>)}</tbody>
          </table>
        </div>
        <ColumnFilterSummary shown={assetFilter.rows.length} total={(assets as any[]).length} activeCount={assetFilter.activeCount} sorted={Boolean(assetFilter.sorted)} onClear={assetFilter.clearAll} />
      </section>

      <Dialog open={isReceiveOpen} onOpenChange={setIsReceiveOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader><DialogTitle>Inward physical tool</DialogTitle><DialogDescription>This creates a GRN-style receipt and one QR asset per quantity at the selected Location Master position.</DialogDescription></DialogHeader>
          <form onSubmit={receive} className="space-y-4">
            <div className="rounded-xl border border-signal-cyan-line bg-signal-cyan-soft px-3 py-3 text-sm"><p className="font-semibold text-signal-cyan-ink">{receiveForm.definition_name}</p><p className="mt-1 text-xs text-signal-cyan-ink">{CATEGORY_LABELS[receiveForm.category] || receiveForm.category}</p></div>
            <div className="grid gap-3 sm:grid-cols-2"><label className="space-y-1 text-sm font-medium">Receipt date<input type="date" required value={receiveForm.receipt_date} onChange={(event) => setReceiveForm({ ...receiveForm, receipt_date: event.target.value })} className="h-10 w-full rounded-lg border border-border px-3" /></label><label className="space-y-1 text-sm font-medium">Quantity<input type="number" min="1" max="500" required value={receiveForm.quantity} onChange={(event) => setReceiveForm({ ...receiveForm, quantity: event.target.value })} className="h-10 w-full rounded-lg border border-border px-3" /></label></div>
            <div className="grid gap-3 sm:grid-cols-2"><label className="space-y-1 text-sm font-medium">Supplier<input value={receiveForm.supplier_name || ""} onChange={(event) => setReceiveForm({ ...receiveForm, supplier_name: event.target.value })} className="h-10 w-full rounded-lg border border-border px-3" /></label><label className="space-y-1 text-sm font-medium">Receipt / GRN no<input value={receiveForm.receipt_no || ""} onChange={(event) => setReceiveForm({ ...receiveForm, receipt_no: event.target.value })} placeholder="Auto-generated if blank" className="h-10 w-full rounded-lg border border-border px-3" /></label></div>
            <label className="space-y-1 text-sm font-medium">Location Master position<select required value={receiveForm.location_id} onChange={(event) => setReceiveForm({ ...receiveForm, location_id: event.target.value })} className="h-10 w-full rounded-lg border border-border px-3"><option value="">Select location</option>{(locations as any[]).map((location) => <option key={location.id} value={location.id}>{[location.code, location.warehouse, location.zone, location.bin].filter(Boolean).join(" · ")}</option>)}</select></label>
            <DialogFooter><Button type="button" variant="outline" onClick={() => setIsReceiveOpen(false)}>Cancel</Button><Button type="submit" disabled={receiveMutation.isPending || writeBlocked}><PackagePlus className="mr-2 h-4 w-4" />Post inward</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(actionDialog)} onOpenChange={(open) => !open && setActionDialog(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{actionDialog?.kind === "edit-option" ? "Edit dropdown value" : actionDialog?.kind === "move" ? "Move physical tool" : "Issue physical tool"}</DialogTitle>
            <DialogDescription>{actionDialog?.kind === "edit-option" ? "This changes the master option for future tool definitions and spec sheets." : actionDialog?.kind === "move" ? `Move ${actionDialog?.asset?.asset_no || "the physical asset"} to a Location Master position.` : `Assign ${actionDialog?.asset?.asset_no || "the scanned asset"} to a job card before production starts.`}</DialogDescription>
          </DialogHeader>
          <form onSubmit={submitActionDialog} className="space-y-4">
            {actionDialog?.kind === "edit-option" ? (
              <><label className="space-y-1 text-sm font-medium">Value<Input autoFocus value={actionForm.value} onChange={(event) => setActionForm({ ...actionForm, value: event.target.value })} /></label><label className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium"><input type="checkbox" checked={actionForm.active !== false} onChange={(event) => setActionForm({ ...actionForm, active: event.target.checked })} />Active in dropdowns</label></>
            ) : actionDialog?.kind === "move" ? (
              <label className="space-y-1 text-sm font-medium">Location Master position<select required value={actionForm.location_id} onChange={(event) => setActionForm({ ...actionForm, location_id: event.target.value })} className="h-10 w-full rounded-lg border border-border bg-card px-3 text-sm"><option value="">Select location</option>{(locations as any[]).map((location) => <option key={location.id} value={location.id}>{[location.code, location.warehouse, location.zone, location.bin].filter(Boolean).join(" · ")}</option>)}</select></label>
            ) : (
              <>
                <label className="space-y-1 text-sm font-medium">Job card<select autoFocus required value={actionForm.job_card_id} onChange={(event) => setActionForm({ ...actionForm, job_card_id: event.target.value })} className="h-10 w-full rounded-lg border border-border bg-card px-3 text-sm"><option value="">Select released job card</option>{jobCards.map((job: any) => <option key={job.id} value={job.id}>{job.job_card_ref || job.job_card_no || String(job.id).slice(0, 8)} · {job.customer_name || job.product_name || job.status || "Production"}</option>)}</select></label>
                <label className="space-y-1 text-sm font-medium">Stage<select required value={actionForm.stage_type} onChange={(event) => setActionForm({ ...actionForm, stage_type: event.target.value })} className="h-10 w-full rounded-lg border border-border bg-card px-3 text-sm"><option value="SLITTING">Slitting</option><option value="WINDER">Winder</option><option value="OVEN">Oven</option><option value="PROCESS">Process</option><option value="PACKING">Packing</option><option value="QC">QC</option></select></label>
              </>
            )}
            <DialogFooter><Button type="button" variant="outline" onClick={() => setActionDialog(null)}>Cancel</Button><Button type="submit" disabled={updateOptionMutation.isPending || issueMutation.isPending || moveMutation.isPending}>Save</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(selectedAssetId)} onOpenChange={(open) => !open && setSelectedAssetId("")}>
        <DialogContent className="max-w-3xl">
          <DialogHeader><DialogTitle>Physical tool trace</DialogTitle><DialogDescription>Print the permanent QR label and review every inward, movement, issue, use, return, grinding, maintenance, and scrap event.</DialogDescription></DialogHeader>
          {selectedAssetQuery.isLoading ? <p className="py-8 text-sm text-muted-foreground">Loading tool history...</p> : selectedAssetQuery.data?.asset ? <div className="grid gap-5 md:grid-cols-[260px_minmax(0,1fr)]">
            <div className="rounded-xl border border-border p-4 text-center" data-tool-label-qr><p className="text-[12px] font-semibold text-muted-foreground">Physical tool</p><p className="mt-2 text-xl font-bold text-foreground">{selectedAssetQuery.data.asset.asset_no}</p><p className="mt-1 text-sm text-muted-foreground">{selectedAssetQuery.data.asset.definition_name}</p><div className="my-4 flex justify-center"><QRCodeSVG value={buildScanUrl(selectedAssetQuery.data.asset.qr_value || `hariom://tool/${selectedAssetQuery.data.asset.asset_no}`)} size={164} level="M" /></div><Button className="mt-4 w-full" type="button" onClick={() => printAssetLabel(selectedAssetQuery.data.asset)}><Printer className="mr-2 h-4 w-4" />Print QR label</Button></div>
            <div className="max-h-[460px] overflow-y-auto pr-1"><div className="mb-3 grid grid-cols-2 gap-2 text-sm"><div className="rounded-lg bg-muted p-3"><p className="text-xs text-muted-foreground">Status</p><p className="font-semibold">{selectedAssetQuery.data.asset.status}</p></div><div className="rounded-lg bg-muted p-3"><p className="text-xs text-muted-foreground">Location</p><p className="font-semibold">{selectedAssetQuery.data.asset.location_label || "-"}</p></div></div><div className="space-y-2">{(selectedAssetQuery.data.events || []).map((event: any) => <div key={event.id} className="rounded-lg border border-border px-3 py-2"><div className="flex justify-between gap-3"><p className="text-sm font-semibold text-foreground">{event.event_type}</p><p className="text-xs text-muted-foreground">{formatDate(event.event_at)}</p></div><p className="mt-1 text-xs text-muted-foreground">{[event.job_card_id, event.stage_type, event.grind_version !== null ? `V${event.grind_version}` : "", event.actor].filter(Boolean).join(" · ") || "System lifecycle event"}</p>{event.good_qty || event.scrap_qty ? <p className="mt-1 text-xs text-muted-foreground">Good {Number(event.good_qty || 0).toLocaleString("en-IN")} · Scrap {Number(event.scrap_qty || 0).toLocaleString("en-IN")}</p> : null}</div>)}</div></div>
          </div> : writeBlocked ? <p role="status" className="py-8 text-sm text-muted-foreground">A tool&apos;s history and label open for one plant at a time. Pick the tool&apos;s plant at the top.</p> : <p className="py-8 text-sm text-signal-rose-ink">Tool details could not be loaded.</p>}
        </DialogContent>
      </Dialog>

      <Dialog open={isScanOpen} onOpenChange={setIsScanOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Scan physical tool QR</DialogTitle>
            <DialogDescription>Point the camera at the label. The matching asset will be loaded into the ledger search.</DialogDescription>
          </DialogHeader>
          <div className="overflow-hidden rounded-2xl border border-border bg-foreground">
            <video ref={setScanVideo} muted playsInline className="aspect-square w-full object-cover" />
          </div>
          {scanError ? <p className="rounded-xl border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-sm text-signal-amber-ink">{scanError}</p> : null}
          <p className="text-xs leading-5 text-muted-foreground">You can also close this window and paste the QR value into the search field. QR values are searchable even when the printed label is scanned from a different device.</p>
          <DialogFooter><Button type="button" variant="outline" onClick={() => setIsScanOpen(false)}>Close</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      <section className="rounded-[1.7rem] border border-border bg-card p-5 shadow-sm">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <p className="text-[11.5px] font-semibold text-muted-foreground">Ledger</p>
            <h2 className="mt-1 text-lg font-semibold tracking-tight text-foreground">Recent Tool Events</h2>
          </div>
          <Link href="/reports/tooling" className="text-sm font-semibold text-signal-cyan-ink hover:underline">
            Open report
          </Link>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border text-left text-[12px] font-semibold text-muted-foreground">
                <th className="py-2 pr-3">Time</th>
                <th className="py-2 pr-3">Tool</th>
                <th className="py-2 pr-3">Event</th>
                <th className="py-2 pr-3">Source</th>
                <th className="py-2 pr-3">Reference</th>
              </tr>
            </thead>
            <tbody>
              {(logs as any[]).slice(0, 12).map((log) => (
                <tr key={log.id} className="border-b border-border">
                  <td className="py-2 pr-3 text-muted-foreground">{formatDate(log.created_at)}</td>
                  <td className="py-2 pr-3 font-medium text-foreground">{log.tool_name}</td>
                  <td className="py-2 pr-3 text-muted-foreground">{log.event_type}</td>
                  <td className="py-2 pr-3 text-muted-foreground">{log.source_type}</td>
                  <td className="py-2 pr-3 text-muted-foreground">{log.source_ref || log.source_id || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <Dialog open={Boolean(editTool)} onOpenChange={(open) => !open && setEditTool(null)}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>Edit Tooling Master</DialogTitle>
            <DialogDescription>Changes affect future spec sheet dropdown selections only.</DialogDescription>
          </DialogHeader>
          <ToolForm initialData={editTool} onSubmit={handleEdit} onCancel={() => setEditTool(null)} />
        </DialogContent>
      </Dialog>
    </div>
  )
}
