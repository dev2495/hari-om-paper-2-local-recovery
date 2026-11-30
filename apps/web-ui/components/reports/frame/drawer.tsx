"use client"

// 30 Nov 2026 Reports R0: the side drawer of a report row (as in Stock balances). Slides in from the right
// on a computer, up from the bottom on a phone, over a fading backdrop. Escape, the backdrop and the close
// button close it; focus moves into it and back to where it was.
import { useEffect, useRef, useState, type ReactNode } from "react"
import { createPortal } from "react-dom"
import { X } from "lucide-react"

import { cn } from "@/lib/utils"

import { usePrefersReducedMotion } from "./motion"

export function ReportDrawer({ open, onClose, title, subtitle, children, footer, width = 520, testId }: {
  open: boolean
  onClose: () => void
  title: ReactNode
  subtitle?: ReactNode
  children: ReactNode
  /** Buttons at the bottom ("Open the order ›"). */
  footer?: ReactNode
  /** Width on a computer, px. */
  width?: number
  testId?: string
}) {
  const reduced = usePrefersReducedMotion()
  const [phase, setPhase] = useState<"closed" | "open" | "closing">(open ? "open" : "closed")
  const panelRef = useRef<HTMLDivElement | null>(null)
  const returnTo = useRef<HTMLElement | null>(null)
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])

  useEffect(() => {
    if (open) {
      returnTo.current = (document.activeElement as HTMLElement) || null
      setPhase("open")
      return
    }
    if (phase === "open") {
      if (reduced) {
        setPhase("closed")
        return
      }
      setPhase("closing")
      const timer = window.setTimeout(() => setPhase("closed"), 200)
      return () => window.clearTimeout(timer)
    }
    // phase only follows `open`
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, reduced])

  useEffect(() => {
    if (phase !== "open") return
    const panel = panelRef.current
    const focusTimer = window.setTimeout(() => panel?.focus(), 30)
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation()
        onClose()
        return
      }
      if (event.key !== "Tab" || !panel) return
      const focusable = Array.from(panel.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])'))
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }
    document.addEventListener("keydown", onKey)
    const overflow = document.body.style.overflow
    document.body.style.overflow = "hidden"
    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener("keydown", onKey)
      document.body.style.overflow = overflow
    }
  }, [phase, onClose])

  useEffect(() => {
    if (phase === "closed" && returnTo.current) {
      returnTo.current.focus?.()
      returnTo.current = null
    }
  }, [phase])

  if (!mounted || phase === "closed") return null
  return createPortal(
    <div className="fixed inset-0 z-[70]" data-testid={testId}>
      <div className="rf-backdrop absolute inset-0 bg-[hsl(222_30%_8%/.42)] backdrop-blur-[1px]" data-state={phase} onClick={onClose} aria-hidden="true" />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : "Details"}
        tabIndex={-1}
        data-state={phase}
        className={cn(
          "rf-drawer absolute flex flex-col bg-card text-card-foreground shadow-[var(--shadow-pop)] outline-none",
          "inset-x-0 bottom-0 max-h-[88vh] rounded-t-2xl sm:inset-y-0 sm:left-auto sm:right-0 sm:max-h-none sm:rounded-none sm:rounded-l-2xl",
        )}
        style={{ ["--rf-drawer-w" as string]: `${width}px` }}
      >
        <div className="sm:w-[min(var(--rf-drawer-w),100vw)] flex min-h-0 flex-1 flex-col">
          <div className="mx-auto mt-2 h-1 w-10 rounded-full bg-muted-foreground/30 sm:hidden" aria-hidden="true" />
          <header className="flex items-start gap-3 border-b border-border px-4 py-3 sm:px-5">
            <div className="min-w-0 flex-1">
              <h2 className="text-[16px] font-semibold leading-6 tracking-tight">{title}</h2>
              {subtitle ? <p className="mt-0.5 text-[12.5px] text-muted-foreground">{subtitle}</p> : null}
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="rf-focus -mr-1 grid h-9 w-9 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground max-sm:h-11 max-sm:w-11">
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </header>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 text-[13px] sm:px-5">{children}</div>
          {footer ? <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-4 py-3 sm:px-5">{footer}</footer> : null}
        </div>
      </div>
    </div>,
    document.body,
  )
}

/** Label : value lines inside a drawer. */
export function DrawerFacts({ items, className }: { items: Array<{ label: string; value: ReactNode } | null | false | undefined>; className?: string }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(0,40%)_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-[13px]", className)}>
      {items.filter(Boolean).map((item) => {
        const entry = item as { label: string; value: ReactNode }
        return (
          <div key={entry.label} className="contents">
            <dt className="text-muted-foreground">{entry.label}</dt>
            <dd className="min-w-0 font-semibold tabular-nums">{entry.value}</dd>
          </div>
        )
      })}
    </dl>
  )
}
