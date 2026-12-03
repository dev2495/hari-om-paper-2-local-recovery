"use client"

import { useEffect, useMemo, useState } from "react"
import Link from "next/link"
import {
  Building2,
  CheckCircle2,
  Factory,
  Hash,
  Info,
  Loader2,
  RotateCcw,
  Save,
  Users2,
  Wrench,
} from "lucide-react"

import { numberSeriesApi, type NumberSeriesItem } from "@/lib/api"
import { useAuth } from "@/context/AuthContext"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Badge } from "@/components/ui/badge"

const GROUP_ORDER = [
  "Sales & Production",
  "Purchase & Inward",
  "Labels & Tracking",
  "Stores & Gate",
  "Dispatch & Transport",
]

const RESET_OPTIONS: Array<{ value: NumberSeriesItem["reset_period"]; label: string }> = [
  { value: "MONTHLY", label: "Monthly (1st of month)" },
  { value: "FINANCIAL_YEAR", label: "Financial Year (1 Apr)" },
  { value: "YEARLY", label: "Calendar Year (1 Jan)" },
  { value: "DAILY", label: "Daily" },
  { value: "CONTINUOUS", label: "Continuous (never reset)" },
]

const SEPARATOR_OPTIONS = [
  { value: "/", label: "Slash  /" },
  { value: "-", label: "Hyphen  -" },
  { value: " ", label: "Space" },
  { value: "", label: "None" },
]

type DraftRow = {
  prefix: string
  separator: string
  reset_period: NumberSeriesItem["reset_period"]
  include_year: boolean
  include_month: boolean
  include_day: boolean
  padding: number
  next_number: number
}

function previewDraft(seriesKey: string, draft: DraftRow): string {
  const now = new Date()
  const yy = String(now.getFullYear()).slice(-2)
  const mm = String(now.getMonth() + 1).padStart(2, "0")
  const dd = String(now.getDate()).padStart(2, "0")
  const fyStart = now.getMonth() + 1 >= 4 ? now.getFullYear() : now.getFullYear() - 1
  const fy = String(fyStart).slice(-2)
  const pad = Math.max(1, Math.min(6, Number(draft.padding) || 2))
  const seqNum = Math.max(1, Number(draft.next_number) || 1)
  const seqStr = pad > 1 ? String(seqNum).padStart(pad, "0") : String(seqNum)
  const sep = draft.separator ?? "/"
  const pfx = (draft.prefix || "").trim().toUpperCase()

  if (seriesKey === "FG_BOX") {
    return `${pfx || "B"}261201${sep}${seqStr}`
  }

  const parts: string[] = []
  if (pfx) parts.push(pfx)
  if (draft.include_year && draft.include_month && draft.include_day) {
    parts.push(`${yy}${mm}${dd}`)
  } else {
    if (draft.include_year) {
      parts.push(draft.reset_period === "FINANCIAL_YEAR" ? fy : yy)
    }
    if (draft.include_month) parts.push(mm)
    if (draft.include_day) parts.push(dd)
  }
  parts.push(seqStr)
  return parts.join(sep)
}

function toDraft(item: NumberSeriesItem): DraftRow {
  return {
    prefix: item.prefix ?? "",
    separator: item.separator ?? "/",
    reset_period: item.reset_period,
    include_year: Boolean(item.include_year),
    include_month: Boolean(item.include_month),
    include_day: Boolean(item.include_day),
    padding: Number(item.padding) || 2,
    next_number: Number(item.next_number) || 1,
  }
}

function isDirty(item: NumberSeriesItem, draft?: DraftRow): boolean {
  if (!draft) return false
  return (
    (draft.prefix || "").trim().toUpperCase() !== (item.prefix || "").trim().toUpperCase() ||
    draft.separator !== item.separator ||
    draft.reset_period !== item.reset_period ||
    draft.include_year !== Boolean(item.include_year) ||
    draft.include_month !== Boolean(item.include_month) ||
    draft.include_day !== Boolean(item.include_day) ||
    Number(draft.padding) !== Number(item.padding) ||
    Number(draft.next_number) !== Number(item.next_number)
  )
}

function SystemSetupNav() {
  const items = [
    { href: "/system/users", label: "Users", icon: Users2 },
    { href: "/system/plants", label: "Plants", icon: Building2 },
    { href: "/system/number-series", label: "Number series", icon: Hash },
    { href: "/system/machines", label: "Machines", icon: Factory },
    { href: "/system/scheduler", label: "Background jobs", icon: Wrench },
  ]

  return (
    <section className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card/85 p-2 shadow-lg shadow-slate-900/5">
      {items.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          className={`inline-flex min-h-11 items-center gap-2 rounded-full px-4 py-2 text-sm font-semibold transition sm:min-h-0 ${
            item.href === "/system/number-series"
              ? "bg-primary text-primary-foreground"
              : "text-muted-foreground hover:bg-muted"
          }`}
        >
          <item.icon className="h-4 w-4" />
          {item.label}
        </Link>
      ))}
    </section>
  )
}

export default function NumberSeriesPage() {
  const { user, activeRole, activePlant } = useAuth()
  const plantId = activePlant && activePlant !== "ALL" ? activePlant : undefined
  const viewerRoles = useMemo(
    () => new Set([user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[]),
    [user, activeRole],
  )
  const canEdit = viewerRoles.has("Owner") || viewerRoles.has("Admin")

  const [items, setItems] = useState<NumberSeriesItem[]>([])
  const [drafts, setDrafts] = useState<Record<string, DraftRow>>({})
  const [loading, setLoading] = useState(true)
  const [savingKey, setSavingKey] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null)
  const toast = {
    success: (text: string) => setNotice({ tone: "ok", text }),
    error: (text: string) => setNotice({ tone: "err", text }),
  }

  const load = async () => {
    setLoading(true)
    setError("")
    try {
      const res = await numberSeriesApi.list(plantId)
      const list = Array.isArray(res.data?.items) ? res.data.items : []
      setItems(list)
      const nextDrafts: Record<string, DraftRow> = {}
      for (const row of list) {
        nextDrafts[row.series_key] = toDraft(row)
      }
      setDrafts(nextDrafts)
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || "Failed to load number series.")
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plantId])

  const grouped = useMemo(() => {
    const map = new Map<string, NumberSeriesItem[]>()
    for (const group of GROUP_ORDER) map.set(group, [])
    for (const item of items) {
      const g = item.group_name || "Other"
      if (!map.has(g)) map.set(g, [])
      map.get(g)!.push(item)
    }
    return Array.from(map.entries()).filter(([, list]) => list.length > 0)
  }, [items])

  const updateField = <K extends keyof DraftRow>(key: string, field: K, value: DraftRow[K]) => {
    setDrafts((prev) => ({
      ...prev,
      [key]: { ...prev[key], [field]: value },
    }))
  }

  const resetRow = (item: NumberSeriesItem) => {
    setDrafts((prev) => ({
      ...prev,
      [item.series_key]: toDraft(item),
    }))
  }

  const saveRow = async (item: NumberSeriesItem) => {
    const draft = drafts[item.series_key]
    if (!draft) return
    setSavingKey(item.series_key)
    try {
      const res = await numberSeriesApi.update(
        item.series_key,
        {
          prefix: draft.prefix.trim().toUpperCase(),
          separator: draft.separator,
          reset_period: draft.reset_period,
          include_year: draft.include_year,
          include_month: draft.include_month,
          include_day: draft.include_day,
          padding: Number(draft.padding) || 2,
          next_number: Math.max(1, Number(draft.next_number) || 1),
        },
        plantId,
      )
      const updated = res.data
      setItems((prev) => prev.map((r) => (r.series_key === updated.series_key ? updated : r)))
      setDrafts((prev) => ({ ...prev, [updated.series_key]: toDraft(updated) }))
      toast.success(`${updated.label} updated — next number: ${updated.preview}`)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || err?.message || `Could not save ${item.label}`)
    } finally {
      setSavingKey(null)
    }
  }

  return (
    <div className="mx-auto max-w-7xl space-y-6 pb-16">
      <SystemSetupNav />

      <header className="flex flex-col gap-3 rounded-2xl border border-border bg-card p-6 shadow-sm sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Hash className="h-5 w-5 text-primary" />
            <h1 className="text-2xl font-bold tracking-tight text-foreground">Document &amp; Serial Number Series</h1>
          </div>
          <p className="text-sm text-muted-foreground">
            Customize prefixes, date format, restart cadence (monthly, financial year, daily, continuous), padding, and
            next sequence for every document and sticker series in this plant.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
            <RotateCcw className="mr-1.5 h-4 w-4" />
            Refresh
          </Button>
        </div>
      </header>

      <div className="flex items-start gap-3 rounded-xl border border-sky-200/80 bg-sky-50/70 px-4 py-3 text-sm text-sky-950 dark:border-sky-900/60 dark:bg-sky-950/30 dark:text-sky-100">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" />
        <div className="space-y-0.5">
          <p className="font-medium">Safe live editing — never rewrites past documents</p>
          <p className="text-xs text-sky-900/80 dark:text-sky-200/80">
            Changes apply starting from the very next document created. Job Cards default to{" "}
            <code className="rounded bg-white/80 px-1 py-0.5 font-mono text-[11px] dark:bg-slate-900">YY/MM/NN</code>{" "}
            (restarts at 01 every month; splits add <code className="font-mono">-A</code>,{" "}
            <code className="font-mono">-B</code>), and Sales Orders default to{" "}
            <code className="rounded bg-white/80 px-1 py-0.5 font-mono text-[11px] dark:bg-slate-900">SO/YY/MM/NN</code>{" "}
            monthly. All series start cleanly at <code className="font-mono">1</code> after go-live reset.
          </p>
        </div>
      </div>

      {error ? (
        <div className="rounded-xl border border-rose-300 bg-rose-50 p-4 text-sm text-rose-800">{error}</div>
      ) : null}
      {notice ? (
        <div
          className={`flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-sm font-medium ${
            notice.tone === "ok"
              ? "border-emerald-300 bg-emerald-50 text-emerald-900"
              : "border-rose-300 bg-rose-50 text-rose-900"
          }`}
        >
          <span>{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-xs underline">
            Dismiss
          </button>
        </div>
      ) : null}

      {loading ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-border bg-card py-16 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          Loading number series…
        </div>
      ) : (
        <div className="space-y-6">
          {grouped.map(([groupName, rows]) => (
            <section key={groupName} className="overflow-hidden rounded-2xl border border-border bg-card shadow-sm">
              <div className="flex items-center justify-between border-b border-border bg-muted/40 px-5 py-3">
                <h2 className="text-sm font-semibold uppercase tracking-wide text-foreground">{groupName}</h2>
                <Badge variant="secondary" className="text-xs font-medium">
                  {rows.length} series
                </Badge>
              </div>

              <div className="divide-y divide-border">
                {rows.map((item) => {
                  const draft = drafts[item.series_key] || toDraft(item)
                  const dirty = isDirty(item, draft)
                  const saving = savingKey === item.series_key
                  const livePreview = previewDraft(item.series_key, draft)
                  const isFgBox = item.series_key === "FG_BOX"

                  return (
                    <div
                      key={item.series_key}
                      className={`grid gap-4 px-5 py-4 transition lg:grid-cols-12 lg:items-center ${
                        dirty ? "bg-amber-50/40 dark:bg-amber-950/15" : ""
                      }`}
                    >
                      {/* Label & description */}
                      <div className="space-y-1 lg:col-span-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-foreground">{item.label}</span>
                          {dirty ? (
                            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                              Unsaved
                            </span>
                          ) : null}
                        </div>
                        <p className="text-xs leading-relaxed text-muted-foreground">{item.description}</p>
                        <div className="flex items-center gap-2 pt-1">
                          <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                            Next preview:
                          </span>
                          <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-mono text-xs font-bold text-emerald-900 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-200">
                            <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                            {livePreview}
                          </span>
                        </div>
                      </div>

                      {/* Editable controls */}
                      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:col-span-7 lg:grid-cols-6">
                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                            Prefix
                          </span>
                          <Input
                            value={draft.prefix}
                            disabled={!canEdit || saving}
                            placeholder="(none)"
                            maxLength={25}
                            onChange={(e) => updateField(item.series_key, "prefix", e.target.value.toUpperCase())}
                            className="h-9 font-mono text-xs uppercase"
                          />
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                            Separator
                          </span>
                          <select
                            value={draft.separator}
                            disabled={!canEdit || saving}
                            onChange={(e) => updateField(item.series_key, "separator", e.target.value)}
                            className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs font-medium text-foreground shadow-sm focus:outline-none focus:ring-2 focus:ring-ring"
                          >
                            {SEPARATOR_OPTIONS.map((opt) => (
                              <option key={opt.label} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>

                        <label className="col-span-2 space-y-1 sm:col-span-1 lg:col-span-2">
                          <span className="block text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                            Reset cadence
                          </span>
                          <select
                            value={draft.reset_period}
                            disabled={!canEdit || saving || isFgBox}
                            onChange={(e) =>
                              updateField(
                                item.series_key,
                                "reset_period",
                                e.target.value as NumberSeriesItem["reset_period"],
                              )
                            }
                            className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs font-medium text-foreground shadow-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-60"
                          >
                            {RESET_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                            Digits
                          </span>
                          <Input
                            type="number"
                            min={1}
                            max={6}
                            value={draft.padding}
                            disabled={!canEdit || saving}
                            onChange={(e) =>
                              updateField(item.series_key, "padding", Math.max(1, Math.min(6, Number(e.target.value) || 1)))
                            }
                            className="h-9 font-mono text-xs"
                          />
                        </label>

                        <label className="space-y-1">
                          <span className="block text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                            Next #
                          </span>
                          <Input
                            type="number"
                            min={1}
                            max={999999}
                            value={draft.next_number}
                            disabled={!canEdit || saving || isFgBox}
                            onChange={(e) =>
                              updateField(item.series_key, "next_number", Math.max(1, Number(e.target.value) || 1))
                            }
                            className="h-9 font-mono text-xs"
                          />
                        </label>

                        {!isFgBox ? (
                          <div className="col-span-2 flex flex-wrap items-center gap-3 pt-1 sm:col-span-3 lg:col-span-6">
                            <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                              Include in code:
                            </span>
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-foreground">
                              <input
                                type="checkbox"
                                checked={draft.include_year}
                                disabled={!canEdit || saving}
                                onChange={(e) => updateField(item.series_key, "include_year", e.target.checked)}
                                className="h-3.5 w-3.5 rounded border-input"
                              />
                              Year (YY)
                            </label>
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-foreground">
                              <input
                                type="checkbox"
                                checked={draft.include_month}
                                disabled={!canEdit || saving}
                                onChange={(e) => updateField(item.series_key, "include_month", e.target.checked)}
                                className="h-3.5 w-3.5 rounded border-input"
                              />
                              Month (MM)
                            </label>
                            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-foreground">
                              <input
                                type="checkbox"
                                checked={draft.include_day}
                                disabled={!canEdit || saving}
                                onChange={(e) => updateField(item.series_key, "include_day", e.target.checked)}
                                className="h-3.5 w-3.5 rounded border-input"
                              />
                              Day (DD)
                            </label>
                          </div>
                        ) : null}
                      </div>

                      {/* Actions */}
                      <div className="flex items-center justify-end gap-2 lg:col-span-2">
                        {canEdit ? (
                          <>
                            {dirty ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={saving}
                                onClick={() => resetRow(item)}
                              >
                                Reset
                              </Button>
                            ) : null}
                            <Button
                              type="button"
                              size="sm"
                              disabled={!dirty || saving}
                              onClick={() => void saveRow(item)}
                            >
                              {saving ? (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Save className="mr-1.5 h-3.5 w-3.5" />
                              )}
                              Save
                            </Button>
                          </>
                        ) : (
                          <span className="text-xs text-muted-foreground">Owner / Admin only</span>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  )
}
