"use client"

// 30 Nov 2026 Reports R1: one ring of "Operating health" on the Owner daily pack. A 270° gauge of a percentage
// with the target as a tick, the value counting up, the arc drawing in (rf-ring-arc), the compare line under
// it, and the honest states: "Not measured" (grey dashed track, the reason) and "Couldn't load".
import Link from "next/link"

import { CompareLine, CountUp, PartError, Skeleton, num, type PartState } from "@/components/reports/frame"
import { cn } from "@/lib/utils"

export function TargetGauge({ label, value, target, color, detail, compareLabel, previous, state, notMeasured, href, size = 116 }: {
  label: string
  value: number | null | undefined
  /** The target line (decision 6); leave out when there is none. */
  target?: number
  color: string
  detail?: string
  compareLabel?: string
  previous?: number | null
  state?: PartState
  notMeasured?: { reason: string } | null
  href?: string
  size?: number
}) {
  const measured = !state?.loading && !state?.error && !notMeasured && value !== null && value !== undefined && Number.isFinite(Number(value))
  const shown = measured ? Math.max(0, Math.min(100, Number(value))) : 0
  const stroke = 9
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const arc = circumference * 0.75
  const filled = (arc * shown) / 100
  // The target tick: an angle along the 270° track that starts at the bottom left.
  const angle = target !== undefined ? (-225 + (270 * target) / 100) * (Math.PI / 180) : null
  const c = size / 2
  const tick = angle !== null ? { x1: c + (radius - 8) * Math.cos(angle), y1: c + (radius - 8) * Math.sin(angle), x2: c + (radius + 8) * Math.cos(angle), y2: c + (radius + 8) * Math.sin(angle) } : null
  const below = measured && target !== undefined && Number(value) < target
  const body = (
    <figure className="flex min-w-0 flex-col items-center text-center">
      <div className="relative" style={{ width: size, height: size }}>
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
          <g transform={`rotate(135 ${c} ${c})`}>
            <circle cx={c} cy={c} r={radius} fill="none" stroke="hsl(var(--muted))" strokeWidth={stroke} strokeLinecap="round" strokeDasharray={`${arc} ${circumference}`} className={measured ? undefined : "opacity-50"} />
            {measured ? (
              <circle className="rf-ring-arc" cx={c} cy={c} r={radius} fill="none" stroke={color} strokeWidth={stroke} strokeLinecap="round" strokeDasharray={`${filled} ${circumference}`}
                style={{ ["--rf-circ" as string]: `${circumference}`, transition: "stroke-dasharray 700ms var(--ease-workspace)" }} />
            ) : null}
          </g>
          {tick ? <line {...tick} stroke="hsl(var(--foreground) / .7)" strokeWidth={2} strokeLinecap="round" /> : null}
        </svg>
        <div className="absolute inset-0 grid place-items-center">
          {state?.loading ? <Skeleton className="h-6 w-14 rounded" /> : measured ? (
            <span className={cn("text-[22px] font-bold tabular-nums tracking-tight", below && "text-signal-rose-ink")}>
              <CountUp value={Number(value)} format={(v) => num(v, Math.abs(Number(value)) >= 100 ? 0 : 1)} />
              <small className="text-[12px] font-semibold text-muted-foreground">%</small>
            </span>
          ) : <span className="text-[13px] font-semibold text-muted-foreground">{state?.error ? "—" : "Not measured"}</span>}
        </div>
      </div>
      <figcaption className="-mt-3 min-w-0">
        <span className="block text-[12.5px] font-semibold text-foreground/90">{label}</span>
        {state?.error ? <PartError compact reason={state.error} onRetry={state.retry} /> : notMeasured ? (
          <span role="status" data-no-mirror className="mt-0.5 block text-[11.5px] leading-4 text-muted-foreground">{notMeasured.reason}</span>
        ) : (
          <>
            {detail ? <span className="mt-0.5 block text-[11.5px] leading-4 text-muted-foreground">{detail}</span> : null}
            {target !== undefined && measured ? (
              <span className={cn("mt-0.5 block text-[11.5px] font-semibold", below ? "text-signal-rose-ink" : "text-signal-emerald-ink")}>
                {below ? `Below the ${num(target)}% target` : `At or above the ${num(target)}% target`}
              </span>
            ) : null}
            {measured && compareLabel && previous !== undefined ? <CompareLine current={Number(value)} compare={{ label: compareLabel, previous, kind: "points" }} format="percent" className="mt-0.5" /> : null}
          </>
        )}
      </figcaption>
    </figure>
  )
  return href && !state?.loading ? (
    <Link href={href} className="rf-lift rf-focus block rounded-xl px-1 py-2" aria-label={`${label}: open the rows behind it`}>{body}</Link>
  ) : (
    <div className="px-1 py-2">{body}</div>
  )
}
