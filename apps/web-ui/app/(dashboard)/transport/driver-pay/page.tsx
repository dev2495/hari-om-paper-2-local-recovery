"use client"

/**
 * Transport › Driver pay (R3, 29 Nov 2026): per driver and month — trips, km, incentives, helper pay, food,
 * advances, allowances, fixed pay — with a payment entry and the driver's trips. Salary is not part of it
 * (decision 8); monthly fixed pay can be entered if the client wants it in the full cost.
 */
import Link from "next/link"
import { Plus, Trash2, Wallet } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import { Chip } from "@/components/inventory/stock-ui"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { Field, MonthPicker, Notice, NumberInput, ReasonSheet, apiError, inputClass, primaryButton, secondaryButton, useTransportAccess } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { EmptyQueryState, ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { Segmented } from "@/components/workspace/segmented"
import { useDriverPay, useDriverPayMutations, useDriverPayments, useDrivers, useTrips } from "@/hooks/use-transport"
import type { DriverPayRow, DriverPayment, DriverPaymentKind, Trip } from "@/lib/api-transport"
import { PAYMENT_KIND_LABEL, TRANSPORT_ROLES, count, day, km, money, monthEnd, monthLabel, monthStart, thisMonth, todayIst } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const KINDS = Object.keys(PAYMENT_KIND_LABEL) as DriverPaymentKind[]
const pay = (row: DriverPayRow, kind: DriverPaymentKind) => Number(row.payments?.[kind] || 0)
// Advances are not pay: they come off the total in Net payable (the server's net_payable).
const ADDED_KINDS = KINDS.filter((kind) => kind !== "ADVANCE")
const net = (row: DriverPayRow) => Number(row.net_payable ?? Number(row.total || 0) - pay(row, "ADVANCE"))

function DriverPayPage() {
  const access = useTransportAccess()
  const canWrite = access.can("costs") && !access.allPlants
  const [month, setMonth] = useState(thisMonth())
  const query = useDriverPay(month)
  const [paying, setPaying] = useState<{ driverId: string } | null>(null)
  const [drill, setDrill] = useState<DriverPayRow | null>(null)
  const rows = query.data || []
  const sum = (pick: (row: DriverPayRow) => number) => rows.reduce((total, row) => total + pick(row), 0)
  const usedKinds = ADDED_KINDS.filter((kind) => rows.some((row) => pay(row, kind)))
  const extra = (row: DriverPayRow) => usedKinds.reduce((total, kind) => total + pay(row, kind), 0)

  const columns: Array<TableColumn<DriverPayRow>> = [
    { key: "name", label: "Driver", value: (row) => row.driver_name, render: (row) => <span className="whitespace-nowrap font-semibold">{row.driver_name}</span> },
    // A payment is recorded from the top button or the driver's month sheet (click the row); no per-row button, so the money columns fit.
    // Trips and km share a column so Total, Advances and Net payable fit a 1366 px screen.
    { key: "trips", label: "Trips · km", align: "right", value: (row) => row.trips, render: (row) => <span className="whitespace-nowrap">{count(row.trips)} · {km(row.km)}</span> },
    { key: "inc", label: "Incentive", align: "right", value: (row) => row.incentive, render: (row) => money(row.incentive) },
    { key: "helper", label: "Helper pay", align: "right", value: (row) => row.helper_pay, render: (row) => money(row.helper_pay) },
    { key: "food", label: "Food", align: "right", value: (row) => row.food, render: (row) => money(row.food) },
    // Allowance, fixed pay and other share one column, shown only in a month that has them, so every column fits
    // a 1366 px screen. One kind in the month keeps its own name; the cell's tooltip and the driver's sheet split it.
    ...(usedKinds.length ? [{
      key: "extra", label: usedKinds.length === 1 ? PAYMENT_KIND_LABEL[usedKinds[0]] : "Extra pay", align: "right" as const, value: extra,
      render: (row: DriverPayRow) => <span title={usedKinds.filter((kind) => pay(row, kind)).map((kind) => `${PAYMENT_KIND_LABEL[kind]} ${money(pay(row, kind))}`).join(" · ") || undefined}>{money(extra(row))}</span>,
    }] : []),
    { key: "total", label: "Total", align: "right", value: (row) => row.total, render: (row) => <span className="font-semibold">{money(row.total)}</span> },
    { key: "ADVANCE", label: "Advances", align: "right", value: (row) => pay(row, "ADVANCE"), render: (row) => (pay(row, "ADVANCE") ? money(-pay(row, "ADVANCE")) : money(0)) },
    // Kept in view at the right edge if a narrower screen scrolls the table.
    { key: "net", label: "Net payable", align: "right", className: "sticky right-0 z-[1] bg-[hsl(var(--surface-2))] shadow-[-1px_0_0_hsl(var(--border))]", value: net, render: (row) => <span className="font-semibold">{money(net(row))}</span> },
  ]
  const totals: Record<string, string> = {
    trips: `${count(sum((row) => row.trips))} · ${km(sum((row) => row.km))}`, inc: money(sum((row) => row.incentive)), helper: money(sum((row) => row.helper_pay)),
    food: money(sum((row) => row.food)), total: money(sum((row) => row.total)), net: money(sum(net)),
    extra: money(sum(extra)),
    ADVANCE: sum((row) => pay(row, "ADVANCE")) ? money(-sum((row) => pay(row, "ADVANCE"))) : money(0),
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Driver pay" description="Per driver and month: trips, km, incentives, helper pay and food from the closed trips, plus the advances, allowances and fixed pay entered here. Salary is not included."
        actions={canWrite ? <button type="button" className={primaryButton} onClick={() => setPaying({ driverId: "" })}><Wallet className="h-4 w-4" aria-hidden="true" />Record a payment</button> : null} />
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
        <MonthPicker value={month} onChange={setMonth} id="pay-month" />
        <p className="pb-2 text-[13px] text-muted-foreground" role="status">{monthLabel(month)} · {count(rows.length)} driver{rows.length === 1 ? "" : "s"}</p>
      </div>
      <p className="text-[12.5px] text-muted-foreground" data-testid="driver-pay-hint">Total = incentive + helper pay + food + allowance + fixed pay + other; advances are taken off in Net payable.</p>
      {query.isLoading ? <LoadingState label="Loading driver pay…" /> : query.isError ? <ErrorState title="Driver pay did not load" message={apiError(query.error)} onRetry={() => query.refetch()} /> : !rows.length ? (
        <EmptyQueryState title="No driver pay this month" message="Closed trips and payments of the month show here, one row per driver." />
      ) : (
        <DataTable dense rows={rows} columns={columns} rowKey={(row) => row.driver_id} onRowClick={(row) => setDrill(row)} rowLabel={(row) => `Open ${row.driver_name}'s trips and payments`} totals={totals} testId="driver-pay" caption={`Driver pay, ${monthLabel(month)}`}
          cardTitle={(row) => <span className="flex justify-between gap-2"><span>{row.driver_name}</span><span className="tabular-nums">{money(net(row))}</span></span>} />
      )}
      <PaymentSheet open={Boolean(paying)} driverId={paying?.driverId || ""} month={month} onOpenChange={(open) => !open && setPaying(null)} />
      <DriverMonthSheet row={drill} month={month} canWrite={canWrite} onClose={() => setDrill(null)} onPay={(driverId) => setPaying({ driverId })} />
    </div>
  )
}

function PaymentSheet({ open, driverId, month, onOpenChange }: { open: boolean; driverId: string; month: string; onOpenChange: (open: boolean) => void }) {
  const drivers = useDrivers(open)
  const { create } = useDriverPayMutations()
  const inMonth = month === thisMonth() ? todayIst() : monthEnd(month)
  const [form, setForm] = useState({ driver_id: driverId, date: inMonth, kind: "ADVANCE" as DriverPaymentKind, amount: "", note: "" })
  const [touched, setTouched] = useState(false)
  useEffect(() => { if (open) { setForm({ driver_id: driverId, date: inMonth, kind: "ADVANCE", amount: "", note: "" }); setTouched(false); create.reset() } }, [open, driverId]) // eslint-disable-line react-hooks/exhaustive-deps
  const errors: string[] = []
  if (!form.driver_id) errors.push("Pick the driver.")
  if (!(Number(form.amount) > 0)) errors.push("Type the amount.")
  if (!form.date) errors.push("Pick the date.")
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title="Record a driver payment" description="Advances, allowances, fixed pay or other amounts paid to a driver." testId="driver-payment"
      footer={<div className="flex justify-end gap-2"><button type="button" className={secondaryButton} onClick={() => onOpenChange(false)}>Cancel</button>
        <button type="button" className={primaryButton} disabled={create.isPending} onClick={() => { setTouched(true); if (!errors.length) create.mutate({ driver_id: form.driver_id, date: form.date, kind: form.kind, amount: Number(form.amount), note: form.note.trim() || undefined }, { onSuccess: () => onOpenChange(false) }) }}>
          {create.isPending ? "Saving…" : `Save${form.amount ? ` ${money(form.amount)}` : ""}`}</button></div>}>
      <div className="space-y-3">
        <Field label="Driver" htmlFor="dp-driver" required><select id="dp-driver" className={inputClass} value={form.driver_id} onChange={(event) => setForm({ ...form, driver_id: event.target.value })}><option value="">Pick a driver</option>{(drivers.data?.items || []).filter((row) => row.active || row.id === form.driver_id).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></Field>
        <div className="space-y-1"><span className="block text-[12.5px] font-semibold text-muted-foreground">Kind</span>
          <Segmented<DriverPaymentKind> kind="choice" label="Payment kind" value={form.kind} onChange={(kind) => setForm({ ...form, kind })} options={KINDS.map((value) => ({ value, label: PAYMENT_KIND_LABEL[value] }))} /></div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Date" htmlFor="dp-date" required><input id="dp-date" type="date" max={todayIst()} className={inputClass} value={form.date} onChange={(event) => setForm({ ...form, date: event.target.value })} /></Field>
          <Field label="Amount" htmlFor="dp-amount" required><NumberInput id="dp-amount" prefix="₹" value={form.amount} onChange={(amount) => setForm({ ...form, amount })} step="0.01" /></Field>
        </div>
        <Field label="Note" htmlFor="dp-note"><input id="dp-note" className={inputClass} value={form.note} onChange={(event) => setForm({ ...form, note: event.target.value })} placeholder="Optional" /></Field>
        {touched && errors.length ? <Notice tone="error">{errors.join(" ")}</Notice> : null}
        {create.isError ? <Notice tone="error">{apiError(create.error)}</Notice> : null}
      </div>
    </Sheet>
  )
}

function DriverMonthSheet({ row, month, canWrite, onClose, onPay }: { row: DriverPayRow | null; month: string; canWrite: boolean; onClose: () => void; onPay: (driverId: string) => void }) {
  const trips = useTrips({ status: "CLOSED", from: monthStart(month), to: monthEnd(month) }, Boolean(row))
  const payments = useDriverPayments({ driver_id: row?.driver_id, month }, Boolean(row))
  const { voidPayment } = useDriverPayMutations()
  const [voiding, setVoiding] = useState<DriverPayment | null>(null)
  const mine = useMemo(() => (trips.data?.items || []).filter((trip) => trip.driver_id === row?.driver_id), [trips.data, row?.driver_id])
  const tripColumns: Array<TableColumn<Trip>> = [
    { key: "no", label: "Trip", value: (trip) => trip.trip_no, render: (trip) => <Link className="inline-flex min-h-11 items-center whitespace-nowrap font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-0" href={`/transport/trips?trip=${trip.id}`}>{trip.trip_no}</Link> },
    { key: "date", label: "Date", value: (trip) => trip.trip_date, render: (trip) => day(trip.trip_date) },
    { key: "vehicle", label: "Vehicle", value: (trip) => trip.vehicle_no || "", render: (trip) => trip.vehicle_no || "—" },
    { key: "km", label: "Km", align: "right", value: (trip) => trip.actual_km, render: (trip) => km(trip.actual_km) },
    { key: "inc", label: "Incentive", align: "right", value: (trip) => trip.incentive, render: (trip) => money(trip.incentive, "₹0.00") },
    { key: "helper", label: "Helper pay", align: "right", value: (trip) => trip.helper_pay, render: (trip) => money(trip.helper_pay, "₹0.00") },
    { key: "food", label: "Food", align: "right", value: (trip) => trip.food, render: (trip) => money(trip.food, "₹0.00") },
  ]
  return (
    <>
      <Sheet open={Boolean(row)} onOpenChange={(open) => !open && onClose()} wide title={row ? `${row.driver_name} · ${monthLabel(month)}` : ""} description={row ? `${count(row.trips)} trips · ${km(row.km)} · total ${money(row.total)} · net payable ${money(net(row))}` : undefined} testId="driver-month"
        footer={row && canWrite ? <div className="flex justify-end"><button type="button" className={primaryButton} onClick={() => onPay(row.driver_id)}><Plus className="h-4 w-4" aria-hidden="true" />Record a payment</button></div> : undefined}>
        <div className="space-y-4">
          <section className="space-y-2">
            <h3 className="text-[13.5px] font-semibold">Trips</h3>
            {trips.isLoading ? <LoadingState label="Loading trips…" /> : trips.isError ? <ErrorState message={apiError(trips.error)} onRetry={() => trips.refetch()} /> :
              <DataTable rows={mine} columns={tripColumns} rowKey={(trip) => trip.id} empty="No closed trip this month." caption="Driver's trips" />}
          </section>
          <section className="space-y-2">
            <h3 className="text-[13.5px] font-semibold">Payments</h3>
            {payments.isLoading ? <LoadingState label="Loading payments…" /> : payments.isError ? <ErrorState message={apiError(payments.error)} onRetry={() => payments.refetch()} /> : (payments.data?.items || []).length ? (
              <ul className="divide-y divide-border rounded-lg border border-border">
                {(payments.data?.items || []).map((payment) => (
                  <li key={payment.id} className={cn("flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[13px]", payment.status === "VOID" ? "opacity-60" : "")}>
                    <span><span className="font-semibold">{PAYMENT_KIND_LABEL[payment.kind]}</span> · {day(payment.date)}{payment.note ? <span className="text-muted-foreground"> · {payment.note}</span> : null}{payment.status === "VOID" ? <Chip tone="rose" className="ml-1">Void</Chip> : null}</span>
                    <span className="flex items-center gap-2"><span className="font-semibold tabular-nums">{money(payment.amount)}</span>
                      {canWrite && payment.status !== "VOID" ? <button type="button" className="grid h-11 w-11 place-items-center rounded-lg border border-border hover:bg-muted sm:h-8 sm:w-8" aria-label={`Void ${PAYMENT_KIND_LABEL[payment.kind]} of ${money(payment.amount)}`} onClick={() => setVoiding(payment)}><Trash2 className="h-3.5 w-3.5" aria-hidden="true" /></button> : null}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-[13px] text-muted-foreground">No payment this month.</p>}
          </section>
        </div>
      </Sheet>
      <ReasonSheet open={Boolean(voiding)} onOpenChange={(open) => !open && setVoiding(null)} title="Void this payment?" description={voiding ? `${PAYMENT_KIND_LABEL[voiding.kind]} of ${money(voiding.amount)} on ${day(voiding.date)}.` : undefined}
        confirmLabel="Void payment" busy={voidPayment.isPending} error={voidPayment.isError ? apiError(voidPayment.error) : undefined}
        onConfirm={(reason) => voiding && voidPayment.mutate({ id: voiding.id, reason }, { onSuccess: () => setVoiding(null) })} />
    </>
  )
}

export default function Page() {
  return <RoleGate allow={[...TRANSPORT_ROLES.costs]}><DriverPayPage /></RoleGate>
}
