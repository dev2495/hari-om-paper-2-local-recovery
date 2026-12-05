"use client"

// 30 Nov 2026 Reports R0: the motion kit of the report frame. CSS keyframes in ./frame.css, no new package.
// - <Reveal> / <Stagger>: fade and rise when the block scrolls into view (Stagger: its children 40 ms apart).
// - useCountUp / <CountUp>: a number counts from its previous value to the new one (~900 ms).
// - useChartMotion(): recharts animation props (off when the person asked for less motion).
// - <Refreshing>: keeps the old figures on screen, dimmed, while the next period loads, then cross-fades.
// - <Skeleton>: the loading shimmer (the app's .skeleton).
// - useSlidingIndicator(): the moving pill under the selected segment / tab.
// Under prefers-reduced-motion nothing moves (fades and counting numbers stay); nothing animates in print.
import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react"

import { cn } from "@/lib/utils"

import "./frame.css"

const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect

/** True when the person asked the system for less motion (re-reads when they change it). */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false)
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return
    const query = window.matchMedia("(prefers-reduced-motion: reduce)")
    const update = () => setReduced(query.matches)
    update()
    query.addEventListener?.("change", update)
    return () => query.removeEventListener?.("change", update)
  }, [])
  return reduced
}

/** Becomes true once the element has been on screen (stays true). Immediately true without IntersectionObserver. */
export function useInView<T extends Element>(ref: RefObject<T | null>, options?: { rootMargin?: string; once?: boolean }): boolean {
  const [seen, setSeen] = useState(false)
  const rootMargin = options?.rootMargin ?? "0px 0px -8% 0px"
  useEffect(() => {
    const element = ref.current
    if (!element || seen) return
    if (typeof IntersectionObserver === "undefined") {
      setSeen(true)
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setSeen(true)
          observer.disconnect()
        }
      },
      { rootMargin, threshold: 0.01 },
    )
    observer.observe(element)
    // A block that never scrolls into view (inside a closed tab, printed) still shows after a moment.
    const fallback = window.setTimeout(() => setSeen(true), 2500)
    return () => {
      observer.disconnect()
      window.clearTimeout(fallback)
    }
  }, [ref, rootMargin, seen])
  return seen
}

type RevealProps = {
  children: ReactNode
  /** Extra wait before it rises, in ms (use Stagger for lists). */
  delay?: number
  as?: "div" | "section" | "li" | "span" | "article"
  className?: string
  style?: CSSProperties
  id?: string
}

// Inside a Stagger the children already rise: a Reveal there stays still (no double motion).
const MovingParent = createContext(false)

/** Fades and rises its content once it scrolls into view (220–320 ms, ease-out). */
export function Reveal({ children, delay = 0, as = "div", className, style, id }: RevealProps) {
  const inside = useContext(MovingParent)
  const ref = useRef<HTMLElement | null>(null)
  const seen = useInView(ref)
  if (inside) return createElement(as, { id, className, style }, children)
  return createElement(
    as,
    { ref, id, className: cn("rf-reveal", seen && "is-in", className), style: { ...style, ["--rf-delay" as string]: `${delay}ms` } },
    <MovingParent.Provider value>{children}</MovingParent.Provider>,
  )
}

/** Its direct children rise one after the other, 40 ms apart, when it scrolls into view. Use it as the grid. */
export function Stagger({ children, as = "div", className, style, id }: Omit<RevealProps, "delay">) {
  const inside = useContext(MovingParent)
  const ref = useRef<HTMLElement | null>(null)
  const seen = useInView(ref)
  if (inside) return createElement(as, { id, className, style }, children)
  return createElement(as, { ref, id, className: cn("rf-stagger", seen && "is-in", className), style }, <MovingParent.Provider value>{children}</MovingParent.Provider>)
}

const easeOutCubic = (t: number) => 1 - Math.pow(1 - t, 3)

/**
 * The number to show while `value` counts up from the value shown before (0 on first load).
 * Null / undefined pass straight through (a "not measured" figure never animates into a 0).
 */
export function useCountUp(value: number | null | undefined, options?: { duration?: number; from?: number }): number | null {
  const reduced = usePrefersReducedMotion()
  // 5 Dec 2026: a counting number changes text, it does not move, so it also runs when the person asked for less
  // motion (a little quicker there).
  const duration = (options?.duration ?? 900) * (reduced ? 0.5 : 1)
  const target = value === null || value === undefined || !Number.isFinite(Number(value)) ? null : Number(value)
  const [shown, setShown] = useState<number | null>(target === null ? null : options?.from ?? 0)
  const shownRef = useRef<number | null>(shown)
  shownRef.current = shown

  useEffect(() => {
    if (target === null) {
      setShown(null)
      return
    }
    const start = shownRef.current ?? options?.from ?? 0
    if (start === target || typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
      setShown(target)
      return
    }
    let frame = 0
    const began = performance.now()
    const step = (now: number) => {
      const t = Math.min(1, (now - began) / duration)
      setShown(start + (target - start) * easeOutCubic(t))
      if (t < 1) frame = window.requestAnimationFrame(step)
    }
    frame = window.requestAnimationFrame(step)
    return () => window.cancelAnimationFrame(frame)
    // options.from only matters for the first run
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, reduced, duration])

  return shown
}

/** A counting number: `format` turns the moving value into words (the last frame is exactly `value`). */
export function CountUp({ value, format, className }: { value: number | null | undefined; format: (value: number) => string; className?: string }) {
  const shown = useCountUp(value)
  return <span className={cn("tabular-nums", className)}>{shown === null ? "—" : format(shown)}</span>
}

/** recharts animation props: draw-in on load (700 ms ease-out), nothing when motion is reduced. */
export function useChartMotion(): { isAnimationActive: boolean; animationDuration: number; animationEasing: "ease-out"; animationBegin: number } {
  const reduced = usePrefersReducedMotion()
  return { isAnimationActive: !reduced, animationDuration: 700, animationEasing: "ease-out", animationBegin: 80 }
}

/**
 * Wraps a part whose data is being replaced (period or plant switch). While `busy` the old figures stay,
 * dimmed, with aria-busy; when the new data lands it cross-fades in. Use with react-query's
 * `placeholderData: keepPreviousData` and pass `busy={query.isPlaceholderData}` (or isFetching).
 */
export function Refreshing({ busy, dataKey, children, className }: { busy?: boolean; dataKey?: string | number; children: ReactNode; className?: string }) {
  return (
    <div className={cn("rf-refresh", className)} aria-busy={busy ? "true" : "false"}>
      <div key={dataKey} className={dataKey !== undefined ? "rf-swap" : undefined}>{children}</div>
    </div>
  )
}

/** The loading shimmer. Give it the size of what will come, so nothing jumps when it loads. */
export function Skeleton({ className, style }: { className?: string; style?: CSSProperties }) {
  return <span aria-hidden="true" className={cn("skeleton block", className)} style={style} />
}

/**
 * The pill that slides under the selected option of a segmented control or tab strip.
 * Put `data-seg-key={key}` on each option inside `containerRef`; render the returned style on an absolutely
 * positioned element. Re-measures on resize and when fonts load.
 */
export function useSlidingIndicator(containerRef: RefObject<HTMLElement | null>, activeKey: string | null | undefined): CSSProperties {
  const [box, setBox] = useState<{ left: number; width: number; top: number; height: number } | null>(null)
  const measure = useCallback(() => {
    const container = containerRef.current
    if (!container || activeKey === null || activeKey === undefined) {
      setBox(null)
      return
    }
    const target = container.querySelector<HTMLElement>(`[data-seg-key="${CSS.escape(String(activeKey))}"]`)
    if (!target) {
      setBox(null)
      return
    }
    setBox({ left: target.offsetLeft, width: target.offsetWidth, top: target.offsetTop, height: target.offsetHeight })
  }, [containerRef, activeKey])

  useIsoLayoutEffect(() => {
    measure()
  }, [measure])

  useEffect(() => {
    const container = containerRef.current
    if (!container || typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(() => measure())
    observer.observe(container)
    Array.from(container.children).forEach((child) => observer.observe(child))
    document.fonts?.ready?.then(() => measure()).catch(() => undefined)
    return () => observer.disconnect()
  }, [containerRef, measure])

  if (!box) return { opacity: 0, width: 0 }
  return { transform: `translateX(${box.left}px)`, width: box.width, top: box.top, height: box.height, opacity: 1 }
}
