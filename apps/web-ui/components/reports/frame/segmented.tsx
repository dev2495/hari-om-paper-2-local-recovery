"use client"

// 30 Nov 2026 Reports R0: a segmented control (period picker, filters) and a tab strip (panel tabs), both
// with the sliding indicator of the motion kit.
import { useRef, type ReactNode } from "react"

import { cn } from "@/lib/utils"

import { useSlidingIndicator } from "./motion"

export type SegmentOption<K extends string = string> = { key: K; label: ReactNode; title?: string; count?: number | null; disabled?: boolean }

/** Buttons in one box; the selected one sits on a dark pill that slides to it. */
export function Segmented<K extends string>({ options, value, onChange, ariaLabel, className, size = "md", wrap }: {
  options: Array<SegmentOption<NoInfer<K>>>
  value: K | null
  onChange: (key: NoInfer<K>) => void
  ariaLabel: string
  className?: string
  size?: "sm" | "md"
  /** Below `sm` the options wrap onto a second line instead of scrolling sideways (long chip rows). */
  wrap?: boolean
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const indicator = useSlidingIndicator(ref, value)
  return (
    <div
      ref={ref}
      role="group"
      aria-label={ariaLabel}
      className={cn("relative inline-flex max-w-full overflow-x-auto rounded-lg border border-border bg-card p-0.5 [scrollbar-width:none]", wrap && "max-sm:flex-wrap max-sm:overflow-visible", className)}
    >
      <span aria-hidden="true" className="rf-seg-indicator pointer-events-none absolute left-0 rounded-md bg-foreground shadow-sm" style={indicator} />
      {options.map((option) => {
        const on = option.key === value
        return (
          <button
            key={option.key}
            type="button"
            data-seg-key={option.key}
            aria-pressed={on}
            title={option.title}
            disabled={option.disabled}
            onClick={() => onChange(option.key)}
            className={cn(
              "rf-focus relative z-[1] inline-flex items-center gap-1 whitespace-nowrap rounded-md font-semibold transition-colors duration-200 disabled:opacity-50",
              size === "sm" ? "min-h-7 px-2.5 text-[12px]" : "min-h-8 px-3 text-[12.5px]",
              "max-sm:min-h-11",
              on ? "text-background" : "text-foreground hover:bg-muted",
            )}
          >
            {option.label}
            {option.count !== undefined && option.count !== null ? <span className={cn("tabular-nums", on ? "opacity-75" : "text-muted-foreground")}>{option.count.toLocaleString("en-IN")}</span> : null}
          </button>
        )
      })}
    </div>
  )
}

/** A tab strip with an underline that slides to the open tab. */
export function TabStrip<K extends string>({ tabs, value, onChange, ariaLabel, className, idPrefix }: {
  tabs: Array<SegmentOption<NoInfer<K>>>
  value: K
  onChange: (key: NoInfer<K>) => void
  ariaLabel: string
  className?: string
  /** Gives each tab an id `${idPrefix}-tab-${key}` and points it at `${idPrefix}-panel`. */
  idPrefix?: string
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const indicator = useSlidingIndicator(ref, value)
  return (
    <div className={cn("relative -mx-1 overflow-x-auto [scrollbar-width:none]", className)}>
      <div ref={ref} role="tablist" aria-label={ariaLabel} className="relative inline-flex min-w-full gap-1 border-b border-border px-1">
        {tabs.map((tab) => {
          const on = tab.key === value
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              id={idPrefix ? `${idPrefix}-tab-${tab.key}` : undefined}
              aria-controls={idPrefix ? `${idPrefix}-panel` : undefined}
              aria-selected={on}
              tabIndex={on ? 0 : -1}
              data-seg-key={tab.key}
              disabled={tab.disabled}
              onClick={() => onChange(tab.key)}
              onKeyDown={(event) => {
                if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return
                const enabled = tabs.filter((entry) => !entry.disabled)
                const index = enabled.findIndex((entry) => entry.key === value)
                const next = enabled[(index + (event.key === "ArrowRight" ? 1 : enabled.length - 1)) % enabled.length]
                if (next) {
                  onChange(next.key)
                  ref.current?.querySelector<HTMLElement>(`[data-seg-key="${CSS.escape(next.key)}"]`)?.focus()
                }
              }}
              className={cn(
                "rf-focus inline-flex min-h-9 items-center gap-1.5 whitespace-nowrap px-2.5 text-[13px] font-semibold transition-colors duration-200 max-sm:min-h-11",
                on ? "text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {tab.label}
              {tab.count !== undefined && tab.count !== null ? (
                <span className={cn("rounded-full px-1.5 text-[11px] tabular-nums", on ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground")}>{tab.count.toLocaleString("en-IN")}</span>
              ) : null}
            </button>
          )
        })}
        <span aria-hidden="true" className="rf-tab-indicator pointer-events-none absolute bottom-[-1px] left-0 h-0.5 rounded-full bg-primary" style={{ ...indicator, top: undefined, height: 2 }} />
      </div>
    </div>
  )
}
