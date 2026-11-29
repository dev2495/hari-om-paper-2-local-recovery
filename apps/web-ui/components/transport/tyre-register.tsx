"use client"

/**
 * Tyre and battery register of one vehicle, drawn as a top view: front axle at the top, rear axle(s) below,
 * left tyres on the left, right on the right, the stepney and the battery beside. Each tyre shows its
 * serial no., make, fitted date and km run. Go-live tyres can be loaded once, while there is no history.
 */
import { BatteryFull, CircleDot } from "lucide-react"
import { useState } from "react"

import { Panel } from "@/components/inventory/stock-ui"
import { Field, Notice, NumberInput, apiError, inputClass, primaryButton, secondaryButton, toNumber } from "@/components/transport/transport-ui"
import { useMasterMutations } from "@/hooks/use-transport"
import type { TyreRegister, TyreSlot } from "@/lib/api-transport"
import { day, km, money, positionLabel, todayIst } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

type Row = { key: string; left: string[]; centre: string[]; right: string[] }

/** Positions in axle rows: F… front, M… middle, R… rear; L/R second letter = side; O outer before I inner. */
function axleRows(positions: string[]): { rows: Row[]; spare: string[] } {
  const spare: string[] = []
  const groups = new Map<string, Row>()
  const order = ["F", "M", "R"]
  for (const code of positions) {
    const axle = code[0]
    if (!order.includes(axle) || /STEP|SPARE/.test(code)) { spare.push(code); continue }
    const row = groups.get(axle) || { key: axle, left: [], centre: [], right: [] }
    const side = code[1]
    if (side === "L") row.left.push(code)
    else if (side === "R") row.right.push(code)
    else row.centre.push(code)
    groups.set(axle, row)
  }
  const outerFirst = (a: string, b: string) => (a.endsWith("O") ? -1 : b.endsWith("O") ? 1 : 0)
  const rows = order.map((axle) => groups.get(axle)).filter(Boolean).map((row) => ({ ...row!, left: [...row!.left].sort(outerFirst), right: [...row!.right].sort(outerFirst).reverse() }))
  return { rows, spare }
}

const daysText = (days: number | null | undefined) => (days == null ? "" : `${days.toLocaleString("en-IN")} day${days === 1 ? "" : "s"} fitted`)

/** A forklift has no trips, so its tyres are judged by days fitted (and the meter reading typed at fills and services). */
function TyreCell({ code, slot, byDays }: { code: string; slot?: TyreSlot; byDays?: boolean }) {
  const fitted = Boolean(slot?.serial_no)
  return (
    <div className={cn("w-[7.25rem] min-w-0 rounded-lg border p-2 text-[12px] sm:w-[8.5rem]", fitted ? "border-border bg-card" : "border-dashed border-border bg-muted/40")} data-testid={`tyre-${code}`}>
      <p className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-[.04em] text-muted-foreground"><CircleDot className="h-3 w-3" aria-hidden="true" />{positionLabel(code)}</p>
      {fitted ? (
        <>
          <p className="mt-0.5 truncate font-mono text-[13px] font-semibold text-foreground" title={slot!.serial_no || ""}>{slot!.serial_no}</p>
          <p className="truncate text-muted-foreground">{slot!.make || "Make not given"}</p>
          <p className="text-muted-foreground">Fitted {slot!.fitted_on ? day(slot!.fitted_on) : "—"}</p>
          {byDays ? (
            <>
              <p className="font-semibold tabular-nums text-foreground">{daysText(slot!.days_fitted) || "—"}</p>
              {slot!.km_run ? <p className="tabular-nums text-muted-foreground">{km(slot!.km_run)} on the meter</p> : null}
            </>
          ) : <p className="font-semibold tabular-nums text-foreground">{km(slot!.km_run, "0 km")} run</p>}
        </>
      ) : <p className="mt-1 text-muted-foreground">No tyre recorded</p>}
    </div>
  )
}

export function TyreRegisterView({ vehicleId, positions, register, canEdit }: { vehicleId: string; positions: string[]; register?: TyreRegister; canEdit: boolean }) {
  const byPosition = new Map((register?.positions || []).map((slot) => [slot.position, slot]))
  const byDays = register?.trip_capable === false
  const all = Array.from(new Set([...positions, ...(register?.positions || []).map((slot) => slot.position)]))
  const { rows, spare } = axleRows(all)
  const battery = register?.battery
  const noHistory = !(register?.history?.length) && !(register?.positions || []).some((slot) => slot.serial_no)
  const [loading, setLoading] = useState(false)

  return (
    <Panel title="Tyres and battery" description="What is fitted where, since when, and the km run since fitting. A spare change on Maintenance updates it."
      action={canEdit && noHistory && all.length ? <button type="button" className={secondaryButton} onClick={() => setLoading(true)}>Load go-live tyres</button> : null} testId="tyre-register">
      {!all.length ? <p className="text-[13px] text-muted-foreground">This vehicle has no tyre positions. Add them in Edit vehicle.</p> : (
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start">
          <div className="max-w-full overflow-x-auto pb-1"><figure className="mx-auto w-fit" aria-label="Tyres by position, front at the top">
            <div className="relative rounded-[2rem] border-2 border-border px-3 py-4">
              <p className="mb-2 text-center text-[11px] font-semibold uppercase tracking-[.08em] text-muted-foreground">Front</p>
              <div className="space-y-6">
                {rows.map((row) => (
                  <div key={row.key} className="flex items-center justify-between gap-6">
                    <div className="flex gap-1.5">{row.left.map((code) => <TyreCell key={code} code={code} slot={byPosition.get(code)} byDays={byDays} />)}</div>
                    {row.centre.length ? <div className="flex gap-1.5">{row.centre.map((code) => <TyreCell key={code} code={code} slot={byPosition.get(code)} byDays={byDays} />)}</div> : <span className="h-px w-6 bg-border" aria-hidden="true" />}
                    <div className="flex gap-1.5">{row.right.map((code) => <TyreCell key={code} code={code} slot={byPosition.get(code)} byDays={byDays} />)}</div>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-center text-[11px] font-semibold uppercase tracking-[.08em] text-muted-foreground">Rear</p>
            </div>
          </figure></div>
          <div className="flex flex-wrap gap-2 lg:flex-col">
            {spare.map((code) => <TyreCell key={code} code={code} slot={byPosition.get(code)} byDays={byDays} />)}
            <div className="w-[8.5rem] rounded-lg border border-border bg-card p-2 text-[12px]" data-testid="battery">
              <p className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-[.04em] text-muted-foreground"><BatteryFull className="h-3 w-3" aria-hidden="true" />Battery</p>
              {battery?.serial_no ? (
                <>
                  <p className="mt-0.5 truncate font-mono text-[13px] font-semibold">{battery.serial_no}</p>
                  {battery.make ? <p className="truncate text-muted-foreground">{battery.make}</p> : null}
                  <p className="text-muted-foreground">Fitted {battery.fitted_on ? day(battery.fitted_on) : "—"}</p>
                </>
              ) : <p className="mt-1 text-muted-foreground">No battery recorded</p>}
            </div>
          </div>
        </div>
      )}
      {register?.history?.length ? (
        <details className="mt-4 rounded-lg border border-border">
          <summary className="flex min-h-11 cursor-pointer items-center px-3 text-[13px] font-semibold">Tyre history ({register.history.length})</summary>
          <div className="overflow-x-auto border-t border-border">
            <table className="w-full text-[12.5px]">
              <thead className="bg-[hsl(var(--surface-2))] text-left text-[11px] uppercase tracking-[.04em] text-muted-foreground"><tr><th className="px-3 py-1.5">Position</th><th className="px-3 py-1.5">Serial no.</th><th className="px-3 py-1.5">Fitted</th><th className="px-3 py-1.5">Removed</th><th className="px-3 py-1.5 text-right">{byDays ? "Days fitted" : "Km run"}</th></tr></thead>
              <tbody className="divide-y divide-border">
                {register.history.map((row, index) => (
                  <tr key={`${row.position}-${row.serial_no}-${index}`}><td className="px-3 py-1.5">{positionLabel(row.position)}</td><td className="px-3 py-1.5 font-mono">{row.serial_no || "—"}</td><td className="px-3 py-1.5">{day(row.fitted_on)}</td><td className="px-3 py-1.5">{row.removed_on ? day(row.removed_on) : "Fitted now"}</td><td className="px-3 py-1.5 text-right tabular-nums">{byDays ? daysText(row.days_fitted) || "—" : km(row.km_run)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
      {loading ? <OpeningTyres vehicleId={vehicleId} positions={all} onDone={() => setLoading(false)} /> : null}
    </Panel>
  )
}

function OpeningTyres({ vehicleId, positions, onDone }: { vehicleId: string; positions: string[]; onDone: () => void }) {
  const [rows, setRows] = useState(() => positions.map((position) => ({ position, serial_no: "", make: "", fitted_on: "", rate: "" })))
  const { tyresOpening } = useMasterMutations()
  const filled = rows.filter((row) => row.serial_no.trim())
  const change = (index: number, patch: Partial<(typeof rows)[number]>) => setRows((current) => current.map((row, at) => (at === index ? { ...row, ...patch } : row)))
  return (
    <div className="mt-4 space-y-3 rounded-xl border border-border bg-[hsl(var(--surface-2))] p-3" data-testid="tyre-opening">
      <p className="text-[13px] font-semibold">Tyres fitted on the go-live day</p>
      <p className="text-[12px] text-muted-foreground">Serial no. exactly as printed on the tyre (00B17 stays 00B17). Leave a position blank if you do not know it.</p>
      {rows.map((row, index) => (
        <div key={row.position} className="grid grid-cols-2 gap-2 sm:grid-cols-[9rem_1fr_1fr_10rem_8rem]">
          <p className="col-span-2 self-center text-[13px] font-semibold sm:col-span-1">{positionLabel(row.position)}</p>
          <Field label="Serial no." htmlFor={`open-serial-${index}`}><input id={`open-serial-${index}`} className={cn(inputClass, "font-mono")} value={row.serial_no} onChange={(event) => change(index, { serial_no: event.target.value })} /></Field>
          <Field label="Make" htmlFor={`open-make-${index}`}><input id={`open-make-${index}`} className={inputClass} value={row.make} onChange={(event) => change(index, { make: event.target.value })} /></Field>
          <Field label="Fitted on" htmlFor={`open-date-${index}`}><input id={`open-date-${index}`} type="date" max={todayIst()} className={inputClass} value={row.fitted_on} onChange={(event) => change(index, { fitted_on: event.target.value })} /></Field>
          <Field label="Rate" htmlFor={`open-rate-${index}`}><NumberInput id={`open-rate-${index}`} prefix="₹" value={row.rate} onChange={(value) => change(index, { rate: value })} step="0.01" /></Field>
        </div>
      ))}
      {tyresOpening.isError ? <Notice tone="error">{apiError(tyresOpening.error)}</Notice> : null}
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onDone}>Cancel</button>
        <button type="button" className={primaryButton} disabled={!filled.length || tyresOpening.isPending}
          onClick={() => tyresOpening.mutate({ id: vehicleId, rows: filled.map((row) => ({ position: row.position, serial_no: row.serial_no, make: row.make.trim() || undefined, fitted_on: row.fitted_on || undefined, rate: toNumber(row.rate) })) }, { onSuccess: onDone })}>
          {tyresOpening.isPending ? "Saving…" : `Save ${filled.length} tyre${filled.length === 1 ? "" : "s"}`}
        </button>
      </div>
      <p className="text-[12px] text-muted-foreground">Total value: {money(filled.reduce((sum, row) => sum + (Number(row.rate) || 0), 0))}</p>
    </div>
  )
}
