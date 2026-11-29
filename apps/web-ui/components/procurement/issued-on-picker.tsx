"use client"

import { CalendarClock, History, RotateCcw } from "lucide-react"

import { addDays, issuedOnState, shiftAt, STORE_DAYS_BACK, type IssuedFor } from "@/lib/shift"
import { cn } from "@/lib/utils"

const segment = "inline-flex min-h-11 flex-1 items-center justify-center rounded-lg px-3 text-[13px] font-semibold transition sm:min-h-9 sm:flex-none"

/**
 * "Issued on" for an issue desk (client 29 Nov 2026): one business date and Shift A / B for every reel, coil
 * or lot issued in this batch. It starts on the running shift ("now", the 30 Oct rule); pick an earlier
 * shift when the issue is typed in late. Store can go back 3 days, PlantManager and Owner further; never into
 * a future shift. The server checks every rule again (closed month, before QC pass).
 */
export function IssuedOnPicker({ value, onChange, canGoFurther, noun = "item", now, className }: {
  value: IssuedFor | null
  onChange: (next: IssuedFor | null) => void
  canGoFurther: boolean
  /** What one row of the batch is called: "reel and coil", "material". */
  noun?: string
  /** The desk's clock tick, so "now" moves with the shift. */
  now?: Date
  className?: string
}) {
  const clock = shiftAt(now)
  const state = issuedOnState(value, canGoFurther, now)
  const pick: IssuedFor = value || { date: clock.businessDate, shift: clock.shift }
  const set = (next: IssuedFor) => {
    // The running shift is "now": the server dates it from the clock, nothing is back-dated.
    onChange(next.date === clock.businessDate && next.shift === clock.shift ? null : next)
  }
  const minDay = canGoFurther ? undefined : addDays(clock.businessDate, -STORE_DAYS_BACK)
  const tone = state.error
    ? "border-signal-rose-line bg-signal-rose-soft"
    : state.backdated ? "border-signal-amber-line bg-signal-amber-soft" : "border-border bg-muted/40"
  return (
    <section className={cn("rounded-xl border px-3.5 py-3", tone, className)} aria-label="Issued on" data-testid="issued-on">
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <span className="flex items-center gap-2 self-center">
          <CalendarClock className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="text-[13px] font-semibold">Issued on</span>
        </span>
        <label className="grid min-w-[9.5rem] gap-0.5">
          <span className="sr-only">Business date</span>
          <input
            type="date"
            className="h-11 w-full rounded-lg border border-input bg-card px-3 text-[13px] text-foreground shadow-[var(--shadow-xs)] outline-none focus:border-ring/70 focus:ring-[3px] focus:ring-ring/15 sm:h-9"
            value={pick.date}
            min={minDay}
            max={clock.businessDate}
            aria-label="Issued on: business date"
            data-testid="issued-on-date"
            onChange={(event) => { if (event.target.value) set({ ...pick, date: event.target.value }) }}
          />
        </label>
        <div role="radiogroup" aria-label="Issued on: shift" className="flex w-full gap-1 rounded-xl border border-border bg-card p-1 sm:w-auto">
          {(["A", "B"] as const).map((shift) => (
            <button
              key={shift}
              type="button"
              role="radio"
              aria-checked={pick.shift === shift}
              data-testid={`issued-on-shift-${shift}`}
              className={cn(segment, pick.shift === shift ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground")}
              onClick={() => set({ ...pick, shift })}
            >
              Shift {shift}<span className="ml-1 hidden font-normal opacity-80 md:inline">{shift === "A" ? "08–20" : "20–08"}</span>
            </button>
          ))}
        </div>
        {state.isNow ? (
          <span className="inline-flex min-h-9 items-center rounded-full border border-border bg-card px-2.5 text-[12px] font-semibold text-muted-foreground" data-testid="issued-on-now">Now · {clock.clock}</span>
        ) : (
          <button type="button" className="inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-[12.5px] font-semibold text-primary hover:underline sm:min-h-9" onClick={() => onChange(null)} data-testid="issued-on-reset">
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />Back to now
          </button>
        )}
      </div>
      <p className={cn("mt-2 text-[12.5px]", state.error ? "font-semibold text-signal-rose-ink" : state.backdated ? "text-signal-amber-ink" : "text-muted-foreground")} role={state.error ? "alert" : undefined} data-testid="issued-on-words">
        {state.error ? state.error : state.backdated ? (
          <>
            <History className="mr-1 inline h-3.5 w-3.5 align-[-2px]" aria-hidden="true" />
            <b className="font-semibold">Back-dated to {state.label}</b> — business day {state.dayText} ({state.hours}). Every {noun} issued below counts on that day; issue history tags it back-dated with your name and the time you typed it.
          </>
        ) : (
          <>Now — <b className="font-semibold text-foreground">{state.label}</b>, business day {state.dayText} ({state.hours}). Issued late? Pick the date and shift it really went to the floor{canGoFurther ? "" : ` (up to ${STORE_DAYS_BACK} days back)`}.</>
        )}
      </p>
    </section>
  )
}
