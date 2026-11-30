"use client"

// 30 Nov 2026 Reports R0: the one period picker of every report (decision 2: This month by default). A
// segmented control on a computer, a select on a phone; Custom opens two date fields. The period lives in
// the address through useReportPeriod().
import { useEffect, useId, useRef, useState } from "react"
import { CalendarRange } from "lucide-react"

import type { ReportPeriod } from "@/hooks/use-report-period"
import { cn } from "@/lib/utils"

import { rangeWords } from "./format"
import { DEFAULT_PRESETS, PERIOD_PRESETS, isDay, type PeriodPreset } from "./period"
import { Segmented } from "./segmented"

export function PeriodPicker({ period, presets = DEFAULT_PRESETS, className }: { period: ReportPeriod; presets?: PeriodPreset[]; className?: string }) {
  const [customOpen, setCustomOpen] = useState(false)
  const [from, setFrom] = useState(period.from)
  const [to, setTo] = useState(period.to)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const id = useId()

  useEffect(() => {
    setFrom(period.from)
    setTo(period.to)
  }, [period.from, period.to])

  useEffect(() => {
    if (!customOpen) return
    const close = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setCustomOpen(false)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCustomOpen(false)
    }
    document.addEventListener("mousedown", close)
    document.addEventListener("keydown", escape)
    return () => {
      document.removeEventListener("mousedown", close)
      document.removeEventListener("keydown", escape)
    }
  }, [customOpen])

  const options = PERIOD_PRESETS.filter((entry) => presets.includes(entry.key)).map((entry) => ({
    key: entry.key,
    label: entry.key === "custom" ? <><CalendarRange className="h-3.5 w-3.5" aria-hidden="true" />Custom</> : entry.label,
    title: entry.key === "custom" && period.preset === "custom" ? period.label : undefined,
  }))
  const choose = (key: PeriodPreset) => {
    if (key === "custom") {
      setCustomOpen((open) => !open)
      return
    }
    setCustomOpen(false)
    period.setPeriod(key)
  }
  const valid = isDay(from) && isDay(to) && from <= to && to <= period.today
  const apply = () => {
    if (!valid) return
    period.setPeriod("custom", { from, to })
    setCustomOpen(false)
  }

  return (
    <div ref={wrapRef} className={cn("rf-print-hide relative", className)}>
      <Segmented options={options} value={period.preset} onChange={choose} ariaLabel="Period" className="max-sm:hidden" />
      <label className="sm:hidden">
        <span className="sr-only">Period</span>
        <select
          value={period.preset}
          onChange={(event) => choose(event.target.value as PeriodPreset)}
          className="h-11 w-full min-w-[160px] rounded-lg border border-border bg-card px-3 text-[13px] font-semibold"
        >
          {PERIOD_PRESETS.filter((entry) => presets.includes(entry.key)).map((entry) => (
            <option key={entry.key} value={entry.key}>{entry.key === "custom" && period.preset === "custom" ? `Custom: ${period.label}` : entry.label}</option>
          ))}
        </select>
      </label>
      {customOpen ? (
        <div role="dialog" aria-label="Custom period" className="animate-scale-in absolute right-0 top-[calc(100%+6px)] z-50 w-[min(320px,92vw)] rounded-xl border border-border bg-popover p-3 text-popover-foreground shadow-[var(--shadow-pop)] max-sm:left-0 max-sm:right-auto">
          <p className="mb-2 text-[12.5px] font-semibold">Choose the dates</p>
          <div className="grid grid-cols-2 gap-2">
            <label htmlFor={`${id}-from`} className="text-[12px] text-muted-foreground">
              From
              <input id={`${id}-from`} type="date" value={from} max={to || period.today} onChange={(event) => setFrom(event.target.value)} className="mt-1 h-10 w-full rounded-lg border border-border px-2 text-[13px] text-foreground max-sm:h-11" />
            </label>
            <label htmlFor={`${id}-to`} className="text-[12px] text-muted-foreground">
              To
              <input id={`${id}-to`} type="date" value={to} min={from} max={period.today} onChange={(event) => setTo(event.target.value)} className="mt-1 h-10 w-full rounded-lg border border-border px-2 text-[13px] text-foreground max-sm:h-11" />
            </label>
          </div>
          <p className="mt-2 text-[12px] text-muted-foreground">{valid ? rangeWords(from, to) : "Pick a start on or before the end, up to today."}</p>
          <div className="mt-2 flex justify-end gap-2">
            <button type="button" onClick={() => setCustomOpen(false)} className="erp-btn-secondary min-h-9 rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Cancel</button>
            <button type="button" disabled={!valid} onClick={apply} className="erp-btn-primary min-h-9 rounded-lg px-3 text-[12.5px] font-semibold max-sm:min-h-11">Show</button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
