"use client"

/**
 * Settings › Job card layout (30 Nov 2026, plan section 9, owner decision 5). Owner and Admin, per plant.
 * The printed job card is made of fixed blocks with options (never a free drawing), so it always fits one A4
 * sheet front and back with the QR, Hindi and English in place. Every save is a new version with who and when;
 * cards print with the version live at print time. "All plants" shows each plant's live layout, read only.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowLeft, ArrowRight, ExternalLink, History, Minus, Plus, RotateCcw, Save } from "lucide-react"
import { useEffect, useMemo, useState, type ReactNode } from "react"

import JobCardDocument from "@/components/production/JobCardDocument"
import { Field, MessageBar, WorkPanel, fieldClass, primaryButton, secondaryButton } from "@/components/procurement/procurement-shell"
import { PageHeader } from "@/components/workspace/page-header"
import { useAuth } from "@/context/AuthContext"
import { productionApi } from "@/lib/api"
import {
  BACK_BLOCK_LABELS,
  BACK_BLOCK_ORDER,
  HEADER_FIELD_LABELS,
  HEADER_FIELD_ORDER,
  LABEL_MAX,
  ROW_LIMITS,
  boxAlign,
  boxBold,
  boxSize,
  boxWrite,
  cleanBox,
  fitsOneSheet,
  jobCardLayoutApi,
  maxRowsFor,
  withDefaults,
  writeLayoutDraft,
  type BackBlock,
  type BoxAlign,
  type BoxSize,
  type BoxWrite,
  type HeaderBox,
  type HeaderField,
  type JobCardLayoutConfig,
  type JobCardLayoutVersion,
} from "@/lib/job-card-layout"
import { displayPlantScope } from "@/lib/plant-scope"
import { dayText, errorText, who } from "@/lib/stock-format"
import { cn } from "@/lib/utils"

type Choice<T extends string> = { value: T; label: string }
const SIZE_CHOICES: Choice<BoxSize>[] = [{ value: "S", label: "Size S" }, { value: "M", label: "Size M" }, { value: "L", label: "Size L" }, { value: "XL", label: "Size XL" }]
const WRITE_CHOICES: Choice<BoxWrite>[] = [{ value: "NONE", label: "No space" }, { value: "SMALL", label: "Space S" }, { value: "LARGE", label: "Space L" }]
const ALIGN_CHOICES: (Choice<BoxAlign> & { short: string })[] = [{ value: "LEFT", label: "Left", short: "L" }, { value: "CENTER", label: "Centre", short: "C" }, { value: "RIGHT", label: "Right", short: "R" }]

function Segmented<T extends string>({ label, value, choices, onChange, disabled }: { label: string; value: T; choices: Choice<T>[]; onChange: (value: T) => void; disabled?: boolean }) {
  return (
    <div role="group" aria-label={label} className="inline-flex shrink-0 overflow-hidden rounded-lg border border-border">
      {choices.map((choice) => (
        <button
          key={choice.value}
          type="button"
          aria-pressed={value === choice.value}
          disabled={disabled}
          onClick={() => onChange(choice.value)}
          className={cn(
            "min-h-9 border-r border-border px-3 text-[12.5px] font-semibold last:border-r-0 max-sm:min-h-11",
            value === choice.value ? "bg-foreground text-background" : "bg-card text-foreground hover:bg-muted",
          )}
        >
          {choice.label}
        </button>
      ))}
    </div>
  )
}

function OptionRow({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 py-2.5 last:border-b-0">
      <div className="min-w-0">
        <p className="text-[13px] font-semibold text-foreground">{label}</p>
        {hint ? <p className="text-[12px] text-muted-foreground">{hint}</p> : null}
      </div>
      {children}
    </div>
  )
}

function versionLine(row: JobCardLayoutVersion | undefined) {
  if (!row) return ""
  if (!row.stored) return `v${row.version} · the standard (Client design, Nov 2026), not changed yet`
  return `v${row.version} · live since ${dayText(row.created_at)}, by ${who(row.created_by_name || row.created_by || "")}`
}

const STAGE_WORD = { winder: "Winder", oven: "Oven", process: "Process line" } as const

export default function JobCardLayoutPage() {
  const { activePlant } = useAuth()
  const client = useQueryClient()
  const concrete = Boolean(activePlant && activePlant !== "ALL")
  const page = useQuery({ queryKey: ["job-card-layout", activePlant], queryFn: () => jobCardLayoutApi.get(), enabled: Boolean(activePlant) })
  const [showVersions, setShowVersions] = useState(false)
  const versions = useQuery({ queryKey: ["job-card-layout-versions", activePlant], queryFn: () => jobCardLayoutApi.versions(), enabled: concrete && showVersions })
  const cards = useQuery({
    queryKey: ["job-card-layout-preview-cards", activePlant],
    queryFn: async () => {
      const { data } = await productionApi.getPlanningJobCards({ limit: 30 })
      return (Array.isArray(data) ? data : data?.items || []) as any[]
    },
    enabled: concrete,
  })
  const live = page.data?.live
  const [draft, setDraft] = useState<JobCardLayoutConfig | null>(null)
  const [presetKey, setPresetKey] = useState<string | null>(null)
  const [note, setNote] = useState("")
  const [notice, setNotice] = useState<{ tone: "success" | "error" | "info"; text: string } | null>(null)
  const [showReset, setShowReset] = useState(false)
  const [cardId, setCardId] = useState("")
  const [dragFrom, setDragFrom] = useState<number | null>(null)

  useEffect(() => {
    if (!live) return
    setDraft(withDefaults(live.config))
    setPresetKey(null)
    setNote("")
  }, [live])
  useEffect(() => {
    if (!cardId && cards.data?.length) setCardId(String(cards.data[0].id))
  }, [cards.data, cardId])
  useEffect(() => {
    setCardId("")
    setNotice(null)
  }, [activePlant])

  const liveConfig = useMemo(() => (live ? withDefaults(live.config) : null), [live])
  const changed = Boolean(draft && liveConfig && JSON.stringify(draft) !== JSON.stringify(liveConfig))
  const nextVersion = (live?.version || 1) + 1

  const save = useMutation({
    mutationFn: () => jobCardLayoutApi.save({ config: draft as JobCardLayoutConfig, base_version: live?.version || 1, preset_key: presetKey, note: note.trim() || undefined }),
    onSuccess: (result) => {
      setNotice({ tone: "success", text: `Saved as v${result.live.version}. Every card printed from now on uses it.${result.notes.length ? ` ${result.notes.join(" ")}` : ""}` })
      client.invalidateQueries({ queryKey: ["job-card-layout"] })
      client.invalidateQueries({ queryKey: ["job-card-layout-versions"] })
      client.invalidateQueries({ queryKey: ["job-card-print-facts"] })
    },
    onError: (error) => setNotice({ tone: "error", text: errorText(error) }),
  })

  const update = (patch: Partial<JobCardLayoutConfig>) => {
    if (!draft) return
    setDraft(withDefaults({ ...draft, ...patch }))
  }
  const setBox = (index: number, field: HeaderField, label?: string) => {
    if (!draft) return
    // A new field keeps the box's text options; its own label is cleared unless it is a blank box.
    const header = draft.header.map((box, at) => (at === index ? cleanBox({ ...box, field, label: field === "blank" && label ? label.slice(0, LABEL_MAX) : undefined, write: undefined }) : box))
    update({ header })
  }
  // Text options per box (client 8 Dec 2026): size, alignment, bold, writing space and its own label.
  const patchBox = (index: number, patch: Partial<HeaderBox>) => {
    if (!draft) return
    update({ header: draft.header.map((box, at) => (at === index ? cleanBox({ ...box, ...patch }) : box)) })
  }
  const patchAllBoxes = (patch: Partial<HeaderBox>) => {
    if (!draft) return
    update({ header: draft.header.map((box) => cleanBox({ ...box, ...patch })) })
  }
  const moveBox = (from: number, to: number) => {
    if (!draft || to < 0 || to >= draft.header.length || from === to) return
    const header = [...draft.header]
    const [box] = header.splice(from, 1)
    header.splice(to, 0, box)
    update({ header })
  }
  const setRows = (stage: "winder" | "oven" | "process", value: number) => {
    if (!draft) return
    const top = maxRowsFor(draft, stage)
    update({ rows: { ...draft.rows, [stage]: Math.max(ROW_LIMITS[stage][0], Math.min(top, value)) } })
  }
  const toggleBlock = (block: BackBlock) => {
    if (!draft) return
    if (block === "dispatch") {
      update({ dispatch: draft.dispatch === "BACK" ? "OFF" : "BACK" })
      return
    }
    update({ back_blocks: { ...draft.back_blocks, [block]: !draft.back_blocks[block] } })
  }
  const loadPreset = (key: string) => {
    const preset = page.data?.presets.find((row) => row.key === key)
    if (!preset) return
    setDraft(withDefaults(preset.config))
    setPresetKey(key)
    setShowReset(false)
    setNotice({ tone: "info", text: `${preset.name} loaded. Check the preview, then save it as v${nextVersion}.` })
  }
  const previewPdf = () => {
    if (!draft || !activePlant || !cardId) return
    writeLayoutDraft(activePlant, draft, live?.version || 1)
    window.open(`/production/job-cards/${encodeURIComponent(cardId)}/print?layout=draft`, "_blank", "noopener")
  }

  const plantName = displayPlantScope(activePlant, "")
  const previewCard = cards.data?.find((row) => String(row.id) === cardId)

  return (
    <div className="min-w-0 space-y-5" data-testid="job-card-layout-page">
      <PageHeader
        title="Job card layout"
        description="How this plant's job card prints: header boxes, reading rows, the Combination box, dispatch and the back page. Each save is a new version; the card always fits one A4 sheet front and back."
      />
      {page.isError ? <MessageBar tone="error">The layout could not load: {errorText(page.error)}</MessageBar> : null}
      {page.isLoading ? <p className="text-[13px] text-muted-foreground">Loading…</p> : null}

      {page.data?.scope_all ? (
        <>
          <MessageBar tone="info">All plants: read only. Pick one plant at the top to change its layout.</MessageBar>
          <div className="grid gap-3 md:grid-cols-2">
            {(page.data.plants || []).map((row) => (
              <article key={row.plant_id} className="erp-panel rounded-xl p-4" data-testid="layout-plant-card">
                <p className="text-[15px] font-semibold">{displayPlantScope(row.plant_id, row.plant_id)}</p>
                <p className="text-[12.5px] text-muted-foreground">{versionLine(row)}</p>
                <p className="mt-2 text-[12.5px]">{row.summary}</p>
              </article>
            ))}
          </div>
        </>
      ) : null}

      {concrete && draft && live ? (
        <>
          <p className="rounded-xl border border-border bg-card px-4 py-2.5 text-[13px] text-muted-foreground" data-testid="layout-live-line">
            <b className="text-foreground">{plantName}</b> · {versionLine(live)}
            {changed ? <span className="ml-2 font-semibold text-signal-amber-ink">· Unsaved changes</span> : null}
          </p>
          {notice ? <MessageBar tone={notice.tone}>{notice.text}</MessageBar> : null}
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
            <WorkPanel title="Layout" description="Fixed blocks with options. Changes show in the preview at once and print only after you save.">
              <div>
                <p className="text-[13px] font-semibold text-foreground">Header: 12 boxes in 2 rows</p>
                <p className="text-[12px] text-muted-foreground">Boxes 1 to 6 print on the top row, 7 to 12 below. Drag a box to move it, or use the arrows. Pick what each box shows.</p>
                <ol className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3 2xl:grid-cols-6" data-testid="layout-header-boxes">
                  {draft.header.map((box, index) => (
                    <li
                      key={index}
                      draggable
                      onDragStart={() => setDragFrom(index)}
                      onDragOver={(event) => event.preventDefault()}
                      onDrop={() => { if (dragFrom !== null) moveBox(dragFrom, index); setDragFrom(null) }}
                      className={cn("space-y-1 rounded-lg border border-dashed border-border bg-card p-1.5", dragFrom === index && "opacity-60")}
                    >
                      <select
                        aria-label={`Header box ${index + 1}`}
                        className={cn(fieldClass, "h-9 px-2 text-[12px] max-sm:h-11")}
                        value={box.field}
                        onChange={(event) => setBox(index, event.target.value as HeaderField, box.label)}
                      >
                        {HEADER_FIELD_ORDER.map((field) => <option key={field} value={field}>{HEADER_FIELD_LABELS[field].en}</option>)}
                      </select>
                      <input
                        aria-label={`Header box ${index + 1} label`}
                        className={cn(fieldClass, "h-8 px-2 text-[12px] max-sm:h-11")}
                        value={box.label || ""}
                        maxLength={LABEL_MAX}
                        placeholder={box.field === "blank" ? "Your label" : `Label: ${HEADER_FIELD_LABELS[box.field].en}`}
                        title="Leave empty to print the standard label"
                        onChange={(event) => patchBox(index, { label: event.target.value })}
                      />
                      <div className="grid grid-cols-2 gap-1">
                        <select aria-label={`Header box ${index + 1} text size`} title="Text size" className={cn(fieldClass, "h-8 px-1.5 text-[12px] max-sm:h-11")} value={boxSize(box)} onChange={(event) => patchBox(index, { size: event.target.value as BoxSize })}>
                          {SIZE_CHOICES.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                        </select>
                        <select aria-label={`Header box ${index + 1} writing space`} title="Space to write by hand under the value" className={cn(fieldClass, "h-8 px-1.5 text-[12px] max-sm:h-11")} value={boxWrite(box)} onChange={(event) => patchBox(index, { write: event.target.value as BoxWrite })}>
                          {WRITE_CHOICES.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                        </select>
                      </div>
                      <div className="flex items-center justify-between gap-1">
                        <div role="group" aria-label={`Header box ${index + 1} alignment`} className="inline-flex overflow-hidden rounded-md border border-border">
                          {ALIGN_CHOICES.map((choice) => (
                            <button key={choice.value} type="button" aria-pressed={boxAlign(box) === choice.value} title={`Align ${choice.label.toLowerCase()}`} onClick={() => patchBox(index, { align: choice.value })} className={cn("h-7 px-1.5 text-[11px] font-semibold max-sm:h-11 max-sm:px-2.5", boxAlign(box) === choice.value ? "bg-foreground text-background" : "text-muted-foreground hover:bg-muted")}>
                              {choice.short}
                            </button>
                          ))}
                        </div>
                        <button type="button" aria-pressed={boxBold(box)} aria-label={`Header box ${index + 1} bold`} title="Bold value" onClick={() => patchBox(index, { bold: !boxBold(box) })} className={cn("h-7 rounded-md border border-border px-2 text-[12px] font-black max-sm:h-11 max-sm:px-3", boxBold(box) ? "bg-foreground text-background" : "text-muted-foreground hover:bg-muted")}>B</button>
                      </div>
                      <div className="flex justify-between">
                        <button type="button" aria-label={`Move box ${index + 1} left`} className="grid h-7 w-7 place-items-center rounded-md text-muted-foreground hover:bg-muted disabled:opacity-30 max-sm:h-11 max-sm:w-11" disabled={index === 0} onClick={() => moveBox(index, index - 1)}><ArrowLeft className="h-3.5 w-3.5" /></button>
                        <button type="button" aria-label={`Move box ${index + 1} right`} className="grid h-7 w-7 place-items-center rounded-md text-muted-foreground hover:bg-muted disabled:opacity-30 max-sm:h-11 max-sm:w-11" disabled={index === draft.header.length - 1} onClick={() => moveBox(index, index + 1)}><ArrowRight className="h-3.5 w-3.5" /></button>
                      </div>
                    </li>
                  ))}
                </ol>
                <p className="mt-1 text-[12px] text-muted-foreground">Also available: Pcs / bamboo, Order no., Due date, Spec no., Machine, and a blank box with your own label. Each box can have its own label, text size (S, M, L, XL), alignment, bold and space to write by hand.</p>
                <div className="mt-2 flex flex-wrap items-center gap-2" data-testid="layout-all-boxes">
                  <span className="text-[12px] font-semibold text-foreground">All 12 boxes:</span>
                  <Segmented label="Text size for all boxes" value={draft.header.every((box) => boxSize(box) === boxSize(draft.header[0])) ? boxSize(draft.header[0]) : ("" as BoxSize)} onChange={(value) => patchAllBoxes({ size: value })} choices={SIZE_CHOICES.map((choice) => ({ value: choice.value, label: choice.value }))} />
                  <Segmented label="Alignment for all boxes" value={draft.header.every((box) => boxAlign(box) === boxAlign(draft.header[0])) ? boxAlign(draft.header[0]) : ("" as BoxAlign)} onChange={(value) => patchAllBoxes({ align: value })} choices={ALIGN_CHOICES.map((choice) => ({ value: choice.value, label: choice.label }))} />
                </div>
              </div>

              <div className="mt-3">
                <OptionRow label="Target ranges inside reading cells" hint="Blank leaves the cells to write in; the targets stay on the back.">
                  <Segmented label="Target ranges inside reading cells" value={draft.reading_ranges} onChange={(value) => update({ reading_ranges: value })} choices={[{ value: "PRINT", label: "Print" }, { value: "BLANK", label: "Blank" }]} />
                </OptionRow>
                <OptionRow label="Combination box">
                  <Segmented label="Combination box" value={draft.combination} onChange={(value) => update({ combination: value })} choices={[{ value: "EMPTY", label: "Empty" }, { value: "RECIPE", label: "Recipe" }, { value: "RECIPE_ADHESIVE", label: "Recipe + adhesive" }]} />
                </OptionRow>
                <OptionRow label="Winder / Oven / Process line rows" hint="Reading rows per stage. The highest number keeps the card on one sheet.">
                  <div className="flex flex-wrap gap-2" data-testid="layout-rows">
                    {(["winder", "oven", "process"] as const).map((stage) => {
                      const top = maxRowsFor(draft, stage)
                      return (
                        <div key={stage} className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-1.5 py-1">
                          <span className="px-1 text-[12.5px] font-semibold">{STAGE_WORD[stage]}</span>
                          <button type="button" aria-label={`Fewer ${STAGE_WORD[stage]} rows`} className="grid h-7 w-7 place-items-center rounded-md hover:bg-muted disabled:opacity-30 max-sm:h-11 max-sm:w-11" disabled={draft.rows[stage] <= ROW_LIMITS[stage][0]} onClick={() => setRows(stage, draft.rows[stage] - 1)}><Minus className="h-3.5 w-3.5" /></button>
                          <span className="w-5 text-center text-[13px] font-bold tabular-nums" aria-live="polite">{draft.rows[stage]}</span>
                          <button type="button" aria-label={`More ${STAGE_WORD[stage]} rows`} className="grid h-7 w-7 place-items-center rounded-md hover:bg-muted disabled:opacity-30 max-sm:h-11 max-sm:w-11" disabled={draft.rows[stage] >= top} onClick={() => setRows(stage, draft.rows[stage] + 1)}><Plus className="h-3.5 w-3.5" /></button>
                        </div>
                      )
                    })}
                  </div>
                </OptionRow>
                <OptionRow label="Dispatch">
                  <Segmented label="Dispatch" value={draft.dispatch} onChange={(value) => update({ dispatch: value })} choices={[{ value: "FRONT", label: "Front" }, { value: "BACK", label: "Back" }, { value: "OFF", label: "Off" }]} />
                </OptionRow>
                <OptionRow label="Stage close row">
                  <Segmented label="Stage close row" value={draft.stage_close ? "ON" : "OFF"} onChange={(value) => update({ stage_close: value === "ON" })} choices={[{ value: "ON", label: "On" }, { value: "OFF", label: "Off" }]} />
                </OptionRow>
                <OptionRow label="Back page blocks">
                  <div className="flex max-w-full flex-wrap gap-1.5" role="group" aria-label="Back page blocks">
                    {BACK_BLOCK_ORDER.map((block) => {
                      const on = block === "dispatch" ? draft.dispatch === "BACK" : draft.back_blocks[block]
                      return (
                        <button
                          key={block}
                          type="button"
                          aria-pressed={on}
                          onClick={() => toggleBlock(block)}
                          className={cn(
                            "min-h-8 rounded-full border px-3 text-[12px] font-semibold max-sm:min-h-11",
                            on ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" : "border-border bg-card text-muted-foreground hover:bg-muted",
                          )}
                        >
                          {on ? "✓ " : ""}{BACK_BLOCK_LABELS[block]}
                        </button>
                      )
                    })}
                  </div>
                </OptionRow>
                <OptionRow label="Language">
                  <Segmented label="Language" value={draft.language} onChange={(value) => update({ language: value })} choices={[{ value: "EN_HI", label: "English + Hindi" }, { value: "EN", label: "English" }]} />
                </OptionRow>
              </div>

              {!fitsOneSheet(draft) ? <div className="mt-3"><MessageBar tone="info">Some rows will be trimmed on save so the card stays on one A4 sheet.</MessageBar></div> : null}
              <div className="mt-4 space-y-3">
                <Field label="What changed (optional)">
                  <input className={cn(fieldClass, "max-sm:h-11")} value={note} maxLength={300} onChange={(event) => setNote(event.target.value)} placeholder="For example: more oven rows" />
                </Field>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={primaryButton} disabled={!changed || save.isPending} onClick={() => save.mutate()} data-testid="layout-save">
                    <Save className="h-4 w-4" /> {save.isPending ? "Saving…" : `Save as v${nextVersion}`}
                  </button>
                  <button type="button" className={secondaryButton} disabled={!cardId} onClick={previewPdf} title={cardId ? "Open the print page with this layout" : "No job card in this plant to preview yet"} data-testid="layout-preview-pdf">
                    <ExternalLink className="h-4 w-4" /> Preview PDF
                  </button>
                  <button type="button" className={secondaryButton} aria-expanded={showReset} onClick={() => setShowReset((open) => !open)}>
                    <RotateCcw className="h-4 w-4" /> Reset to standard
                  </button>
                  <button type="button" className={secondaryButton} aria-expanded={showVersions} onClick={() => setShowVersions((open) => !open)} data-testid="layout-versions-toggle">
                    <History className="h-4 w-4" /> Versions
                  </button>
                </div>
              </div>
              {showReset ? (
                <div className="mt-3 rounded-xl border border-border bg-muted/40 p-3" data-testid="layout-presets">
                  <p className="text-[12.5px] text-muted-foreground">Load a standard into the editor. Nothing changes on the cards until you save.</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {(page.data?.presets || []).map((preset) => (
                      <button key={preset.key} type="button" className={secondaryButton} onClick={() => loadPreset(preset.key)}>{preset.name}</button>
                    ))}
                  </div>
                </div>
              ) : null}
              {showVersions ? (
                <div className="mt-3 rounded-xl border border-border" data-testid="layout-versions">
                  {versions.isLoading ? <p className="p-3 text-[13px] text-muted-foreground">Loading…</p> : null}
                  {versions.isError ? <p className="p-3 text-[13px] text-signal-rose-ink">Versions could not load: {errorText(versions.error)}</p> : null}
                  <ul className="divide-y divide-border">
                    {(versions.data?.versions || []).map((row) => (
                      <li key={row.version} className="flex flex-wrap items-center justify-between gap-2 p-3 text-[13px]">
                        <div className="min-w-0">
                          <p className="font-semibold">v{row.version}{row.version === live.version ? " · live" : ""}</p>
                          <p className="text-[12px] text-muted-foreground">{row.stored ? `${dayText(row.created_at)} · ${who(row.created_by_name || row.created_by || "")}` : "The standard"}{row.note ? ` · ${row.note}` : ""}</p>
                          <p className="text-[12px] text-muted-foreground">{row.summary}</p>
                        </div>
                        {row.version !== live.version ? (
                          <button type="button" className={secondaryButton} onClick={() => { setDraft(withDefaults(row.config)); setPresetKey(row.preset_key || null); setNotice({ tone: "info", text: `v${row.version} loaded. Save it as v${nextVersion} to print with it again.` }) }}>
                            Load into editor
                          </button>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </WorkPanel>

            <WorkPanel
              title="Live preview"
              description="A real card of this plant, with the layout above. Preview PDF prints it exactly."
              action={cards.data?.length ? (
                <select aria-label="Preview card" className={cn(fieldClass, "w-auto max-w-full max-sm:h-11")} value={cardId} onChange={(event) => setCardId(event.target.value)}>
                  {cards.data.map((row) => <option key={row.id} value={row.id}>{row.job_card_no || row.job_card_ref} · {row.product_size_label || ""}</option>)}
                </select>
              ) : null}
            >
              {cards.isLoading ? <p className="text-[13px] text-muted-foreground">Loading cards…</p> : null}
              {cards.isError ? <MessageBar tone="error">Cards could not load: {errorText(cards.error)}</MessageBar> : null}
              {!cards.isLoading && !cards.isError && !cards.data?.length ? (
                <p className="rounded-xl border border-dashed border-border p-6 text-center text-[13px] text-muted-foreground">No job card in this plant yet. The preview shows once a card is released.</p>
              ) : null}
              {cardId ? (
                <div className="max-h-[78vh] overflow-auto rounded-lg border border-border bg-muted/40 p-2" data-testid="layout-preview" aria-label={`Preview of card ${previewCard?.job_card_no || ""}`}>
                  <JobCardDocument
                    key={cardId}
                    jobCardId={cardId}
                    mode="print"
                    layoutOverride={draft}
                    layoutVersionLabel={changed ? `${nextVersion} (draft, not saved)` : String(live.version)}
                    previewOnly
                  />
                </div>
              ) : null}
            </WorkPanel>
          </div>
        </>
      ) : null}
    </div>
  )
}
