// 30 Nov 2026 Reports R0: the small tag on every figure saying whether it is for the period ("Nov") or as it
// stands right now ("Now"), so period and right-now figures are never confused.
import { cn } from "@/lib/utils"

export type Scope = "now" | "period"

export function ScopeTag({ scope, label, className }: { scope: Scope; /** The period's tag ("Nov", "Today", "7 d"); ignored for Now. */ label?: string; className?: string }) {
  const now = scope === "now"
  const text = now ? "Now" : label || "Period"
  return (
    <span
      className={cn(
        "inline-block whitespace-nowrap rounded-[5px] px-[5px] text-[10.5px] font-bold uppercase leading-[17px] tracking-[.04em]",
        now ? "border border-border bg-muted text-muted-foreground" : "bg-signal-blue-soft text-signal-blue-ink",
        className,
      )}
      title={now ? "As it stands right now" : `For the period (${text})`}
    >
      {now ? null : <span className="sr-only">Period: </span>}
      {text}
    </span>
  )
}
