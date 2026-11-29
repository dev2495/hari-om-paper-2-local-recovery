"use client"

/**
 * Close a trip (R3, 29 Nov 2026), as the plan's mock: opening km (pre-filled, editable), closing km, actual km
 * worked out live against the route km, then toll, road tax, unloading, lunch / dinner, misc, driver incentive
 * (pre-filled from the driver), helper pay and helpers. A transporter trip closes with freight ₹ and the bill no.
 * Live checks: closing below opening refuses; over 1,500 km needs a tick; over the route by more than 25 % warns.
 * The same form edits a closed trip (plant head, with a reason), and adds the expenses of a trip that a challan
 * closed with "Start a new trip" (expensesOnly: Transport / Dispatch, once, no reason; km stay as they are).
 * A hired truck with several challans shows each challan's LR no. and freight; the trip freight is their sum.
 */
import { AlertTriangle, CheckCircle2 } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import { Field, Notice, NumberInput, apiError, inputClass, primaryButton, secondaryButton, toNumber, toText } from "@/components/transport/transport-ui"
import { useTripMutations } from "@/hooks/use-transport"
import type { Trip, TripCloseInput } from "@/lib/api-transport"
import { checkTripClose, expensesTotal, kg, km, money } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

type Values = Record<"opening_km" | "closing_km" | "toll" | "road_tax" | "unloading" | "food" | "misc" | "incentive" | "helper_pay" | "helpers" | "freight_amount" | "transporter_bill_no" | "notes", string>

const MONEY_FIELDS: Array<{ key: keyof Values; label: string }> = [
  { key: "toll", label: "Toll / Fastag" },
  { key: "road_tax", label: "Road tax" },
  { key: "unloading", label: "Unloading" },
  { key: "food", label: "Lunch / dinner" },
  { key: "misc", label: "Misc" },
  { key: "incentive", label: "Driver incentive" },
  { key: "helper_pay", label: "Helper pay" },
]

function startValues(trip: Trip, defaultIncentive: number | null | undefined): Values {
  return {
    opening_km: toText(trip.opening_km), closing_km: toText(trip.closing_km),
    toll: toText(trip.toll), road_tax: toText(trip.road_tax), unloading: toText(trip.unloading), food: toText(trip.food), misc: toText(trip.misc),
    // Incentive pre-fills from the driver's default amount (decision 7), typed per trip.
    // An open trip comes back with incentive 0 (not null), so 0 on an OPEN trip counts as "not typed yet".
    incentive: toText(trip.status === "OPEN" && !Number(trip.incentive) && defaultIncentive != null ? defaultIncentive : trip.incentive), helper_pay: toText(trip.helper_pay),
    helpers: toText(trip.helpers), freight_amount: toText(trip.freight_amount), transporter_bill_no: trip.transporter_bill_no || "", notes: trip.notes || "",
  }
}

export function TripCloseForm({ trip, defaultIncentive, editReason = false, expensesOnly = false, onDone, onCancel, idPrefix }: {
  trip: Trip
  defaultIncentive?: number | null
  /** Edit a CLOSED trip (PATCH with a reason) instead of closing it. */
  editReason?: boolean
  /** Add the expenses of a trip closed from a challan (PATCH, no reason, no km). */
  expensesOnly?: boolean
  onDone?: (trip: Trip) => void
  onCancel?: () => void
  idPrefix?: string
}) {
  const prefix = idPrefix || `trip-${trip.id}`
  const [values, setValues] = useState<Values>(() => startValues(trip, defaultIncentive))
  const [confirmLong, setConfirmLong] = useState(false)
  const [confirmNoMove, setConfirmNoMove] = useState(false)
  const [reason, setReason] = useState("")
  const [touched, setTouched] = useState(false)
  const [showMore, setShowMore] = useState(Boolean(trip.opening_km != null || trip.toll || trip.unloading))
  const { close, update } = useTripMutations()
  const mutation = editReason || expensesOnly ? update : close
  const transporter = trip.mode === "TRANSPORTER"
  // Hired truck: one LR no. and freight per challan (M6); the trip freight is their sum.
  const lines = transporter ? trip.challans || [] : []
  const [freightLines, setFreightLines] = useState<Record<string, { lr_no: string; freight: string }>>(() =>
    Object.fromEntries(lines.map((row) => [row.dispatch_id, { lr_no: row.lr_no || "", freight: toText(row.freight_amount) }])))
  const setLine = (id: string, key: "lr_no" | "freight", value: string) => setFreightLines((current) => ({ ...current, [id]: { ...(current[id] || { lr_no: "", freight: "" }), [key]: value } }))
  const lineTotal = lines.reduce((sum, row) => sum + (Number(freightLines[row.dispatch_id]?.freight) || 0), 0)
  const freightTyped = lines.length ? lines.some((row) => (freightLines[row.dispatch_id]?.freight ?? "") !== "") : values.freight_amount !== ""
  const set = (key: keyof Values) => (value: string) => setValues((current) => ({ ...current, [key]: value }))
  // The drivers list may arrive after the form opens: pre-fill the incentive then, unless one was typed.
  useEffect(() => {
    if (editReason || trip.status !== "OPEN" || defaultIncentive == null || Number(trip.incentive)) return
    setValues((current) => (current.incentive === "" || Number(current.incentive) === 0 ? { ...current, incentive: toText(defaultIncentive) } : current))
  }, [defaultIncentive, editReason, trip.status, trip.incentive])

  const check = useMemo(() => checkTripClose({ opening: values.opening_km, closing: values.closing_km, routeKm: trip.route_km, kmRequired: !transporter && !expensesOnly, confirmLong }), [values.opening_km, values.closing_km, trip.route_km, transporter, confirmLong, expensesOnly])
  const expenses = expensesTotal(values)
  const errors: string[] = [...check.errors]
  // A trip carrying a challan that closes at its opening km needs a tick (review 29 Nov 2026, N-E). An edit of a
  // closed trip asks only when it changes the km.
  const kmChanged = !editReason || (toNumber(values.opening_km) ?? null) !== (trip.opening_km ?? null) || (toNumber(values.closing_km) ?? null) !== (trip.closing_km ?? null)
  const needsNoMoveConfirm = !transporter && !expensesOnly && kmChanged && (trip.challans || []).length > 0 && check.actualKm === 0
  if (needsNoMoveConfirm && !confirmNoMove) errors.push(`Closing km is the same as the opening km (${km(toNumber(values.opening_km) ?? null)}). Type the km the vehicle shows now, or tick 'The vehicle did not move'.`)
  if (transporter && !lines.length && (values.freight_amount === "" || !(Number(values.freight_amount) >= 0))) errors.push("Type the freight ₹ (0 or more).")
  if (transporter && lines.length && (!freightTyped || lines.some((row) => (freightLines[row.dispatch_id]?.freight ?? "") !== "" && !(Number(freightLines[row.dispatch_id]?.freight) >= 0)))) errors.push("Type the freight ₹ of each LR (0 or more).")
  if (MONEY_FIELDS.some(({ key }) => values[key] !== "" && !(Number(values[key]) >= 0))) errors.push("Amounts are ₹0 or more.")
  if (values.helpers !== "" && !(Number.isInteger(Number(values.helpers)) && Number(values.helpers) >= 0)) errors.push("Helpers is a whole number.")
  if (editReason && reason.trim().length < 4) errors.push("Write why the closed trip is changed.")

  const submit = () => {
    setTouched(true)
    if (errors.length) return
    const amounts = {
      toll: toNumber(values.toll) ?? 0, road_tax: toNumber(values.road_tax) ?? 0, unloading: toNumber(values.unloading) ?? 0, food: toNumber(values.food) ?? 0,
      misc: toNumber(values.misc) ?? 0, incentive: toNumber(values.incentive) ?? 0, helper_pay: toNumber(values.helper_pay) ?? 0, helpers: toNumber(values.helpers) ?? 0,
      notes: values.notes.trim() || undefined,
      ...(transporter ? {
        transporter_bill_no: values.transporter_bill_no.trim() || undefined,
        ...(lines.length
          ? { challans: lines.map((row) => ({ dispatch_id: row.dispatch_id, lr_no: freightLines[row.dispatch_id]?.lr_no.trim() || null, freight_amount: toNumber(freightLines[row.dispatch_id]?.freight ?? "") ?? null })) }
          : { freight_amount: toNumber(values.freight_amount) ?? 0 }),
      } : {}),
    }
    if (expensesOnly) { update.mutate({ id: trip.id, body: amounts }, { onSuccess: (saved) => onDone?.(saved) }); return }
    const body: TripCloseInput & { reason?: string } = {
      opening_km: toNumber(values.opening_km) ?? null, closing_km: toNumber(values.closing_km) ?? null, ...amounts,
      ...(check.needsLongConfirm ? { confirm_long: true } : {}),
      ...(needsNoMoveConfirm && confirmNoMove ? { confirm_no_move: true } : {}),
    }
    if (editReason) update.mutate({ id: trip.id, body: { ...body, reason: reason.trim() } }, { onSuccess: (saved) => onDone?.(saved) })
    else close.mutate({ id: trip.id, body }, { onSuccess: (saved) => onDone?.(saved) })
  }

  const routeLine = trip.route_km != null ? `route ${km(trip.route_km)}${check.routePct != null ? ` · ${check.routePct >= 0 ? "+" : ""}${check.routePct}%` : ""}` : (trip.challans || []).length ? "route km not in the customer master" : "no route km: no challan on this trip"
  const kmFields = (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      <Field label="Opening km" htmlFor={`${prefix}-open`} hint={trip.unlogged_km_before ? `${km(trip.unlogged_km_before)} not logged since the last trip` : "From the last closing km"}>
        <NumberInput id={`${prefix}-open`} value={values.opening_km} onChange={set("opening_km")} suffix="km" step="0.1" invalid={touched && check.errors.some((e) => e.includes("opening"))} testId="trip-opening-km" />
      </Field>
      <Field label="Closing km" htmlFor={`${prefix}-close`} required={!transporter}>
        <NumberInput id={`${prefix}-close`} value={values.closing_km} onChange={set("closing_km")} suffix="km" step="0.1" invalid={check.errors.some((e) => e.startsWith("Closing km"))} testId="trip-closing-km" />
      </Field>
      <div className="col-span-2 min-w-0 rounded-lg border border-border bg-card px-3 py-2 sm:col-span-1" aria-live="polite" data-testid="trip-actual-km">
        <p className="text-[12.5px] font-semibold text-muted-foreground">Actual km</p>
        <p className={cn("text-[20px] font-bold tabular-nums", check.warnings.length ? "text-signal-amber-ink" : "text-foreground")}>{check.actualKm != null ? km(check.actualKm) : "—"}</p>
        <p className="text-[12px] text-muted-foreground">{routeLine}</p>
      </div>
    </div>
  )
  const expenseFields = (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {MONEY_FIELDS.map(({ key, label }) => (
        <Field key={key} label={label} htmlFor={`${prefix}-${key}`} hint={key === "incentive" && defaultIncentive != null && trip.status === "OPEN" && !Number(trip.incentive) ? `Driver's usual ${money(defaultIncentive)}` : undefined}>
          <NumberInput id={`${prefix}-${key}`} prefix="₹" value={values[key]} onChange={set(key)} step="0.01" placeholder="0" testId={`trip-${key}`} />
        </Field>
      ))}
      <Field label="Helpers" htmlFor={`${prefix}-helpers`}>
        <NumberInput id={`${prefix}-helpers`} value={values.helpers} onChange={set("helpers")} step="1" inputMode="numeric" placeholder="0" />
      </Field>
    </div>
  )

  return (
    <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); submit() }} noValidate data-testid="trip-close-form">
      {expensesOnly ? (
        <>
          <p className="text-[12.5px] text-muted-foreground" data-testid="trip-expenses-only">Closed from a challan at {km(trip.closing_km)} ({km(trip.actual_km)}). Add what was spent on the trip; the km stay as they are.</p>
          {expenseFields}
        </>
      ) : transporter ? (
        <>
          {lines.length ? (
            <fieldset className="space-y-2" data-testid="trip-freight-lines">
              <legend className="text-[12.5px] font-semibold text-muted-foreground">Freight per LR <span className="font-normal">· total {money(lineTotal)}</span></legend>
              {lines.map((row) => (
                <div key={row.dispatch_id} className="grid grid-cols-2 items-end gap-2 rounded-lg border border-border bg-card p-2 sm:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1fr)]">
                  <p className="col-span-2 min-w-0 text-[13px] sm:col-span-1 sm:self-center"><span className="font-semibold">{row.dispatch_ref || "Challan"}</span> · {row.customer_name || "—"} · <span className="tabular-nums">{kg(row.net_kg)}</span></p>
                  <Field label="LR no." htmlFor={`${prefix}-lr-${row.dispatch_id}`}>
                    <input id={`${prefix}-lr-${row.dispatch_id}`} className={inputClass} value={freightLines[row.dispatch_id]?.lr_no || ""} onChange={(event) => setLine(row.dispatch_id, "lr_no", event.target.value)} autoComplete="off" />
                  </Field>
                  <Field label="Freight" htmlFor={`${prefix}-fr-${row.dispatch_id}`} required>
                    <NumberInput id={`${prefix}-fr-${row.dispatch_id}`} prefix="₹" value={freightLines[row.dispatch_id]?.freight || ""} onChange={(value) => setLine(row.dispatch_id, "freight", value)} step="0.01" testId="trip-freight-line" />
                  </Field>
                </div>
              ))}
            </fieldset>
          ) : null}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            {!lines.length ? <Field label="Freight" htmlFor={`${prefix}-freight`} required><NumberInput id={`${prefix}-freight`} prefix="₹" value={values.freight_amount} onChange={set("freight_amount")} step="0.01" testId="trip-freight" /></Field> : null}
            <Field label="Transporter's bill no." htmlFor={`${prefix}-bill`}><input id={`${prefix}-bill`} className={inputClass} value={values.transporter_bill_no} onChange={(event) => set("transporter_bill_no")(event.target.value)} autoComplete="off" data-testid="trip-bill-no" /></Field>
          </div>
          <button type="button" className="inline-flex min-h-11 items-center text-[12.5px] font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-8" aria-expanded={showMore} onClick={() => setShowMore((open) => !open)}>
            {showMore ? "Hide km and expenses" : "Add km or expenses (optional)"}
          </button>
          {showMore ? <>{kmFields}{expenseFields}</> : null}
        </>
      ) : (
        <>{kmFields}{expenseFields}</>
      )}
      <Field label="Notes" htmlFor={`${prefix}-notes`}>
        <input id={`${prefix}-notes`} className={inputClass} value={values.notes} onChange={(event) => set("notes")(event.target.value)} placeholder="Optional" autoComplete="off" />
      </Field>
      {editReason ? (
        <Field label="Reason for the change" htmlFor={`${prefix}-reason`} required>
          <input id={`${prefix}-reason`} className={inputClass} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="e.g. Closing km typed wrong, checked the odometer" />
        </Field>
      ) : null}

      {check.needsLongConfirm ? (
        <label className="flex min-h-11 items-center gap-3 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[13px] text-signal-amber-ink">
          <input type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={confirmLong} onChange={(event) => setConfirmLong(event.target.checked)} data-testid="trip-confirm-long" />
          <span>Yes, {km(check.actualKm)} is right for this trip.</span>
        </label>
      ) : null}
      {needsNoMoveConfirm ? (
        <label className="flex min-h-11 items-center gap-3 rounded-lg border border-signal-amber-line bg-signal-amber-soft px-3 py-2 text-[13px] text-signal-amber-ink">
          <input type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={confirmNoMove} onChange={(event) => setConfirmNoMove(event.target.checked)} data-testid="trip-confirm-no-move" />
          <span>The vehicle did not move: 0 km on this trip, which carries {(trip.challans || []).length === 1 ? "a challan" : `${(trip.challans || []).length} challans`}.</span>
        </label>
      ) : null}
      {check.warnings.map((warning) => <p key={warning} className="flex items-start gap-2 text-[12.5px] text-signal-amber-ink" data-testid="trip-over-route"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />{warning}</p>)}
      {touched && errors.length ? <Notice tone="error">{errors.join(" ")}</Notice> : null}
      {!touched && check.errors.some((e) => e.startsWith("Closing km")) ? <Notice tone="error">{check.errors.find((e) => e.startsWith("Closing km"))}</Notice> : null}
      {mutation.isError ? <Notice tone="error">{apiError(mutation.error)}</Notice> : null}

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-[12.5px] text-muted-foreground">Expenses {money(expenses)}{transporter && (lines.length ? freightTyped : values.freight_amount) ? ` · freight ${money(lines.length ? lineTotal : values.freight_amount)}` : ""}</p>
        <div className="flex gap-2">
          {onCancel ? <button type="button" className={secondaryButton} onClick={onCancel}>Cancel</button> : null}
          <button type="submit" className={cn(primaryButton, "flex-1 sm:flex-none")} disabled={mutation.isPending} data-testid="trip-close-submit">
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />{mutation.isPending ? "Saving…" : expensesOnly ? "Save expenses" : editReason ? "Save changes" : "Close trip"}
          </button>
        </div>
      </div>
    </form>
  )
}
