"use client"

// 30 Nov 2026 Reports R0: the honest states of a report part. Loading is the part's own frame with a grey
// shimmer (never a 0); a failed part says "Couldn't load · Retry" with the reason; a figure nobody measured
// says so ("Not measured", "Count needed", "Not recorded") with the reason and where to fix it.
import type { ReactNode } from "react"
import Link from "next/link"
import { ChevronRight } from "lucide-react"

import { PartError, partErrorReason } from "@/components/reports/kpi-info"
import { cn } from "@/lib/utils"

import { Skeleton } from "./motion"

export { PartError, partErrorReason }

/** loading / error / retry of one part (one tile, one panel). */
export type PartState = { loading: boolean; error: string | null; retry: () => void }

export const READY: PartState = { loading: false, error: null, retry: () => undefined }

type QueryLike = {
  data?: unknown
  isLoading?: boolean
  isPending?: boolean
  isError?: boolean
  error?: unknown
  refetch?: () => unknown
}

/**
 * The state of one part of a report answer. A failed request fails every part; a part the server could not
 * build (meta.parts[key].ok === false) fails only the tiles that read it, with the server's reason.
 */
export function partState(query: QueryLike, key?: string | string[]): PartState {
  const retry = () => void query.refetch?.()
  const hasData = query.data !== undefined && query.data !== null
  if (!hasData && (query.isLoading || query.isPending) && !query.isError) return { loading: true, error: null, retry }
  if (query.isError && !hasData) return { loading: false, error: partErrorReason(query.error) || "The server did not answer.", retry }
  const parts = ((query.data as any)?.meta?.parts || {}) as Record<string, { ok?: boolean; error?: string | null }>
  for (const name of Array.isArray(key) ? key : key ? [key] : []) {
    const part = parts[name]
    if (part && part.ok === false) return { loading: false, error: part.error || "This part could not be loaded.", retry }
  }
  return { loading: false, error: null, retry }
}

/** A link that fixes what is missing ("Enter the month-end count ›"). */
export type FixLink = { href: string; label: string }

export type NotMeasuredSpec = {
  /** "Not measured" (default), "Count needed", "Not recorded", "Not counted", "No target set"… */
  label?: string
  /** Why, in plain words: "91 runs have no start or end time". */
  reason: string
  fix?: FixLink
}

/** Grey words instead of a number nobody measured. Never a 0, never a green tick. */
export function NotMeasured({ label = "Not measured", reason, fix, compact = false, className }: NotMeasuredSpec & { compact?: boolean; className?: string }) {
  return (
    // data-no-mirror: a "Not measured" figure is a state of the page, not a message for the corner banner
    // (MessageMirror showed one as a green toast after every period click).
    <span role="status" data-no-mirror className={cn("block", className)}>
      <span className={cn("block font-semibold text-muted-foreground", compact ? "text-[15px]" : "text-[17px]")}>{label}</span>
      <span className="mt-0.5 block text-[12px] leading-5 text-muted-foreground">{reason}</span>
      {fix ? (
        <Link href={fix.href} className="relative z-10 mt-0.5 inline-flex min-h-7 items-center gap-0.5 text-[12px] font-semibold text-primary hover:underline max-sm:min-h-11">
          {fix.label} <ChevronRight className="h-3 w-3" aria-hidden="true" />
        </Link>
      ) : null}
    </span>
  )
}

/** A panel's loading frame: shimmer lines at the height of what will come (no jump when it loads). */
export function PanelSkeleton({ height = 180, lines = 0, className }: { height?: number; lines?: number; className?: string }) {
  return (
    <div role="status" aria-live="polite" aria-label="Loading" className={cn("space-y-2", className)}>
      {lines > 0 ? (
        Array.from({ length: lines }, (_, index) => <Skeleton key={index} className="h-4 rounded-md" style={{ width: `${92 - ((index * 17) % 40)}%` }} />)
      ) : (
        <Skeleton className="w-full rounded-lg" style={{ height }} />
      )}
      <span className="sr-only">Loading…</span>
    </div>
  )
}

/** Nothing to show, said plainly, with what to do next. */
export function EmptyState({ title, hint, action, className }: { title: string; hint?: ReactNode; action?: FixLink; className?: string }) {
  return (
    <div className={cn("grid place-items-center rounded-lg border border-dashed border-border bg-[hsl(var(--surface-2))] px-4 py-8 text-center", className)}>
      <div className="max-w-sm">
        <p className="text-[13.5px] font-semibold text-foreground">{title}</p>
        {hint ? <p className="mt-1 text-[12.5px] leading-5 text-muted-foreground">{hint}</p> : null}
        {action ? (
          <Link href={action.href} className="mt-2 inline-flex min-h-9 items-center gap-0.5 text-[12.5px] font-semibold text-primary hover:underline max-sm:min-h-11">
            {action.label} <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        ) : null}
      </div>
    </div>
  )
}

/** Loading → shimmer, failed → Couldn't load · Retry, else the children. */
export function PartBody({ state, children, skeletonHeight = 180, skeletonLines = 0 }: { state?: PartState; children: ReactNode; skeletonHeight?: number; skeletonLines?: number }) {
  if (state?.loading) return <PanelSkeleton height={skeletonHeight} lines={skeletonLines} />
  if (state?.error) return <PartError reason={state.error} onRetry={state.retry} />
  return <>{children}</>
}
