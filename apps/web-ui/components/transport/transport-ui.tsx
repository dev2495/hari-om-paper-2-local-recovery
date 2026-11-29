"use client"

/**
 * Shared look of the Transport pages (R3, 29 Nov 2026): labelled fields, number inputs with their unit,
 * a searchable picker, status chips with words, the month picker and a reason dialog.
 * Theme tokens only, so light and dark both work; touch targets are 44 px on a phone.
 */
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Info, Plus, Search, X } from "lucide-react"
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react"

import { Chip } from "@/components/inventory/stock-ui"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { useAuth } from "@/context/AuthContext"
import { describeApiError } from "@/lib/api-error"
import type { TransportMode, TripFlag, TripStatus } from "@/lib/api-transport"
import { canTransport, FLAG_LABEL, MODE_LABEL, shiftMonth, type TransportAction } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

export const inputClass =
  "h-11 w-full min-w-0 rounded-lg border border-input bg-card px-3 text-[14px] text-foreground placeholder:text-muted-foreground/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60 sm:h-10 sm:text-[13px]"
export const primaryButton = "erp-btn-primary !min-h-11 px-4 sm:!min-h-10"
export const secondaryButton = "erp-btn-secondary !min-h-11 px-4 sm:!min-h-10"
export const linkButton = "inline-flex min-h-11 items-center gap-1 rounded-md px-1 text-[13px] font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-8"

export const apiError = (error: unknown) => describeApiError(error, "Something went wrong. Try again.")

/** The person's roles, and what the contract lets them do. */
export function useTransportAccess() {
  const { user, activeRole, activePlant } = useAuth()
  const roles = useMemo(() => [user?.role, activeRole, ...(user?.roles || [])].filter(Boolean) as string[], [user?.role, user?.roles, activeRole])
  return {
    roles,
    can: (action: TransportAction) => canTransport(action, roles),
    /** "All plants" is view-only for Owner / Admin. */
    allPlants: activePlant === "ALL",
    activePlant,
  }
}

export function Field({ label, htmlFor, hint, error, required, children, className }: {
  label: ReactNode; htmlFor?: string; hint?: ReactNode; error?: string | null; required?: boolean; children: ReactNode; className?: string
}) {
  return (
    <div className={cn("min-w-0 space-y-1", className)}>
      <label htmlFor={htmlFor} className="flex items-baseline gap-1.5 text-[12.5px] font-semibold text-muted-foreground">
        <span>{label}</span>
        {required ? <span className="text-[11px] font-medium text-muted-foreground/80">required</span> : null}
      </label>
      {children}
      {error ? <p className="text-[12px] font-medium text-signal-rose-ink">{error}</p> : hint ? <p className="text-[12px] text-muted-foreground">{hint}</p> : null}
    </div>
  )
}

/** A number input with its unit before (₹) or after (km, L, kg). Value stays a string while typing. */
export function NumberInput({ id, value, onChange, prefix, suffix, step = "any", min = "0", placeholder, disabled, ariaLabel, invalid, className, inputMode = "decimal", testId }: {
  id?: string; value: string; onChange: (value: string) => void; prefix?: string; suffix?: string | null; step?: string; min?: string
  placeholder?: string; disabled?: boolean; ariaLabel?: string; invalid?: boolean; className?: string; inputMode?: "decimal" | "numeric"; testId?: string
}) {
  return (
    <div className={cn("relative flex min-w-0 items-center", className)}>
      {prefix ? <span className="pointer-events-none absolute left-3 text-[13px] font-semibold text-muted-foreground" aria-hidden="true">{prefix}</span> : null}
      <input
        id={id} type="number" inputMode={inputMode} step={step} min={min} value={value} placeholder={placeholder} disabled={disabled}
        aria-label={ariaLabel} aria-invalid={invalid || undefined} data-testid={testId}
        onChange={(event) => onChange(event.target.value)}
        onWheel={(event) => (event.currentTarget as HTMLInputElement).blur()}
        className={cn(inputClass, "tabular-nums", prefix ? "pl-7" : "", suffix ? "pr-12" : "", invalid ? "border-signal-rose-line" : "")}
      />
      {suffix ? <span className="pointer-events-none absolute right-3 text-[12.5px] font-semibold text-muted-foreground" aria-hidden="true">{suffix}</span> : null}
    </div>
  )
}

export type PickOption = { value: string; label: string; sub?: string; disabled?: boolean; keywords?: string }

/**
 * Searchable picker (vehicle, driver, transporter): type to filter, arrows and Enter to pick.
 * `onAdd` shows "Add “…”" for a name not in the list.
 */
export function SearchSelect({ id, value, options, onChange, placeholder = "Search…", disabled, ariaLabel, onAdd, addLabel = "Add", emptyText = "Nothing matches.", invalid, testId, freeText, onClearFree }: {
  id?: string; value: string | null | undefined; options: PickOption[]; onChange: (value: string | null) => void; placeholder?: string
  disabled?: boolean; ariaLabel?: string; onAdd?: (typed: string) => void; addLabel?: string; emptyText?: string; invalid?: boolean; testId?: string
  /** A typed value kept when nothing from the list is picked (vehicle no. or driver not in the master), shown in the box. */
  freeText?: string | null
  onClearFree?: () => void
}) {
  const autoId = useId()
  const inputId = id || `pick-${autoId}`
  const listId = `${inputId}-list`
  const [open, setOpen] = useState(false)
  const [text, setText] = useState("")
  const [active, setActive] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const chosen = options.find((option) => option.value === value) || null
  const needle = text.trim().toLowerCase()
  const shown = useMemo(() => options.filter((option) => !needle || `${option.label} ${option.sub || ""} ${option.keywords || ""}`.toLowerCase().includes(needle)).slice(0, 60), [options, needle])
  const canAdd = Boolean(onAdd && needle && !options.some((option) => option.label.toLowerCase() === needle))
  useEffect(() => {
    if (!open) return
    const onDown = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) { setOpen(false); setText("") } }
    document.addEventListener("mousedown", onDown)
    return () => document.removeEventListener("mousedown", onDown)
  }, [open])
  useEffect(() => { setActive(0) }, [needle])
  const pick = (option: PickOption) => { if (option.disabled) return; onChange(option.value); setOpen(false); setText("") }
  const total = shown.length + (canAdd ? 1 : 0)
  return (
    <div ref={box} className="relative min-w-0" data-testid={testId}>
      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <input
          id={inputId} role="combobox" aria-expanded={open} aria-controls={listId} aria-autocomplete="list" aria-label={ariaLabel}
          aria-activedescendant={open && total ? `${listId}-${active}` : undefined} aria-invalid={invalid || undefined}
          disabled={disabled} autoComplete="off"
          className={cn(inputClass, "pl-9 pr-16", invalid ? "border-signal-rose-line" : "")}
          placeholder={chosen ? undefined : placeholder}
          value={open ? text : chosen ? `${chosen.label}${chosen.sub ? ` · ${chosen.sub}` : ""}` : freeText || text}
          onFocus={() => setOpen(true)}
          onChange={(event) => { setText(event.target.value); setOpen(true) }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); setActive((at) => Math.min(total - 1, at + 1)) }
            else if (event.key === "ArrowUp") { event.preventDefault(); setActive((at) => Math.max(0, at - 1)) }
            else if (event.key === "Enter" && open) {
              event.preventDefault()
              if (active < shown.length && shown[active]) pick(shown[active])
              else if (canAdd && onAdd) { onAdd(text.trim()); setOpen(false); setText("") }
            } else if (event.key === "Escape") { setOpen(false); setText("") }
          }}
        />
        <div className="absolute right-1 top-1/2 flex -translate-y-1/2 items-center">
          {(chosen || (freeText && onClearFree)) && !disabled ? (
            <button type="button" className="grid h-9 w-9 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground" aria-label="Clear"
              onClick={() => { if (chosen) onChange(null); else onClearFree?.(); setText("") }}>
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          ) : null}
          <ChevronDown className="mr-2 h-4 w-4 text-muted-foreground" aria-hidden="true" />
        </div>
      </div>
      {open && !disabled ? (
        <ul id={listId} role="listbox" className="absolute z-[60] mt-1 max-h-72 w-full overflow-y-auto rounded-xl border border-border bg-popover p-1 text-[13.5px] shadow-[var(--shadow-premium)]">
          {shown.map((option, index) => (
            <li key={option.value} id={`${listId}-${index}`} role="option" aria-selected={option.value === value} aria-disabled={option.disabled || undefined}
              onMouseDown={(event) => event.preventDefault()} onClick={() => pick(option)} onMouseEnter={() => setActive(index)}
              className={cn("flex min-h-11 cursor-pointer flex-col justify-center rounded-lg px-3 py-1.5 sm:min-h-9", index === active ? "bg-muted" : "", option.disabled ? "cursor-not-allowed opacity-50" : "")}>
              <span className="font-semibold text-foreground">{option.label}</span>
              {option.sub ? <span className="text-[12px] text-muted-foreground">{option.sub}</span> : null}
            </li>
          ))}
          {!shown.length && !canAdd ? <li className="px-3 py-2 text-muted-foreground">{emptyText}</li> : null}
          {canAdd ? (
            <li id={`${listId}-${shown.length}`} role="option" aria-selected={false} onMouseDown={(event) => event.preventDefault()}
              onClick={() => { onAdd?.(text.trim()); setOpen(false); setText("") }} onMouseEnter={() => setActive(shown.length)}
              className={cn("flex min-h-11 cursor-pointer items-center gap-2 rounded-lg px-3 font-semibold text-signal-teal-ink sm:min-h-9", active === shown.length ? "bg-muted" : "")}>
              <Plus className="h-4 w-4" aria-hidden="true" />{addLabel} “{text.trim()}”
            </li>
          ) : null}
        </ul>
      ) : null}
    </div>
  )
}

export function ModeChip({ mode }: { mode: TransportMode }) {
  const tone = mode === "COMPANY" ? "blue" : mode === "TRANSPORTER" ? "violet" : mode === "CUSTOMER_PICKUP" ? "slate" : "emerald"
  return <Chip tone={tone}>{MODE_LABEL[mode] || mode}</Chip>
}
export function TripStatusChip({ status }: { status: TripStatus }) {
  return <Chip tone={status === "OPEN" ? "amber" : status === "CLOSED" ? "emerald" : "rose"}>{status === "OPEN" ? "Open" : status === "CLOSED" ? "Closed" : "Void"}</Chip>
}
export function FlagChips({ flags }: { flags?: TripFlag[] | null }) {
  if (!flags?.length) return null
  return <span className="inline-flex flex-wrap gap-1">{flags.map((flag) => <Chip key={flag} tone={flag === "AWAITING_KM_24H" ? "rose" : "amber"} icon={AlertTriangle}>{FLAG_LABEL[flag] || flag}</Chip>)}</span>
}

export function Notice({ tone, children, onClose, testId }: { tone: "ok" | "error" | "warn" | "info"; children: ReactNode; onClose?: () => void; testId?: string }) {
  const style = tone === "ok" ? "border-signal-emerald-line bg-signal-emerald-soft text-signal-emerald-ink" : tone === "error" ? "border-signal-rose-line bg-signal-rose-soft text-signal-rose-ink" : tone === "warn" ? "border-signal-amber-line bg-signal-amber-soft text-signal-amber-ink" : "border-border bg-muted text-foreground"
  const Icon = tone === "ok" ? CheckCircle2 : tone === "info" ? Info : AlertTriangle
  return (
    <div role={tone === "error" ? "alert" : "status"} data-testid={testId} className={cn("flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-[13px]", style)}>
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">{children}</div>
      {onClose ? <button type="button" onClick={onClose} aria-label="Dismiss" className="-my-1 grid h-8 w-8 shrink-0 place-items-center rounded-md hover:bg-foreground/[.06]"><X className="h-4 w-4" aria-hidden="true" /></button> : null}
    </div>
  )
}

/** ‹ November 2026 › with a native month input for jumping. */
export function MonthPicker({ value, onChange, id = "transport-month", label = "Month" }: { value: string; onChange: (month: string) => void; id?: string; label?: string }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-[12.5px] font-semibold text-muted-foreground">{label}</label>
      <div className="flex items-center gap-1">
        <button type="button" className="grid h-11 w-11 place-items-center rounded-lg border border-border bg-card hover:bg-muted sm:h-10 sm:w-10" aria-label="Previous month" onClick={() => onChange(shiftMonth(value, -1))}><ChevronLeft className="h-4 w-4" aria-hidden="true" /></button>
        <input id={id} type="month" className={cn(inputClass, "w-[11.5rem]")} value={value} onChange={(event) => event.target.value && onChange(event.target.value)} />
        <button type="button" className="grid h-11 w-11 place-items-center rounded-lg border border-border bg-card hover:bg-muted sm:h-10 sm:w-10" aria-label="Next month" onClick={() => onChange(shiftMonth(value, 1))}><ChevronRight className="h-4 w-4" aria-hidden="true" /></button>
      </div>
    </div>
  )
}

/** A required plain-words reason (void, edit a closed trip). */
export function ReasonSheet({ open, onOpenChange, title, description, confirmLabel, busy, error, onConfirm, testId }: {
  open: boolean; onOpenChange: (open: boolean) => void; title: string; description?: string; confirmLabel: string; busy?: boolean; error?: string; onConfirm: (reason: string) => void; testId?: string
}) {
  const [reason, setReason] = useState("")
  const [touched, setTouched] = useState(false)
  useEffect(() => { if (!open) { setReason(""); setTouched(false) } }, [open])
  const short = reason.trim().length < 4
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={title} description={description} testId={testId}
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button><button type="button" className={primaryButton} disabled={busy} onClick={() => { setTouched(true); if (!short) onConfirm(reason.trim()) }}>{busy ? "Saving…" : confirmLabel}</button></div>}>
      <Field label="Reason" htmlFor="transport-reason" required error={touched && short ? "Write why, in a few words." : null}>
        <textarea id="transport-reason" rows={3} className={cn(inputClass, "h-auto py-2")} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="e.g. Closing km typed wrong, checked the odometer" />
      </Field>
      {error ? <div className="mt-3"><Notice tone="error">{error}</Notice></div> : null}
    </Sheet>
  )
}

/** A small label · value row for drawers and cards. */
export function Fact({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <dt className="text-[11.5px] font-semibold uppercase tracking-[.05em] text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 break-words text-[13.5px] font-medium text-foreground">{children ?? "—"}</dd>
    </div>
  )
}

/** Count tile used as a quick filter (like the dispatch register). */
export function CountTile({ title, value, note, active, onClick, alert, testId }: { title: string; value: string; note?: string; active?: boolean; onClick?: () => void; alert?: boolean; testId?: string }) {
  return (
    <button type="button" aria-pressed={onClick ? Boolean(active) : undefined} onClick={onClick} data-testid={testId} disabled={!onClick}
      className={cn("min-h-[76px] rounded-xl border bg-card px-3 py-2.5 text-left transition-colors enabled:hover:bg-muted disabled:cursor-default", active ? "border-primary ring-1 ring-primary" : "border-border")}>
      <span className="block text-[12.5px] font-semibold text-muted-foreground">{title}</span>
      <span className={cn("block text-xl font-bold tabular-nums", alert && value !== "0" ? "text-signal-rose-ink" : "text-foreground")}>{value}</span>
      {note ? <span className="block text-[12px] text-muted-foreground">{note}</span> : null}
    </button>
  )
}

/** Number-or-undefined from a typed string (blank = not sent). */
export const toNumber = (value: string | number | null | undefined): number | undefined => {
  if (value === null || value === undefined || String(value).trim() === "") return undefined
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : undefined
}
export const toText = (value: number | string | null | undefined) => (value === null || value === undefined ? "" : String(value))
