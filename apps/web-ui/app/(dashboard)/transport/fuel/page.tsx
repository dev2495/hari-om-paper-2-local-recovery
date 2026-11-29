"use client"

/**
 * Transport › Fuel (R3, 29 Nov 2026): a fast fill entry (phone first), the fills with month totals per vehicle,
 * and the account of a fuel station the plant buys on credit (balance, ledger, payments), like their
 * "GAS REFILLING TEMPO" and Tanu Motors sheets. The quantity unit follows the vehicle's fuel (L or kg).
 */
import { Fuel, Pencil, Plus, Trash2, Wallet } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import { Chip, Panel } from "@/components/inventory/stock-ui"
import { vehicleOption } from "@/components/transport/challan-transport"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { Field, Notice, NumberInput, ReasonSheet, SearchSelect, apiError, inputClass, primaryButton, secondaryButton, toNumber, toText, useTransportAccess } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { Segmented } from "@/components/workspace/segmented"
import { useFuel, useFuelMutations, useFuelStations, useMasterMutations, useStationLedger, useVehicles } from "@/hooks/use-transport"
import type { FuelEntry, PaidBy, StationLedgerRow } from "@/lib/api-transport"
import { FUEL_LABEL, PAID_BY_LABEL, TRANSPORT_ROLES, count, day, fuelQty, fuelUnitFor, km, monthStart, money, round2, thisMonth, todayIst } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

type Form = { date: string; vehicle_id: string | null; qty: string; rate: string; amount: string; amountTyped: boolean; station_id: string; bill_no: string; odometer_km: string; paid_by: PaidBy; notes: string }
const blankForm = (keep?: Partial<Form>): Form => ({ date: todayIst(), vehicle_id: null, qty: "", rate: "", amount: "", amountTyped: false, station_id: "", bill_no: "", odometer_km: "", paid_by: "CASH", notes: "", ...keep })

function FuelPage() {
  const access = useTransportAccess()
  const canWrite = access.can("costs") && !access.allPlants
  const vehicles = useVehicles()
  const stations = useFuelStations()
  const { create, update, voidEntry } = useFuelMutations()
  const [form, setForm] = useState<Form>(() => blankForm())
  const [editing, setEditing] = useState<FuelEntry | null>(null)
  const [touched, setTouched] = useState(false)
  const [notice, setNotice] = useState<{ tone: "ok" | "warn"; text: string } | null>(null)
  const [voiding, setVoiding] = useState<FuelEntry | null>(null)
  const [filter, setFilter] = useState({ vehicle_id: "", station_id: "", from: monthStart(thisMonth()), to: todayIst() })
  const fuel = useFuel({ vehicle_id: filter.vehicle_id || undefined, station_id: filter.station_id || undefined, from: filter.from || undefined, to: filter.to || undefined })

  const fleet = (vehicles.data?.items || []).filter((row) => (row.active || row.id === form.vehicle_id) && row.fuel_type !== "NONE")
  const vehicle = fleet.find((row) => row.id === form.vehicle_id) || null
  const unit = vehicle ? vehicle.fuel_unit ?? fuelUnitFor(vehicle.fuel_type) : null
  const stationList = (stations.data?.items || []).filter((row) => row.active || row.id === form.station_id)
  const station = stationList.find((row) => row.id === form.station_id) || null
  const auto = toNumber(form.qty) != null && toNumber(form.rate) != null ? round2(Number(form.qty) * Number(form.rate)) : null
  const amount = form.amountTyped ? form.amount : auto != null ? String(auto) : ""
  const set = (patch: Partial<Form>) => setForm((current) => ({ ...current, ...patch }))

  const errors: Record<string, string> = {}
  if (!form.date) errors.date = "Pick the date."
  if (!form.vehicle_id) errors.vehicle = "Pick the vehicle."
  if (!(Number(form.qty) > 0)) errors.qty = "Quantity is more than 0."
  if (!(Number(form.rate) > 0)) errors.rate = "Rate is more than 0."
  if (form.amountTyped && !(Number(form.amount) >= 0)) errors.amount = "Type the amount."
  if (form.paid_by === "ACCOUNT" && !station?.has_account) errors.paid_by = "Station account needs a station that keeps an account."
  const odoLow = form.odometer_km && vehicle?.last_odometer_km != null && Number(form.odometer_km) < vehicle.last_odometer_km
  const typedOff = form.amountTyped && auto != null && Math.abs(Number(form.amount) - auto) >= 1

  useEffect(() => { if (form.paid_by === "ACCOUNT" && station && !station.has_account) set({ paid_by: "CASH" }) }, [station]) // eslint-disable-line react-hooks/exhaustive-deps

  const save = () => {
    setTouched(true)
    setNotice(null)
    if (Object.keys(errors).length || !form.vehicle_id) return
    const body = {
      date: form.date, vehicle_id: form.vehicle_id, qty: Number(form.qty), rate: Number(form.rate),
      ...(form.amountTyped ? { amount: Number(form.amount) } : {}),
      station_id: form.station_id || null, bill_no: form.bill_no.trim() || undefined, odometer_km: toNumber(form.odometer_km) ?? null, paid_by: form.paid_by, notes: form.notes.trim() || undefined,
    }
    const done = (saved: FuelEntry) => {
      setNotice({ tone: saved.flags?.length || odoLow ? "warn" : "ok", text: `${editing ? "Saved" : "Fill saved"}: ${saved.vehicle_no || vehicle?.vehicle_no} · ${fuelQty(saved.qty, saved.unit || unit)} · ${money(saved.amount)}${odoLow ? ". The odometer is below the last reading; the fill is flagged." : "."}` })
      setEditing(null)
      setTouched(false)
      setForm(blankForm({ date: form.date, station_id: form.station_id, paid_by: form.paid_by }))
    }
    if (editing) update.mutate({ id: editing.id, body }, { onSuccess: done })
    else create.mutate(body, { onSuccess: done })
  }
  const startEdit = (row: FuelEntry) => {
    setEditing(row); setTouched(false); setNotice(null)
    setForm({ date: row.date, vehicle_id: row.vehicle_id, qty: toText(row.qty), rate: toText(row.rate), amount: toText(row.amount), amountTyped: Math.abs(row.amount - round2(row.qty * row.rate)) >= 0.01, station_id: row.station_id || "", bill_no: row.bill_no || "", odometer_km: toText(row.odometer_km), paid_by: row.paid_by, notes: row.notes || "" })
    window.requestAnimationFrame(() => document.getElementById("fuel-entry")?.scrollIntoView({ behavior: "smooth", block: "start" }))
  }
  const mutation = editing ? update : create
  const err = (key: string) => (touched ? errors[key] : undefined)

  const rows = fuel.data?.items || []
  const liveRows = rows.filter((row) => row.status !== "VOID")
  const perVehicle = useMemo(() => {
    const map = new Map<string, { vehicle_no: string; unit: string | null; fills: number; qty: number; amount: number }>()
    for (const row of liveRows) {
      const entry = map.get(row.vehicle_id) || { vehicle_no: row.vehicle_no, unit: row.unit, fills: 0, qty: 0, amount: 0 }
      entry.fills += 1; entry.qty += Number(row.qty) || 0; entry.amount += Number(row.amount) || 0
      map.set(row.vehicle_id, entry)
    }
    return Array.from(map.values()).sort((a, b) => b.amount - a.amount)
  }, [liveRows])

  const columns: Array<TableColumn<FuelEntry>> = [
    { key: "date", label: "Date", value: (row) => row.date, render: (row) => day(row.date) },
    { key: "vehicle", label: "Vehicle", value: (row) => row.vehicle_no, render: (row) => <span className="whitespace-nowrap font-semibold">{row.vehicle_no}</span> },
    { key: "qty", label: "Qty", align: "right", value: (row) => row.qty, render: (row) => fuelQty(row.qty, row.unit) },
    { key: "rate", label: "Rate", align: "right", value: (row) => row.rate, render: (row) => `${money(row.rate)}${row.unit ? `/${row.unit}` : ""}` },
    { key: "amount", label: "Amount", align: "right", value: (row) => row.amount, render: (row) => money(row.amount) },
    { key: "station", label: "Station", value: (row) => row.station_name || "", render: (row) => row.station_name || "—" },
    { key: "bill", label: "Bill no.", value: (row) => row.bill_no || "", render: (row) => row.bill_no || "—" },
    { key: "odo", label: "Odometer", align: "right", value: (row) => row.odometer_km, render: (row) => <span>{km(row.odometer_km)}{row.flags?.length ? <Chip tone="amber" className="ml-1">Check</Chip> : null}</span> },
    { key: "paid", label: "Paid by", value: (row) => PAID_BY_LABEL[row.paid_by], render: (row) => <span>{PAID_BY_LABEL[row.paid_by] || row.paid_by}{row.status === "VOID" ? <Chip tone="rose" className="ml-1">Void</Chip> : null}</span> },
    ...(canWrite ? [{ key: "act", label: "Actions", plain: true, render: (row: FuelEntry) => row.status === "VOID" ? null : (
      <span className="flex gap-1">
        <button type="button" className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-border px-2 text-[12.5px] font-semibold hover:bg-muted sm:min-h-8" onClick={() => startEdit(row)} aria-label={`Edit fill of ${row.vehicle_no} on ${day(row.date)}`}><Pencil className="h-3.5 w-3.5" aria-hidden="true" />Edit</button>
        <button type="button" className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-border px-2 text-[12.5px] font-semibold hover:bg-muted sm:min-h-8" onClick={() => setVoiding(row)} aria-label={`Void fill of ${row.vehicle_no} on ${day(row.date)}`}><Trash2 className="h-3.5 w-3.5" aria-hidden="true" />Void</button>
      </span>
    ) }] : []),
  ]

  return (
    <div className="space-y-4">
      <PageHeader title="Fuel" description="Every fill: vehicle, quantity (L or kg, as the vehicle's fuel), rate, station, bill no. and the odometer. Mileage and ₹/km in the reports come from here." />

      {canWrite ? (
        <Panel title={editing ? `Edit fill · ${editing.vehicle_no} · ${day(editing.date)}` : "Record a fill"} icon={Fuel} testId="fuel-entry" className="scroll-mt-4" bodyClassName="p-4 sm:p-5">
          <form id="fuel-entry" className="space-y-3" noValidate onSubmit={(event) => { event.preventDefault(); save() }}>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
              <Field label="Date" htmlFor="fuel-date" required error={err("date")}><input id="fuel-date" type="date" max={todayIst()} className={inputClass} value={form.date} onChange={(event) => set({ date: event.target.value })} /></Field>
              <Field label="Vehicle" htmlFor="fuel-vehicle" required error={err("vehicle")} className="col-span-2 lg:col-span-2"
                hint={vehicle ? `${FUEL_LABEL[vehicle.fuel_type]} in ${unit || "—"}${vehicle.last_odometer_km != null ? ` · last odometer ${km(vehicle.last_odometer_km)}` : ""}` : undefined}>
                <SearchSelect id="fuel-vehicle" ariaLabel="Vehicle" value={form.vehicle_id} onChange={(id) => set({ vehicle_id: id })} options={fleet.map(vehicleOption)} placeholder={vehicles.isLoading ? "Loading vehicles…" : "Search vehicle no."} testId="fuel-vehicle" />
              </Field>
              <Field label="Quantity" htmlFor="fuel-qty" required error={err("qty")}><NumberInput id="fuel-qty" value={form.qty} onChange={(value) => set({ qty: value })} suffix={unit || "qty"} step="0.01" testId="fuel-qty" /></Field>
              <Field label="Rate" htmlFor="fuel-rate" required error={err("rate")}><NumberInput id="fuel-rate" prefix="₹" value={form.rate} onChange={(value) => set({ rate: value })} suffix={unit ? `/${unit}` : undefined} step="0.01" testId="fuel-rate" /></Field>
              <Field label="Amount" htmlFor="fuel-amount" error={err("amount")} hint={form.amountTyped ? (typedOff ? <span className="text-signal-amber-ink">Differs from qty × rate ({money(auto)}). <button type="button" className="font-semibold underline" onClick={() => set({ amountTyped: false })}>Use it</button></span> : "Typed from the bill") : "Qty × rate; type to change"}>
                <NumberInput id="fuel-amount" prefix="₹" value={amount} onChange={(value) => set({ amount: value, amountTyped: true })} step="0.01" testId="fuel-amount" />
              </Field>
              <Field label="Station" htmlFor="fuel-station">
                <select id="fuel-station" className={inputClass} value={form.station_id} onChange={(event) => set({ station_id: event.target.value })}>
                  <option value="">Not recorded</option>
                  {stationList.map((row) => <option key={row.id} value={row.id}>{row.name}{row.has_account ? " (account)" : ""}</option>)}
                </select>
              </Field>
              <Field label="Bill no." htmlFor="fuel-bill"><input id="fuel-bill" className={inputClass} value={form.bill_no} onChange={(event) => set({ bill_no: event.target.value })} autoComplete="off" /></Field>
              <Field label="Odometer" htmlFor="fuel-odo" hint={odoLow ? <span className="text-signal-amber-ink">Below the last reading; saved with a flag.</span> : "Recommended"}>
                <NumberInput id="fuel-odo" value={form.odometer_km} onChange={(value) => set({ odometer_km: value })} suffix="km" step="0.1" invalid={Boolean(odoLow)} />
              </Field>
              <div className="col-span-2 space-y-1 lg:col-span-2">
                <span className="block text-[12.5px] font-semibold text-muted-foreground">Paid by</span>
                <Segmented<PaidBy> kind="choice" label="Paid by" value={form.paid_by} onChange={(value) => set({ paid_by: value })} fill
                  options={(["CASH", "ACCOUNT", "OTHER"] as PaidBy[]).map((value) => ({ value, label: PAID_BY_LABEL[value], disabled: value === "ACCOUNT" && !station?.has_account }))} />
                {err("paid_by") ? <p className="text-[12px] font-medium text-signal-rose-ink">{err("paid_by")}</p> : null}
              </div>
              <Field label="Notes" htmlFor="fuel-notes" className="col-span-2"><input id="fuel-notes" className={inputClass} value={form.notes} onChange={(event) => set({ notes: event.target.value })} placeholder="Optional" /></Field>
            </div>
            {mutation.isError ? <Notice tone="error">{apiError(mutation.error)}</Notice> : null}
            {notice ? <Notice tone={notice.tone} onClose={() => setNotice(null)} testId="fuel-saved">{notice.text}</Notice> : null}
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              {editing ? <button type="button" className={secondaryButton} onClick={() => { setEditing(null); setForm(blankForm()); setTouched(false) }}>Cancel edit</button> : null}
              <button type="submit" className={cn(primaryButton, "w-full sm:w-auto")} disabled={mutation.isPending} data-testid="fuel-save"><Plus className="h-4 w-4" aria-hidden="true" />{mutation.isPending ? "Saving…" : editing ? "Save changes" : `Save fill${amount ? ` · ${money(amount)}` : ""}`}</button>
            </div>
          </form>
        </Panel>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
            <div className="min-w-[150px] flex-1 space-y-1"><label htmlFor="fuel-f-vehicle" className="text-[12.5px] font-semibold text-muted-foreground">Vehicle</label>
              <select id="fuel-f-vehicle" className={inputClass} value={filter.vehicle_id} onChange={(event) => setFilter({ ...filter, vehicle_id: event.target.value })}><option value="">All vehicles</option>{(vehicles.data?.items || []).filter((row) => row.fuel_type !== "NONE").map((row) => <option key={row.id} value={row.id}>{row.vehicle_no}</option>)}</select></div>
            <div className="min-w-[150px] flex-1 space-y-1"><label htmlFor="fuel-f-station" className="text-[12.5px] font-semibold text-muted-foreground">Station</label>
              <select id="fuel-f-station" className={inputClass} value={filter.station_id} onChange={(event) => setFilter({ ...filter, station_id: event.target.value })}><option value="">All stations</option>{(stations.data?.items || []).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></div>
            <div className="min-w-[140px] flex-1 space-y-1"><label htmlFor="fuel-f-from" className="text-[12.5px] font-semibold text-muted-foreground">From</label><input id="fuel-f-from" type="date" className={inputClass} value={filter.from} onChange={(event) => setFilter({ ...filter, from: event.target.value })} /></div>
            <div className="min-w-[140px] flex-1 space-y-1"><label htmlFor="fuel-f-to" className="text-[12.5px] font-semibold text-muted-foreground">To</label><input id="fuel-f-to" type="date" className={inputClass} value={filter.to} onChange={(event) => setFilter({ ...filter, to: event.target.value })} /></div>
          </div>
          {fuel.isLoading ? <LoadingState label="Loading fills…" /> : fuel.isError ? <ErrorState title="The fills did not load" message={apiError(fuel.error)} onRetry={() => fuel.refetch()} /> : (
            <>
              <DataTable rows={rows} columns={columns} rowKey={(row) => row.id} testId="fuel-list" caption="Fuel fills" empty="No fill in these dates."
                totals={{ amount: money(liveRows.reduce((sum, row) => sum + Number(row.amount || 0), 0)) }}
                cardTitle={(row) => <span className="flex justify-between gap-2"><span>{row.vehicle_no} · {day(row.date)}</span><span className="tabular-nums">{money(row.amount)}</span></span>} />
              {perVehicle.length ? (
                <Panel title="Totals per vehicle" description={`${day(filter.from)} to ${day(filter.to)} · void fills left out`} bodyClassName="p-0" testId="fuel-totals">
                  <ul className="divide-y divide-border">
                    {perVehicle.map((row) => (
                      <li key={row.vehicle_no} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-[13px]">
                        <span className="font-semibold">{row.vehicle_no} <span className="font-normal text-muted-foreground">· {count(row.fills)} fill{row.fills === 1 ? "" : "s"}</span></span>
                        <span className="tabular-nums">{fuelQty(row.qty, row.unit)} · <span className="font-semibold">{money(row.amount)}</span>{row.qty > 0 ? <span className="text-muted-foreground"> · avg {money(row.amount / row.qty)}{row.unit ? `/${row.unit}` : ""}</span> : null}</span>
                      </li>
                    ))}
                  </ul>
                </Panel>
              ) : null}
            </>
          )}
        </div>
        <StationAccount canWrite={canWrite} range={{ from: filter.from, to: filter.to }} />
      </div>

      <ReasonSheet open={Boolean(voiding)} onOpenChange={(open) => !open && setVoiding(null)} title="Void this fill?" description={voiding ? `${voiding.vehicle_no} · ${day(voiding.date)} · ${fuelQty(voiding.qty, voiding.unit)} · ${money(voiding.amount)}. It stays in the list as Void.` : undefined}
        confirmLabel="Void fill" busy={voidEntry.isPending} error={voidEntry.isError ? apiError(voidEntry.error) : undefined}
        onConfirm={(reason) => voiding && voidEntry.mutate({ id: voiding.id, reason }, { onSuccess: () => setVoiding(null) })} />
    </div>
  )
}

/** A fuel station's credit account: balance, ledger, record a payment. */
function StationAccount({ canWrite, range }: { canWrite: boolean; range: { from: string; to: string } }) {
  const stations = useFuelStations()
  const accounts = (stations.data?.items || []).filter((row) => row.has_account)
  const [stationId, setStationId] = useState("")
  const station = accounts.find((row) => row.id === stationId) || accounts[0] || null
  const ledger = useStationLedger(station?.id, range)
  const { stationPayment } = useMasterMutations()
  const [pay, setPay] = useState({ date: todayIst(), amount: "", ref: "", note: "" })
  const [touched, setTouched] = useState(false)
  const [saved, setSaved] = useState("")
  if (stations.isLoading) return <LoadingState label="Loading stations…" />
  if (!accounts.length) return <Panel title="Station account" icon={Wallet}><p className="text-[13px] text-muted-foreground">No fuel station keeps a credit account. Tick it on the station in Masters › Transport › Fuel stations.</p></Panel>
  const amountError = touched && !(Number(pay.amount) > 0) ? "Type the amount paid." : undefined
  const columns: Array<TableColumn<StationLedgerRow>> = [
    { key: "date", label: "Date", value: (row) => row.date, render: (row) => day(row.date) },
    { key: "kind", label: "Entry", value: (row) => (row.kind === "FILL" ? "Fill" : "Payment"), render: (row) => <span>{row.kind === "FILL" ? "Fill" : <Chip tone="emerald">Payment</Chip>}{row.ref ? <span className="block text-[12px] text-muted-foreground">{row.ref}</span> : null}</span> },
    { key: "amount", label: "Amount", align: "right", value: (row) => row.amount, render: (row) => (row.kind === "PAYMENT" ? `−${money(row.amount)}` : money(row.amount)) },
    { key: "balance", label: "We owe", align: "right", value: (row) => row.balance, render: (row) => money(row.balance) },
  ]
  return (
    <Panel title="Station account" icon={Wallet} description="Fills on account add to what we owe; payments reduce it." testId="station-account" bodyClassName="space-y-3 p-4">
      {accounts.length > 1 ? (
        <Field label="Station" htmlFor="acct-station"><select id="acct-station" className={inputClass} value={station?.id || ""} onChange={(event) => setStationId(event.target.value)}>{accounts.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></Field>
      ) : <p className="text-[13.5px] font-semibold">{station?.name}</p>}
      <div className="rounded-xl border border-border bg-[hsl(var(--surface-2))] px-3 py-2.5">
        <p className="text-[12px] font-semibold text-muted-foreground">We owe now</p>
        <p className="text-[22px] font-bold tabular-nums" data-testid="station-balance">{money(station?.balance)}</p>
      </div>
      {ledger.isLoading ? <LoadingState label="Loading the ledger…" /> : ledger.isError ? <ErrorState message={apiError(ledger.error)} onRetry={() => ledger.refetch()} /> :
        <DataTable rows={ledger.data || []} columns={columns} rowKey={(row) => `${row.date}-${row.kind}-${row.ref}-${row.balance}`} empty="No fill or payment in these dates." testId="station-ledger" caption="Station ledger" />}
      {canWrite ? (
        <form className="space-y-2 rounded-xl border border-border p-3" noValidate onSubmit={(event) => {
          event.preventDefault(); setTouched(true); setSaved("")
          if (!(Number(pay.amount) > 0) || !station) return
          stationPayment.mutate({ id: station.id, body: { date: pay.date, amount: Number(pay.amount), ref: pay.ref.trim() || undefined, note: pay.note.trim() || undefined } },
            { onSuccess: () => { setSaved(`Payment of ${money(pay.amount)} recorded.`); setPay({ date: todayIst(), amount: "", ref: "", note: "" }); setTouched(false) } })
        }}>
          <p className="text-[13px] font-semibold">Record a payment</p>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Date" htmlFor="pay-date"><input id="pay-date" type="date" max={todayIst()} className={inputClass} value={pay.date} onChange={(event) => setPay({ ...pay, date: event.target.value })} /></Field>
            <Field label="Amount" htmlFor="pay-amount" required error={amountError}><NumberInput id="pay-amount" prefix="₹" value={pay.amount} onChange={(value) => setPay({ ...pay, amount: value })} step="0.01" /></Field>
            <Field label="Ref (cheque / UTR)" htmlFor="pay-ref"><input id="pay-ref" className={inputClass} value={pay.ref} onChange={(event) => setPay({ ...pay, ref: event.target.value })} /></Field>
            <Field label="Note" htmlFor="pay-note"><input id="pay-note" className={inputClass} value={pay.note} onChange={(event) => setPay({ ...pay, note: event.target.value })} /></Field>
          </div>
          {stationPayment.isError ? <Notice tone="error">{apiError(stationPayment.error)}</Notice> : null}
          {saved ? <Notice tone="ok">{saved}</Notice> : null}
          <button type="submit" className={cn(primaryButton, "w-full")} disabled={stationPayment.isPending}>{stationPayment.isPending ? "Saving…" : "Record payment"}</button>
        </form>
      ) : null}
    </Panel>
  )
}

export default function Page() {
  return <RoleGate allow={[...TRANSPORT_ROLES.costs]}><FuelPage /></RoleGate>
}
