"use client"

// 30 Nov 2026 Reports R0: a report section (as on Stock overview): white panel, title, one line of what it
// shows, a "More ›" link, the body with its honest states, and optional tabs with a sliding underline.
import { useCallback, useEffect, useId, useState, type ReactNode } from "react"
import Link from "next/link"
import { ChevronDown, ChevronRight } from "lucide-react"

import { cn } from "@/lib/utils"

import { Reveal, Stagger } from "./motion"
import { TabStrip, type SegmentOption } from "./segmented"
import { PartBody, type PartState } from "./states"

export type PanelAction = { href: string; label: string } | { onClick: () => void; label: string }

/** Below `sm` only: the panel folds to its title and a one-line summary (desktop and print always show it all). */
export type PanelCollapse = {
  /** Remembered per browser as `hariom_report_section_<key>`. */
  key: string
  /** One line in the folded header ("₹90,625 dispatched", "Not measured"). */
  summary?: ReactNode
  defaultOpen?: boolean
}

const SECTION_STORE = "hariom_report_section_"

/** Open / closed of a phone section, remembered in localStorage; `animate` only after a tap (no motion on load). */
function useSection(spec?: PanelCollapse): { open: boolean; animate: boolean; toggle: () => void } {
  const fallback = spec?.defaultOpen ?? false
  const key = spec?.key
  const [open, setOpen] = useState(fallback)
  const [animate, setAnimate] = useState(false)
  useEffect(() => {
    if (!key) return
    try {
      const stored = window.localStorage.getItem(`${SECTION_STORE}${key}`)
      if (stored === "1" || stored === "0") setOpen(stored === "1")
    } catch {
      // private mode: keep the default
    }
  }, [key])
  const toggle = useCallback(() => {
    setAnimate(true)
    setOpen((value) => {
      const next = !value
      try {
        if (key) window.localStorage.setItem(`${SECTION_STORE}${key}`, next ? "1" : "0")
      } catch {
        // not remembered; still toggles
      }
      return next
    })
  }, [key])
  return { open, animate, toggle }
}

export function ReportPanel<K extends string = string>({
  title,
  hint,
  action,
  extra,
  tabs,
  tab,
  onTabChange,
  state,
  skeletonHeight = 200,
  id,
  className,
  bodyClassName,
  reveal = true,
  collapse,
  children,
}: {
  title: string
  /** One line of what it shows (unit, period, what a tap does). */
  hint?: ReactNode
  /** "Sales ›", "All 91 runs ›". */
  action?: PanelAction
  /** Anything else on the title line (a small segmented control, a legend). */
  extra?: ReactNode
  tabs?: Array<SegmentOption<NoInfer<K>>>
  tab?: K
  onTabChange?: (key: NoInfer<K>) => void
  state?: PartState
  skeletonHeight?: number
  id?: string
  className?: string
  bodyClassName?: string
  /** Fade and rise into view (default on; off inside a Stagger grid that already moves its children). */
  reveal?: boolean
  /** Fold to a one-line header on a phone (below `sm`), remembered per section. */
  collapse?: PanelCollapse
  children: ReactNode
}) {
  const uid = useId().replace(/:/g, "")
  const section = useSection(collapse)
  const head = (
    // The title and its hint keep at least 240 px; a wide control (unit switch + link) moves under them on a phone.
    <div className="mb-3 flex flex-wrap items-start gap-x-3 gap-y-2">
      <div className="min-w-0 flex-[1_1_240px]">
        <h2 className={cn("text-[15px] font-semibold tracking-tight text-foreground", collapse && "rf-collapse-title")}>{title}</h2>
        {hint ? <p className="mt-0.5 text-[12.5px] leading-5 text-muted-foreground">{hint}</p> : null}
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-2">
        {extra}
        {action ? (
          "href" in action ? (
            <Link href={action.href} className="rf-print-hide inline-flex min-h-8 items-center gap-0.5 whitespace-nowrap text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
              {action.label} <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          ) : (
            <button type="button" onClick={action.onClick} className="rf-print-hide rf-focus inline-flex min-h-8 items-center gap-0.5 whitespace-nowrap rounded text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
              {action.label} <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )
        ) : null}
      </div>
    </div>
  )
  const body = (
    <div id={tabs ? `${uid}-panel` : undefined} role={tabs ? "tabpanel" : undefined} aria-labelledby={tabs && tab ? `${uid}-tab-${tab}` : undefined} className={cn("min-w-0", bodyClassName)}>
      <PartBody state={state} skeletonHeight={skeletonHeight}>{children}</PartBody>
    </div>
  )
  const inner = (
    <>
      {head}
      {tabs && tab !== undefined && onTabChange ? <TabStrip tabs={tabs} value={tab} onChange={onTabChange} ariaLabel={title} idPrefix={uid} className="mb-3" /> : null}
      {body}
    </>
  )
  // Phone sections: a 44 px header button (title + summary + chevron) over a body that folds with a height and
  // opacity transition (grid rows 0fr ↔ 1fr, frame.css). From `sm` up and in print the button hides and the body shows.
  const content = collapse ? (
    <div className="rf-collapse" data-open={section.open ? "true" : "false"} data-animate={section.animate ? "true" : "false"} data-collapse-key={collapse.key}>
      <h2 className="rf-collapse-toggle sm:hidden">
        <button type="button" aria-expanded={section.open} aria-controls={`${uid}-section`} onClick={section.toggle}
          className="rf-focus -m-1 flex min-h-11 w-[calc(100%+0.5rem)] items-center gap-2 rounded-lg p-1 text-left">
          <span className="min-w-0 flex-1">
            <span className="block text-[15px] font-semibold tracking-tight text-foreground">{title}</span>
            {collapse.summary ? <span className="block truncate text-[12.5px] leading-5 text-muted-foreground">{collapse.summary}</span> : null}
          </span>
          <ChevronDown className="rf-collapse-chev h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="sr-only">{section.open ? "Hide" : "Show"}</span>
        </button>
      </h2>
      <div id={`${uid}-section`} className="rf-collapse-body">
        <div className="rf-collapse-inner">
          <div className="rf-collapse-pad">{inner}</div>
        </div>
      </div>
    </div>
  ) : (
    inner
  )
  const classes = cn("rf-panel erp-panel min-w-0 scroll-mt-20 rounded-xl p-4 sm:p-5", className)
  return reveal ? (
    <Reveal as="section" id={id} className={classes}>
      {content}
    </Reveal>
  ) : (
    <section id={id} aria-label={title} className={classes}>
      {content}
    </section>
  )
}

/** Panels two or three across on a computer, one under the other on a phone; children rise 40 ms apart. */
export function ReportGrid({ children, cols = 2, wide, className }: { children: ReactNode; cols?: 1 | 2 | 3; /** first column wider (1.6 : 1), as the owner sample */ wide?: boolean; className?: string }) {
  const layout =
    cols === 1 ? "grid-cols-1" : cols === 3 ? "lg:grid-cols-3" : wide ? "lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]" : "lg:grid-cols-2"
  return <Stagger className={cn("rf-grid grid grid-cols-1 gap-3", layout, className)}>{children}</Stagger>
}
