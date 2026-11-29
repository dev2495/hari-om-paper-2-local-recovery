"use client"

/**
 * Add / edit forms of the transport masters (R3, 29 Nov 2026): vehicle, driver, transporter, fuel station.
 * Side sheet on a computer, bottom sheet on a phone. Every field labelled; checks in plain words.
 */
import { Plus, Trash2, X } from "lucide-react"
import { useEffect, useMemo, useState } from "react"

import { Chip } from "@/components/inventory/stock-ui"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { Field, Notice, NumberInput, apiError, inputClass, primaryButton, secondaryButton, toNumber, toText } from "@/components/transport/transport-ui"
import { useDrivers, useMasterMutations } from "@/hooks/use-transport"
import type { DocType, Driver, FuelStation, FuelType, Transporter, Vehicle, VehicleDocument, VehicleType } from "@/lib/api-transport"
import {
  DOC_LABEL, DOC_TYPES, FUEL_LABEL, POSITION_LABEL, TYRE_PRESETS, VEHICLE_TYPE_LABEL, defaultTyrePositions, docState, fuelUnitFor,
  normaliseVehicleNo, positionLabel, todayIst, vehicleKey,
} from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const VEHICLE_TYPES = Object.keys(VEHICLE_TYPE_LABEL) as VehicleType[]
const FUEL_TYPES = Object.keys(FUEL_LABEL) as FuelType[]
const PHONE = /^[+]?[\d\s-]{10,15}$/
const GSTIN = /^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$/

function Footer({ busy, onCancel, onSave, saveLabel }: { busy: boolean; onCancel: () => void; onSave: () => void; saveLabel: string }) {
  return (
    <div className="flex justify-end gap-2">
      <button type="button" className={secondaryButton} onClick={onCancel}>Cancel</button>
      <button type="button" className={primaryButton} disabled={busy} onClick={onSave} data-testid="transport-master-save">{busy ? "Saving…" : saveLabel}</button>
    </div>
  )
}

function ActiveToggle({ id, checked, onChange }: { id: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <label htmlFor={id} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border border-border bg-muted/50 px-3 py-2 text-[13.5px]">
      <input id={id} type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span><span className="font-semibold">Active</span> <span className="text-muted-foreground">· a disabled record stays in old trips and reports but is not offered in pickers</span></span>
    </label>
  )
}

// ── Vehicle ────────────────────────────────────────────────────────────────────────────────────
type VehicleFormState = {
  vehicle_no: string; vehicle_type: VehicleType | ""; make: string; model: string; body_size: string; capacity_kg: string; fuel_type: FuelType
  default_driver_id: string; opening_odometer_km: string; opening_odometer_date: string; service_interval_km: string; service_interval_months: string
  tyre_positions: string[]; documents: VehicleDocument[]; notes: string; active: boolean
}
function vehicleState(vehicle?: Vehicle | null): VehicleFormState {
  return {
    vehicle_no: vehicle?.vehicle_no || "", vehicle_type: vehicle?.vehicle_type || "", make: vehicle?.make || "", model: vehicle?.model || "",
    body_size: vehicle?.body_size || "", capacity_kg: toText(vehicle?.capacity_kg), fuel_type: vehicle?.fuel_type || "CNG",
    default_driver_id: vehicle?.default_driver_id || "", opening_odometer_km: toText(vehicle?.opening_odometer_km), opening_odometer_date: vehicle?.opening_odometer_date || (vehicle ? "" : todayIst()),
    service_interval_km: toText(vehicle?.service_interval_km), service_interval_months: toText(vehicle?.service_interval_months),
    tyre_positions: vehicle?.tyre_positions?.length ? [...vehicle.tyre_positions] : [], documents: (vehicle?.documents || []).map((row) => ({ ...row })),
    notes: vehicle?.notes || "", active: vehicle?.active ?? true,
  }
}

export function VehicleFormSheet({ open, onOpenChange, vehicle, existing, onSaved, initialNumber }: {
  open: boolean; onOpenChange: (open: boolean) => void; vehicle?: Vehicle | null; existing: Vehicle[]; onSaved?: (vehicle: Vehicle) => void
  /** A new vehicle with this number filled in (Trips › Unlinked challans: the number typed on the challan). */
  initialNumber?: string
}) {
  const [form, setForm] = useState<VehicleFormState>(() => ({ ...vehicleState(vehicle), ...(!vehicle && initialNumber ? { vehicle_no: initialNumber } : {}) }))
  const [touched, setTouched] = useState(false)
  const [newPosition, setNewPosition] = useState("")
  const { saveVehicle } = useMasterMutations()
  const drivers = useDrivers(open)
  useEffect(() => { if (open) { setForm({ ...vehicleState(vehicle), ...(!vehicle && initialNumber ? { vehicle_no: initialNumber } : {}) }); setTouched(false); saveVehicle.reset() } }, [open, vehicle]) // eslint-disable-line react-hooks/exhaustive-deps
  const set = <K extends keyof VehicleFormState>(key: K, value: VehicleFormState[K]) => setForm((current) => ({ ...current, [key]: value }))
  const unit = fuelUnitFor(form.fuel_type)

  const errors = useMemo(() => {
    const out: Partial<Record<keyof VehicleFormState | "doc", string>> = {}
    const key = vehicleKey(form.vehicle_no)
    if (!key) out.vehicle_no = "Type the vehicle number."
    else if (existing.some((row) => row.id !== vehicle?.id && vehicleKey(row.vehicle_no) === key)) out.vehicle_no = "This vehicle number is already in the master."
    if (!form.vehicle_type) out.vehicle_type = "Pick the vehicle type."
    if (form.capacity_kg && !(Number(form.capacity_kg) >= 0)) out.capacity_kg = "Capacity is 0 kg or more."
    if (form.opening_odometer_km && !(Number(form.opening_odometer_km) >= 0)) out.opening_odometer_km = "Odometer is 0 km or more."
    if (form.opening_odometer_km && !form.opening_odometer_date) out.opening_odometer_date = "Give the date of this reading."
    if (form.service_interval_km && !(Number(form.service_interval_km) > 0)) out.service_interval_km = "Interval is more than 0 km."
    if (form.service_interval_months && !(Number.isInteger(Number(form.service_interval_months)) && Number(form.service_interval_months) > 0)) out.service_interval_months = "Whole months, 1 or more."
    const types = form.documents.map((row) => row.doc_type)
    if (new Set(types).size !== types.length) out.doc = "Each document type once."
    return out
  }, [form, existing, vehicle?.id])
  const valid = Object.keys(errors).length === 0

  const save = () => {
    setTouched(true)
    if (!valid || !form.vehicle_type) return
    saveVehicle.mutate({
      id: vehicle?.id,
      body: {
        vehicle_no: normaliseVehicleNo(form.vehicle_no), vehicle_type: form.vehicle_type, make: form.make.trim() || null, model: form.model.trim() || null,
        body_size: form.body_size.trim() || null, capacity_kg: toNumber(form.capacity_kg) ?? null, fuel_type: form.fuel_type,
        default_driver_id: form.default_driver_id || null, opening_odometer_km: toNumber(form.opening_odometer_km) ?? null,
        opening_odometer_date: form.opening_odometer_date || null, service_interval_km: toNumber(form.service_interval_km) ?? null,
        service_interval_months: toNumber(form.service_interval_months) ?? null, tyre_positions: form.tyre_positions,
        documents: form.documents.map((row) => ({ doc_type: row.doc_type, number: (row.number || "").trim() || null, valid_till: row.valid_till || null })),
        notes: form.notes.trim() || null, active: form.active,
      },
    }, { onSuccess: (saved) => { onSaved?.(saved); onOpenChange(false) } })
  }
  const err = (key: keyof typeof errors) => (touched ? errors[key] : undefined)
  const addPosition = (code: string) => {
    const value = code.trim().toUpperCase()
    if (!value || form.tyre_positions.includes(value)) return
    set("tyre_positions", [...form.tyre_positions, value])
    setNewPosition("")
  }
  const usedDocs = new Set(form.documents.map((row) => row.doc_type))

  return (
    <Sheet open={open} onOpenChange={onOpenChange} wide title={vehicle ? `Edit ${vehicle.vehicle_no}` : "Add vehicle"} description="Number, type, fuel, driver, odometer at go-live, service interval, tyres and documents." testId="vehicle-form"
      footer={<Footer busy={saveVehicle.isPending} onCancel={() => onOpenChange(false)} onSave={save} saveLabel={vehicle ? "Save vehicle" : "Add vehicle"} />}>
      <div className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Vehicle no." htmlFor="vehicle-no" required error={err("vehicle_no")} hint="Saved as GJ-15AV-7527">
            <input id="vehicle-no" className={cn(inputClass, "uppercase")} value={form.vehicle_no} autoCapitalize="characters" placeholder="GJ-15AV-7527"
              onChange={(event) => set("vehicle_no", event.target.value.toUpperCase())} onBlur={(event) => event.target.value && set("vehicle_no", normaliseVehicleNo(event.target.value))} data-testid="vehicle-no" />
          </Field>
          <Field label="Type" htmlFor="vehicle-type" required error={err("vehicle_type")} hint={form.vehicle_type === "FORKLIFT" ? "A forklift gets fuel and maintenance only, no trips." : undefined}>
            <select id="vehicle-type" className={inputClass} value={form.vehicle_type} data-testid="vehicle-type"
              onChange={(event) => {
                const type = event.target.value as VehicleType
                setForm((current) => ({ ...current, vehicle_type: type, tyre_positions: current.tyre_positions.length ? current.tyre_positions : defaultTyrePositions(type), fuel_type: type === "TWO_WHEELER" && current.fuel_type === "CNG" ? "PETROL" : current.fuel_type }))
              }}>
              <option value="">Pick a type</option>
              {VEHICLE_TYPES.map((type) => <option key={type} value={type}>{VEHICLE_TYPE_LABEL[type]}</option>)}
            </select>
          </Field>
          <Field label="Make" htmlFor="vehicle-make"><input id="vehicle-make" className={inputClass} value={form.make} onChange={(event) => set("make", event.target.value)} placeholder="Eicher" /></Field>
          <Field label="Model" htmlFor="vehicle-model"><input id="vehicle-model" className={inputClass} value={form.model} onChange={(event) => set("model", event.target.value)} placeholder="Pro 2049" /></Field>
          <Field label="Body size" htmlFor="vehicle-body"><input id="vehicle-body" className={inputClass} value={form.body_size} onChange={(event) => set("body_size", event.target.value)} placeholder="17 ft" /></Field>
          <Field label="Capacity" htmlFor="vehicle-capacity" error={err("capacity_kg")}><NumberInput id="vehicle-capacity" value={form.capacity_kg} onChange={(value) => set("capacity_kg", value)} suffix="kg" /></Field>
          <Field label="Fuel" htmlFor="vehicle-fuel" hint={unit ? `Bought and entered in ${unit}; mileage shows km/${unit}.` : "No fuel log for this vehicle."}>
            <select id="vehicle-fuel" className={inputClass} value={form.fuel_type} onChange={(event) => set("fuel_type", event.target.value as FuelType)} data-testid="vehicle-fuel">
              {FUEL_TYPES.map((fuel) => <option key={fuel} value={fuel}>{FUEL_LABEL[fuel]}{fuelUnitFor(fuel) ? ` (${fuelUnitFor(fuel)})` : ""}</option>)}
            </select>
          </Field>
          <Field label="Default driver" htmlFor="vehicle-driver" hint="Filled in on the challan when this vehicle is picked.">
            <select id="vehicle-driver" className={inputClass} value={form.default_driver_id} onChange={(event) => set("default_driver_id", event.target.value)}>
              <option value="">No default driver</option>
              {(drivers.data?.items || []).filter((row) => row.active || row.id === form.default_driver_id).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
          </Field>
        </div>

        <fieldset className="grid gap-3 sm:grid-cols-2">
          <legend className="mb-2 text-[13.5px] font-semibold text-foreground">Odometer and service</legend>
          <Field label="Odometer at go-live" htmlFor="vehicle-odo" error={err("opening_odometer_km")} hint="The first trip opens from this reading."><NumberInput id="vehicle-odo" value={form.opening_odometer_km} onChange={(value) => set("opening_odometer_km", value)} suffix="km" step="0.1" /></Field>
          <Field label="Reading date" htmlFor="vehicle-odo-date" error={err("opening_odometer_date")}><input id="vehicle-odo-date" type="date" className={inputClass} value={form.opening_odometer_date} max={todayIst()} onChange={(event) => set("opening_odometer_date", event.target.value)} /></Field>
          <Field label="Service every" htmlFor="vehicle-svc-km" error={err("service_interval_km")}><NumberInput id="vehicle-svc-km" value={form.service_interval_km} onChange={(value) => set("service_interval_km", value)} suffix="km" placeholder="10000" /></Field>
          <Field label="or every" htmlFor="vehicle-svc-months" error={err("service_interval_months")} hint="Whichever comes first raises the reminder."><NumberInput id="vehicle-svc-months" value={form.service_interval_months} onChange={(value) => set("service_interval_months", value)} suffix="months" step="1" inputMode="numeric" /></Field>
        </fieldset>

        <fieldset>
          <legend className="text-[13.5px] font-semibold text-foreground">Tyre positions</legend>
          <p className="mt-0.5 text-[12px] text-muted-foreground">Used by spare changes and the tyre register. Start from a layout, then add or remove.</p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {TYRE_PRESETS.map((preset) => (
              <button key={preset.key} type="button" className="min-h-11 rounded-lg border border-border bg-card px-3 text-[12.5px] font-semibold hover:bg-muted sm:min-h-8" onClick={() => set("tyre_positions", [...preset.positions])}>{preset.label}</button>
            ))}
          </div>
          <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Tyre positions">
            {form.tyre_positions.map((code) => (
              <li key={code} className="inline-flex h-9 items-center gap-1 rounded-full border border-border bg-muted pl-3 pr-1 text-[12.5px] font-semibold">
                <span>{positionLabel(code)}{POSITION_LABEL[code] ? <span className="ml-1 font-normal text-muted-foreground">({code})</span> : null}</span>
                <button type="button" className="grid h-7 w-7 place-items-center rounded-full hover:bg-card" aria-label={`Remove ${positionLabel(code)}`} onClick={() => set("tyre_positions", form.tyre_positions.filter((row) => row !== code))}><X className="h-3.5 w-3.5" aria-hidden="true" /></button>
              </li>
            ))}
            {!form.tyre_positions.length ? <li className="text-[12.5px] text-muted-foreground">No positions yet.</li> : null}
          </ul>
          <div className="mt-2 flex gap-2">
            <input aria-label="Add a tyre position" list="tyre-position-codes" className={cn(inputClass, "max-w-[14rem] uppercase")} value={newPosition} onChange={(event) => setNewPosition(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addPosition(newPosition) } }} placeholder="e.g. RLO or STEPNEY" />
            <datalist id="tyre-position-codes">{Object.entries(POSITION_LABEL).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</datalist>
            <button type="button" className={secondaryButton} onClick={() => addPosition(newPosition)} disabled={!newPosition.trim()}><Plus className="h-4 w-4" aria-hidden="true" />Add</button>
          </div>
        </fieldset>

        <fieldset>
          <legend className="text-[13.5px] font-semibold text-foreground">Documents</legend>
          <p className="mt-0.5 text-[12px] text-muted-foreground">Insurance, PUC, fitness, permit, road tax, RC. A reminder goes 15 days before a valid-till date.</p>
          <div className="mt-2 space-y-2">
            {form.documents.map((row, index) => {
              const state = docState(row.valid_till)
              const change = (patch: Partial<VehicleDocument>) => set("documents", form.documents.map((doc, at) => (at === index ? { ...doc, ...patch } : doc)))
              return (
                <div key={index} className="grid grid-cols-2 items-end gap-2 rounded-lg border border-border p-2.5 sm:grid-cols-[9rem_1fr_10rem_auto_auto]">
                  <Field label="Document" htmlFor={`doc-type-${index}`}>
                    <select id={`doc-type-${index}`} className={inputClass} value={row.doc_type} onChange={(event) => change({ doc_type: event.target.value as DocType })}>
                      {DOC_TYPES.map((type) => <option key={type} value={type} disabled={type !== row.doc_type && usedDocs.has(type)}>{DOC_LABEL[type]}</option>)}
                    </select>
                  </Field>
                  <Field label="Number" htmlFor={`doc-no-${index}`}><input id={`doc-no-${index}`} className={inputClass} value={row.number || ""} onChange={(event) => change({ number: event.target.value })} /></Field>
                  <Field label="Valid till" htmlFor={`doc-till-${index}`}><input id={`doc-till-${index}`} type="date" className={inputClass} value={row.valid_till || ""} onChange={(event) => change({ valid_till: event.target.value || null })} /></Field>
                  <span className="pb-2"><Chip tone={state.tone}>{state.text}</Chip></span>
                  <button type="button" className="grid h-11 w-11 place-items-center rounded-lg border border-border hover:bg-muted sm:h-10 sm:w-10" aria-label={`Remove ${DOC_LABEL[row.doc_type]}`} onClick={() => set("documents", form.documents.filter((_, at) => at !== index))}><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
                </div>
              )
            })}
          </div>
          {err("doc") ? <p className="mt-1 text-[12px] font-medium text-signal-rose-ink">{err("doc")}</p> : null}
          <button type="button" className={cn(secondaryButton, "mt-2")} disabled={usedDocs.size >= DOC_TYPES.length}
            onClick={() => set("documents", [...form.documents, { doc_type: DOC_TYPES.find((type) => !usedDocs.has(type)) || "INSURANCE", number: "", valid_till: null }])}>
            <Plus className="h-4 w-4" aria-hidden="true" />Add document
          </button>
        </fieldset>

        <Field label="Notes" htmlFor="vehicle-notes"><textarea id="vehicle-notes" rows={2} className={cn(inputClass, "h-auto py-2")} value={form.notes} onChange={(event) => set("notes", event.target.value)} /></Field>
        <ActiveToggle id="vehicle-active" checked={form.active} onChange={(value) => set("active", value)} />
        {touched && !valid ? <Notice tone="error">Fix the fields marked above, then save again.</Notice> : null}
        {saveVehicle.isError ? <Notice tone="error">{apiError(saveVehicle.error)}</Notice> : null}
      </div>
    </Sheet>
  )
}

// ── Driver ─────────────────────────────────────────────────────────────────────────────────────
export function DriverFormSheet({ open, onOpenChange, driver }: { open: boolean; onOpenChange: (open: boolean) => void; driver?: Driver | null }) {
  const blank = { name: "", phone: "", licence_no: "", licence_valid_till: "", employee_code: "", default_incentive: "", active: true }
  const [form, setForm] = useState(blank)
  const [touched, setTouched] = useState(false)
  const { saveDriver } = useMasterMutations()
  useEffect(() => {
    if (!open) return
    setTouched(false); saveDriver.reset()
    setForm(driver ? { name: driver.name, phone: driver.phone || "", licence_no: driver.licence_no || "", licence_valid_till: driver.licence_valid_till || "", employee_code: driver.employee_code || "", default_incentive: toText(driver.default_incentive), active: driver.active } : blank)
  }, [open, driver]) // eslint-disable-line react-hooks/exhaustive-deps
  const errors: Record<string, string> = {}
  if (!form.name.trim()) errors.name = "Type the driver's name."
  if (form.phone.trim() && !PHONE.test(form.phone.trim())) errors.phone = "A phone number has 10 digits."
  if (form.default_incentive && !(Number(form.default_incentive) >= 0)) errors.default_incentive = "Incentive is ₹0 or more."
  const state = docState(form.licence_valid_till || null)
  const save = () => {
    setTouched(true)
    if (Object.keys(errors).length) return
    saveDriver.mutate({ id: driver?.id, body: { name: form.name.trim(), phone: form.phone.trim() || null, licence_no: form.licence_no.trim() || null, licence_valid_till: form.licence_valid_till || null, employee_code: form.employee_code.trim() || null, default_incentive: toNumber(form.default_incentive) ?? null, active: form.active } },
      { onSuccess: () => onOpenChange(false) })
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={driver ? `Edit ${driver.name}` : "Add driver"} description="The default incentive fills in when a trip of this driver is closed." testId="driver-form"
      footer={<Footer busy={saveDriver.isPending} onCancel={() => onOpenChange(false)} onSave={save} saveLabel={driver ? "Save driver" : "Add driver"} />}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="driver-name" required error={touched ? errors.name : undefined} className="sm:col-span-2"><input id="driver-name" className={inputClass} value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} data-testid="driver-name" /></Field>
        <Field label="Phone" htmlFor="driver-phone" error={touched ? errors.phone : undefined}><input id="driver-phone" type="tel" inputMode="tel" className={inputClass} value={form.phone} onChange={(event) => setForm({ ...form, phone: event.target.value })} /></Field>
        <Field label="Employee code" htmlFor="driver-code" hint="optional"><input id="driver-code" className={inputClass} value={form.employee_code} onChange={(event) => setForm({ ...form, employee_code: event.target.value })} /></Field>
        <Field label="Licence no." htmlFor="driver-licence"><input id="driver-licence" className={cn(inputClass, "uppercase")} value={form.licence_no} onChange={(event) => setForm({ ...form, licence_no: event.target.value.toUpperCase() })} /></Field>
        <Field label="Licence valid till" htmlFor="driver-licence-till" hint={form.licence_valid_till ? <Chip tone={state.tone}>{state.text}</Chip> : undefined}><input id="driver-licence-till" type="date" className={inputClass} value={form.licence_valid_till} onChange={(event) => setForm({ ...form, licence_valid_till: event.target.value })} /></Field>
        <Field label="Default incentive per trip" htmlFor="driver-incentive" error={touched ? errors.default_incentive : undefined}><NumberInput id="driver-incentive" prefix="₹" value={form.default_incentive} onChange={(value) => setForm({ ...form, default_incentive: value })} step="0.01" placeholder="150" /></Field>
        <div className="sm:col-span-2"><ActiveToggle id="driver-active" checked={form.active} onChange={(value) => setForm({ ...form, active: value })} /></div>
        {saveDriver.isError ? <div className="sm:col-span-2"><Notice tone="error">{apiError(saveDriver.error)}</Notice></div> : null}
      </div>
    </Sheet>
  )
}

// ── Transporter ────────────────────────────────────────────────────────────────────────────────
export function TransporterFormSheet({ open, onOpenChange, transporter }: { open: boolean; onOpenChange: (open: boolean) => void; transporter?: Transporter | null }) {
  const blank = { name: "", phone: "", contact_person: "", gstin: "", usual_rate_note: "", active: true }
  const [form, setForm] = useState(blank)
  const [touched, setTouched] = useState(false)
  const { saveTransporter } = useMasterMutations()
  useEffect(() => {
    if (!open) return
    setTouched(false); saveTransporter.reset()
    setForm(transporter ? { name: transporter.name, phone: transporter.phone || "", contact_person: transporter.contact_person || "", gstin: transporter.gstin || "", usual_rate_note: transporter.usual_rate_note || "", active: transporter.active } : blank)
  }, [open, transporter]) // eslint-disable-line react-hooks/exhaustive-deps
  const errors: Record<string, string> = {}
  if (!form.name.trim()) errors.name = "Type the transporter's name."
  if (form.phone.trim() && !PHONE.test(form.phone.trim())) errors.phone = "A phone number has 10 digits."
  if (form.gstin.trim() && !GSTIN.test(form.gstin.trim().toUpperCase())) errors.gstin = "A GSTIN has 15 characters, e.g. 24ABCDE1234F1Z5."
  const save = () => {
    setTouched(true)
    if (Object.keys(errors).length) return
    saveTransporter.mutate({ id: transporter?.id, body: { name: form.name.trim(), phone: form.phone.trim() || null, contact_person: form.contact_person.trim() || null, gstin: form.gstin.trim().toUpperCase() || null, usual_rate_note: form.usual_rate_note.trim() || null, active: form.active } },
      { onSuccess: () => onOpenChange(false) })
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={transporter ? `Edit ${transporter.name}` : "Add transporter"} description="Kept apart from purchase vendors, so the PO pickers stay clean." testId="transporter-form"
      footer={<Footer busy={saveTransporter.isPending} onCancel={() => onOpenChange(false)} onSave={save} saveLabel={transporter ? "Save transporter" : "Add transporter"} />}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" htmlFor="tp-name" required error={touched ? errors.name : undefined} className="sm:col-span-2"><input id="tp-name" className={inputClass} value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></Field>
        <Field label="Phone" htmlFor="tp-phone" error={touched ? errors.phone : undefined}><input id="tp-phone" type="tel" inputMode="tel" className={inputClass} value={form.phone} onChange={(event) => setForm({ ...form, phone: event.target.value })} /></Field>
        <Field label="Contact person" htmlFor="tp-contact"><input id="tp-contact" className={inputClass} value={form.contact_person} onChange={(event) => setForm({ ...form, contact_person: event.target.value })} /></Field>
        <Field label="GSTIN" htmlFor="tp-gstin" error={touched ? errors.gstin : undefined}><input id="tp-gstin" className={cn(inputClass, "font-mono uppercase")} maxLength={15} value={form.gstin} onChange={(event) => setForm({ ...form, gstin: event.target.value.toUpperCase() })} /></Field>
        <Field label="Usual rate" htmlFor="tp-rate" hint="For information, e.g. ₹2,500 per trip to Surat."><input id="tp-rate" className={inputClass} value={form.usual_rate_note} onChange={(event) => setForm({ ...form, usual_rate_note: event.target.value })} /></Field>
        <div className="sm:col-span-2"><ActiveToggle id="tp-active" checked={form.active} onChange={(value) => setForm({ ...form, active: value })} /></div>
        {saveTransporter.isError ? <div className="sm:col-span-2"><Notice tone="error">{apiError(saveTransporter.error)}</Notice></div> : null}
      </div>
    </Sheet>
  )
}

// ── Fuel station ───────────────────────────────────────────────────────────────────────────────
export function StationFormSheet({ open, onOpenChange, station }: { open: boolean; onOpenChange: (open: boolean) => void; station?: FuelStation | null }) {
  const blank = { name: "", has_account: false, opening_balance: "", active: true }
  const [form, setForm] = useState(blank)
  const [touched, setTouched] = useState(false)
  const { saveStation } = useMasterMutations()
  useEffect(() => {
    if (!open) return
    setTouched(false); saveStation.reset()
    setForm(station ? { name: station.name, has_account: station.has_account, opening_balance: toText(station.opening_balance), active: station.active } : blank)
  }, [open, station]) // eslint-disable-line react-hooks/exhaustive-deps
  const errors: Record<string, string> = {}
  if (!form.name.trim()) errors.name = "Type the station's name."
  if (form.opening_balance && !Number.isFinite(Number(form.opening_balance))) errors.opening_balance = "Type an amount."
  const save = () => {
    setTouched(true)
    if (Object.keys(errors).length) return
    saveStation.mutate({ id: station?.id, body: { name: form.name.trim(), has_account: form.has_account, opening_balance: form.has_account ? toNumber(form.opening_balance) ?? 0 : null, active: form.active } },
      { onSuccess: () => onOpenChange(false) })
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={station ? `Edit ${station.name}` : "Add fuel station"} description="A station with a credit account shows its running balance on Transport › Fuel." testId="station-form"
      footer={<Footer busy={saveStation.isPending} onCancel={() => onOpenChange(false)} onSave={save} saveLabel={station ? "Save station" : "Add station"} />}>
      <div className="space-y-3">
        <Field label="Name" htmlFor="st-name" required error={touched ? errors.name : undefined}><input id="st-name" className={inputClass} value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="Tanu Motors CNG" /></Field>
        <label htmlFor="st-account" className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border border-border px-3 py-2 text-[13.5px]">
          <input id="st-account" type="checkbox" className="h-5 w-5 accent-[hsl(var(--primary))]" checked={form.has_account} onChange={(event) => setForm({ ...form, has_account: event.target.checked })} />
          <span><span className="font-semibold">The plant keeps a credit account here</span> <span className="text-muted-foreground">· fills paid by account add to what we owe; payments reduce it</span></span>
        </label>
        {form.has_account ? (
          <Field label="Opening balance (we owe)" htmlFor="st-opening" error={touched ? errors.opening_balance : undefined} hint="What the plant owed the station on the go-live date.">
            <NumberInput id="st-opening" prefix="₹" min="-100000000" value={form.opening_balance} onChange={(value) => setForm({ ...form, opening_balance: value })} step="0.01" />
          </Field>
        ) : null}
        <ActiveToggle id="st-active" checked={form.active} onChange={(value) => setForm({ ...form, active: value })} />
        {saveStation.isError ? <Notice tone="error">{apiError(saveStation.error)}</Notice> : null}
      </div>
    </Sheet>
  )
}
