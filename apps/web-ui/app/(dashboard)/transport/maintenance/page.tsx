"use client"

/**
 * Transport › Maintenance (R3, 29 Nov 2026): one entry per event — regular service, spare change (several tyres,
 * batteries or other spares, each with its serial no. exactly as typed), breakdown, other repair, or another
 * vehicle cost (Fastag, insurance, road tax, permit, PUC, fine, washing). Forklift included. An optional bill
 * photo goes to the Doc Vault against the event. History with filters below.
 */
import { useSearchParams } from "next/navigation"
import { Camera, Plus, Trash2, Wrench } from "lucide-react"
import { Suspense, useEffect, useState } from "react"

import { DocumentsPanel } from "@/components/documents/DocumentsPanel"
import { Chip, Panel } from "@/components/inventory/stock-ui"
import { Sheet } from "@/components/procurement/rm-calendar/sheet"
import { vehicleOption } from "@/components/transport/challan-transport"
import { DataTable, type TableColumn } from "@/components/transport/data-table"
import { Fact, Field, Notice, NumberInput, ReasonSheet, SearchSelect, apiError, inputClass, primaryButton, secondaryButton, toNumber, useTransportAccess } from "@/components/transport/transport-ui"
import { PageHeader } from "@/components/workspace/page-header"
import { ErrorState, LoadingState } from "@/components/workspace/query-state"
import { RoleGate } from "@/components/workspace/role-gate"
import { Segmented } from "@/components/workspace/segmented"
import { useAuth } from "@/context/AuthContext"
import { useDocumentOutbox } from "@/hooks/use-documents"
import { useDrivers, useMaintenance, useMaintenanceMutations, useVehicles } from "@/hooks/use-transport"
import type { ExpenseCategory, MaintenanceEvent, MaintenancePart, MaintenanceType, SpareType } from "@/lib/api-transport"
import { queueDocumentFiles, startOutbox } from "@/lib/doc-upload"
import { EXPENSE_LABEL, MAINT_TYPE_LABEL, SPARE_LABEL, TRANSPORT_ROLES, count, day, km, monthStart, money, positionLabel, round2, thisMonth, todayIst } from "@/lib/transport-format"
import { cn } from "@/lib/utils"

const TYPES = Object.keys(MAINT_TYPE_LABEL) as MaintenanceType[]
const CATEGORIES = Object.keys(EXPENSE_LABEL) as ExpenseCategory[]
const SPARES = Object.keys(SPARE_LABEL) as SpareType[]
type PartRow = { key: string; spare_type: SpareType; position: string; serial_no: string; make: string; qty: string; rate: string; removed_serial_no: string }
const newPart = (type: SpareType = "TYRE"): PartRow => ({ key: `${Date.now()}-${Math.random()}`, spare_type: type, position: "", serial_no: "", make: "", qty: "1", rate: "", removed_serial_no: "" })
type Form = { date: string; vehicle_id: string | null; driver_id: string; type: MaintenanceType; expense_category: ExpenseCategory | ""; garage: string; bill_no: string; odometer_km: string; description: string; total_cost: string; downtime_days: string }
const blankForm = (vehicleId: string | null = null): Form => ({ date: todayIst(), vehicle_id: vehicleId, driver_id: "", type: "REGULAR_SERVICE", expense_category: "", garage: "", bill_no: "", odometer_km: "", description: "", total_cost: "", downtime_days: "" })
const twoDecimals = (value: string) => /^\d+(\.\d{1,2})?$/.test(value.trim())

function MaintenancePage() {
  const params = useSearchParams()
  const { activePlant } = useAuth()
  const access = useTransportAccess()
  const canWrite = access.can("costs") && !access.allPlants
  useDocumentOutbox()
  const vehicles = useVehicles()
  const drivers = useDrivers()
  const { create, voidEvent } = useMaintenanceMutations()
  const [form, setForm] = useState<Form>(() => blankForm(params?.get("vehicle") || null))
  const [parts, setParts] = useState<PartRow[]>([])
  const [files, setFiles] = useState<File[]>([])
  const [touched, setTouched] = useState(false)
  const [notice, setNotice] = useState<{ tone: "ok" | "warn"; text: string } | null>(null)
  const [filter, setFilter] = useState({ vehicle_id: params?.get("vehicle") || "", type: "" as MaintenanceType | "", from: monthStart(thisMonth()), to: todayIst() })
  const [openId, setOpenId] = useState<string | null>(null)
  const [voiding, setVoiding] = useState<MaintenanceEvent | null>(null)
  const history = useMaintenance({ vehicle_id: filter.vehicle_id || undefined, type: filter.type || undefined, from: filter.from || undefined, to: filter.to || undefined })

  const fleet = (vehicles.data?.items || []).filter((row) => row.active || row.id === form.vehicle_id)
  const vehicle = fleet.find((row) => row.id === form.vehicle_id) || null
  const positions = vehicle?.tyre_positions || []
  const set = (patch: Partial<Form>) => setForm((current) => ({ ...current, ...patch }))
  useEffect(() => { if (form.type === "SPARE_CHANGE" && !parts.length) setParts([newPart()]) }, [form.type]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (vehicle?.default_driver_id && !form.driver_id) set({ driver_id: vehicle.default_driver_id }) }, [vehicle?.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const partsSum = round2(parts.reduce((sum, row) => sum + (Number(row.qty) || 0) * (Number(row.rate) || 0), 0))
  const changePart = (key: string, patch: Partial<PartRow>) => setParts((current) => current.map((row) => (row.key === key ? { ...row, ...patch } : row)))

  const errors: string[] = []
  if (!form.vehicle_id) errors.push("Pick the vehicle.")
  if (!form.date) errors.push("Pick the date.")
  if (form.type === "EXPENSE" && !form.expense_category) errors.push("Pick what the cost is for.")
  if (form.total_cost === "" || !twoDecimals(form.total_cost)) errors.push("Type the total ₹ (0 or more, up to 2 decimals).")
  if (form.type === "SPARE_CHANGE" && !parts.length) errors.push("A spare change needs at least one spare.")
  const usedParts = form.type === "SPARE_CHANGE" || parts.length ? parts : []
  usedParts.forEach((row, index) => {
    if (!row.serial_no.trim()) errors.push(`Spare ${index + 1}: type its serial no.`)
    if (row.spare_type === "TYRE" && positions.length && row.position && !positions.includes(row.position)) errors.push(`Spare ${index + 1}: pick a tyre position of this vehicle.`)
    if (!(Number(row.qty) > 0)) errors.push(`Spare ${index + 1}: quantity is 1 or more.`)
    if (row.rate !== "" && !(Number(row.rate) >= 0)) errors.push(`Spare ${index + 1}: rate is ₹0 or more.`)
  })
  const tyrePositions = usedParts.filter((row) => row.spare_type === "TYRE" && row.position).map((row) => row.position)
  if (new Set(tyrePositions).size !== tyrePositions.length) errors.push("Two tyres are on the same position.")
  if (form.downtime_days && !(Number(form.downtime_days) >= 0)) errors.push("Days off-road is 0 or more.")

  const save = () => {
    setTouched(true); setNotice(null)
    if (errors.length || !form.vehicle_id) return
    const body = {
      date: form.date, vehicle_id: form.vehicle_id, driver_id: form.driver_id || null, type: form.type,
      expense_category: form.type === "EXPENSE" ? (form.expense_category || null) : null, garage: form.garage.trim() || null, bill_no: form.bill_no.trim() || null,
      odometer_km: toNumber(form.odometer_km) ?? null, description: form.description.trim() || null, total_cost: Number(form.total_cost),
      downtime_days: form.type === "BREAKDOWN" ? toNumber(form.downtime_days) ?? null : null,
      parts: usedParts.map((row): MaintenancePart => ({
        spare_type: row.spare_type, position: row.spare_type === "TYRE" ? row.position || null : null,
        // The serial no. is kept exactly as typed (decision 10): 00B17 stays 00B17.
        serial_no: row.serial_no, make: row.make.trim() || null, qty: Number(row.qty) || 1, rate: Number(row.rate) || 0, removed_serial_no: row.removed_serial_no || null,
      })),
    }
    create.mutate(body, {
      onSuccess: async (saved) => {
        let photo = ""
        if (files.length) {
          try {
            await queueDocumentFiles(files, { kind: "EXPENSE_BILL", link_entity_type: "MAINTENANCE", link_entity_id: saved.id, ref_no: saved.bill_no || undefined, party_name: saved.garage || undefined, amount: saved.total_cost, ref_date: saved.date }, { plantId: activePlant })
            startOutbox()
            photo = " The bill photo is uploading to the Doc Vault."
          } catch (error) { photo = ` The bill photo was not added: ${apiError(error)}` }
        }
        // A low odometer is saved and flagged, never refused: the warning says so.
        const warned = ((saved as { warnings?: string[] }).warnings || []).join(" ")
        setNotice({ tone: photo.includes("not added") || warned ? "warn" : "ok", text: `${MAINT_TYPE_LABEL[saved.type]} saved for ${saved.vehicle_no || vehicle?.vehicle_no}: ${money(saved.total_cost)}.${warned ? ` ${warned}` : ""}${photo}` })
        setForm(blankForm(null)); setParts([]); setFiles([]); setTouched(false)
      },
    })
  }

  const rows = history.data?.items || []
  const columns: Array<TableColumn<MaintenanceEvent>> = [
    { key: "date", label: "Date", value: (row) => row.date, render: (row) => day(row.date) },
    { key: "vehicle", label: "Vehicle", value: (row) => row.vehicle_no, render: (row) => <span className="whitespace-nowrap font-semibold">{row.vehicle_no}</span> },
    { key: "type", label: "Type", value: (row) => `${MAINT_TYPE_LABEL[row.type]} ${row.expense_category ? EXPENSE_LABEL[row.expense_category] : ""}`, render: (row) => <span>{MAINT_TYPE_LABEL[row.type]}{row.expense_category ? <span className="block text-[12px] text-muted-foreground">{EXPENSE_LABEL[row.expense_category]}</span> : null}{row.status === "VOID" ? <Chip tone="rose" className="mt-1">Void</Chip> : null}</span> },
    { key: "work", label: "Work", value: (row) => [row.description, ...row.parts.map((p) => p.serial_no)].join(" "), render: (row) => <span>{row.description || "—"}{row.parts.length ? <span className="block text-[12px] text-muted-foreground">{row.parts.map((p) => `${SPARE_LABEL[p.spare_type]}${p.position ? ` ${positionLabel(p.position)}` : ""} ${p.serial_no}`).join(" · ")}</span> : null}</span> },
    { key: "garage", label: "Garage", value: (row) => row.garage || "", render: (row) => row.garage || "—" },
    { key: "bill", label: "Bill no.", value: (row) => row.bill_no || "", render: (row) => row.bill_no || "—" },
    { key: "odo", label: "Odometer", align: "right", value: (row) => row.odometer_km, render: (row) => <span>{km(row.odometer_km)}{(row as { flags?: string[] }).flags?.includes("ODOMETER_BELOW_PREVIOUS") ? <Chip tone="amber" className="mt-1">Below last reading</Chip> : null}</span> },
    { key: "down", label: "Off-road", align: "right", value: (row) => row.downtime_days, render: (row) => (row.downtime_days ? `${row.downtime_days} day${row.downtime_days === 1 ? "" : "s"}` : "—") },
    { key: "cost", label: "Total", align: "right", value: (row) => row.total_cost, render: (row) => money(row.total_cost) },
  ]
  const open = rows.find((row) => row.id === openId) || null

  return (
    <div className="space-y-4">
      <PageHeader title="Maintenance" description="Services, spare changes (tyres by position, batteries), breakdowns and other vehicle costs. A tyre change updates the vehicle's tyre register." />
      {canWrite ? (
        <Panel title="Record maintenance or a vehicle cost" icon={Wrench} testId="maintenance-entry" bodyClassName="p-4 sm:p-5">
          <form className="space-y-4" noValidate onSubmit={(event) => { event.preventDefault(); save() }}>
            <div className="space-y-1">
              <span className="block text-[12.5px] font-semibold text-muted-foreground">Type</span>
              <Segmented<MaintenanceType> kind="choice" label="Maintenance type" value={form.type} onChange={(type) => set({ type })} options={TYPES.map((value) => ({ value, label: MAINT_TYPE_LABEL[value], testId: `maint-type-${value}` }))} />
            </div>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Field label="Date" htmlFor="m-date" required><input id="m-date" type="date" max={todayIst()} className={inputClass} value={form.date} onChange={(event) => set({ date: event.target.value })} /></Field>
              <Field label="Vehicle" htmlFor="m-vehicle" required className="col-span-2 lg:col-span-1"><SearchSelect id="m-vehicle" ariaLabel="Vehicle" value={form.vehicle_id} onChange={(id) => set({ vehicle_id: id })} options={fleet.map(vehicleOption)} placeholder="Search vehicle no." testId="m-vehicle" /></Field>
              <Field label="Driver" htmlFor="m-driver"><select id="m-driver" className={inputClass} value={form.driver_id} onChange={(event) => set({ driver_id: event.target.value })}><option value="">Not recorded</option>{(drivers.data?.items || []).filter((row) => row.active || row.id === form.driver_id).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></Field>
              {form.type === "EXPENSE" ? (
                <Field label="Cost for" htmlFor="m-category" required><select id="m-category" className={inputClass} value={form.expense_category} onChange={(event) => set({ expense_category: event.target.value as ExpenseCategory })}><option value="">Pick one</option>{CATEGORIES.map((value) => <option key={value} value={value}>{EXPENSE_LABEL[value]}</option>)}</select></Field>
              ) : (
                <Field label="Garage / dealer" htmlFor="m-garage"><input id="m-garage" className={inputClass} value={form.garage} onChange={(event) => set({ garage: event.target.value })} /></Field>
              )}
              <Field label="Bill no." htmlFor="m-bill"><input id="m-bill" className={inputClass} value={form.bill_no} onChange={(event) => set({ bill_no: event.target.value })} autoComplete="off" /></Field>
              <Field label="Odometer" htmlFor="m-odo" hint={vehicle?.last_odometer_km != null ? `Last ${km(vehicle.last_odometer_km)}` : undefined}><NumberInput id="m-odo" value={form.odometer_km} onChange={(value) => set({ odometer_km: value })} suffix="km" step="0.1" /></Field>
              <Field label="Total" htmlFor="m-total" required hint={parts.length && partsSum ? <span>Spares add up to {money(partsSum)}. <button type="button" className="font-semibold underline" onClick={() => set({ total_cost: partsSum.toFixed(2) })}>Use it</button></span> : undefined}>
                <NumberInput id="m-total" prefix="₹" value={form.total_cost} onChange={(value) => set({ total_cost: value })} step="0.01" testId="m-total" />
              </Field>
              {form.type === "BREAKDOWN" ? <Field label="Days off-road" htmlFor="m-down"><NumberInput id="m-down" value={form.downtime_days} onChange={(value) => set({ downtime_days: value })} suffix="days" step="0.5" /></Field> : null}
              <Field label="Description" htmlFor="m-desc" className="col-span-2 lg:col-span-4"><input id="m-desc" className={inputClass} value={form.description} onChange={(event) => set({ description: event.target.value })} placeholder={form.type === "REGULAR_SERVICE" ? "e.g. 10,000 km service, oil and filters" : form.type === "BREAKDOWN" ? "What failed and what was done" : "Optional"} /></Field>
            </div>

            {form.type === "SPARE_CHANGE" || parts.length ? (
              <fieldset className="space-y-2" data-testid="maint-parts">
                <legend className="text-[13.5px] font-semibold text-foreground">Spares {form.type === "SPARE_CHANGE" ? <span className="text-[12px] font-normal text-muted-foreground">· serial no. exactly as printed (00B17 stays 00B17)</span> : null}</legend>
                {vehicle && !positions.length ? <p className="text-[12px] text-signal-amber-ink">This vehicle has no tyre positions. Add them in Masters › Transport so tyres go to the register.</p> : null}
                {parts.map((row, index) => (
                  <div key={row.key} className="grid grid-cols-2 items-end gap-2 rounded-xl border border-border p-2.5 sm:grid-cols-4 lg:grid-cols-[8rem_9rem_1fr_1fr_5rem_7rem_1fr_auto]" data-testid="maint-part-row">
                    <Field label={`Spare ${index + 1}`} htmlFor={`${row.key}-type`}><select id={`${row.key}-type`} className={inputClass} value={row.spare_type} onChange={(event) => changePart(row.key, { spare_type: event.target.value as SpareType, position: "" })}>{SPARES.map((value) => <option key={value} value={value}>{SPARE_LABEL[value]}</option>)}</select></Field>
                    <Field label="Position" htmlFor={`${row.key}-pos`}>
                      <select id={`${row.key}-pos`} className={inputClass} value={row.position} disabled={row.spare_type !== "TYRE"} onChange={(event) => changePart(row.key, { position: event.target.value })}>
                        <option value="">{row.spare_type === "TYRE" ? "Pick position" : "—"}</option>
                        {positions.map((code) => <option key={code} value={code}>{positionLabel(code)}</option>)}
                      </select>
                    </Field>
                    <Field label="Serial no." htmlFor={`${row.key}-serial`} required><input id={`${row.key}-serial`} className={cn(inputClass, "font-mono")} value={row.serial_no} onChange={(event) => changePart(row.key, { serial_no: event.target.value })} autoCapitalize="off" autoCorrect="off" spellCheck={false} data-testid="maint-part-serial" /></Field>
                    <Field label="Make / dealer" htmlFor={`${row.key}-make`}><input id={`${row.key}-make`} className={inputClass} value={row.make} onChange={(event) => changePart(row.key, { make: event.target.value })} /></Field>
                    <Field label="Qty" htmlFor={`${row.key}-qty`}><NumberInput id={`${row.key}-qty`} value={row.qty} onChange={(value) => changePart(row.key, { qty: value })} step="1" inputMode="numeric" /></Field>
                    <Field label="Rate" htmlFor={`${row.key}-rate`}><NumberInput id={`${row.key}-rate`} prefix="₹" value={row.rate} onChange={(value) => changePart(row.key, { rate: value })} step="0.01" /></Field>
                    <Field label="Serial removed" htmlFor={`${row.key}-removed`}><input id={`${row.key}-removed`} className={cn(inputClass, "font-mono")} value={row.removed_serial_no} onChange={(event) => changePart(row.key, { removed_serial_no: event.target.value })} autoCapitalize="off" spellCheck={false} placeholder="Old part" /></Field>
                    <button type="button" className="grid h-11 w-11 place-items-center rounded-lg border border-border hover:bg-muted sm:h-10 sm:w-10" aria-label={`Remove spare ${index + 1}`} onClick={() => setParts((current) => current.filter((part) => part.key !== row.key))}><Trash2 className="h-4 w-4" aria-hidden="true" /></button>
                  </div>
                ))}
                <button type="button" className={secondaryButton} onClick={() => setParts((current) => [...current, newPart(current[current.length - 1]?.spare_type || "TYRE")])}><Plus className="h-4 w-4" aria-hidden="true" />Add spare</button>
              </fieldset>
            ) : (
              <button type="button" className="inline-flex min-h-11 items-center text-[12.5px] font-semibold text-signal-teal-ink underline underline-offset-2 sm:min-h-8" onClick={() => setParts([newPart("OTHER")])}>Add spares to this entry</button>
            )}

            <div className="space-y-1">
              <label htmlFor="m-photo" className="flex min-h-11 w-fit cursor-pointer items-center gap-2 rounded-lg border border-dashed border-border px-3 text-[13px] font-semibold hover:bg-muted">
                <Camera className="h-4 w-4" aria-hidden="true" />{files.length ? `${files.length} photo${files.length === 1 ? "" : "s"} or PDF picked` : "Add bill photo (optional)"}
              </label>
              <input id="m-photo" type="file" accept="image/*,application/pdf" multiple className="sr-only" onChange={(event) => setFiles(Array.from(event.target.files || []))} />
              {files.length ? <p className="text-[12px] text-muted-foreground">{files.map((file) => file.name).join(", ")} · kept in the Doc Vault against this entry. <button type="button" className="font-semibold underline" onClick={() => setFiles([])}>Remove</button></p> : null}
            </div>

            {touched && errors.length ? <Notice tone="error">{errors.join(" ")}</Notice> : null}
            {create.isError ? <Notice tone="error">{apiError(create.error)}</Notice> : null}
            {notice ? <Notice tone={notice.tone} onClose={() => setNotice(null)} testId="maint-saved">{notice.text}</Notice> : null}
            <div className="flex justify-end"><button type="submit" className={cn(primaryButton, "w-full sm:w-auto")} disabled={create.isPending} data-testid="maint-save">{create.isPending ? "Saving…" : `Save ${MAINT_TYPE_LABEL[form.type].toLowerCase()}${form.total_cost ? ` · ${money(form.total_cost)}` : ""}`}</button></div>
          </form>
        </Panel>
      ) : null}

      <section className="space-y-3" aria-label="Maintenance history">
        <h2 className="text-[15px] font-semibold">History</h2>
        <div className="flex flex-wrap items-end gap-3 rounded-xl border border-border bg-card p-3">
          <div className="min-w-[150px] flex-1 space-y-1"><label htmlFor="mh-vehicle" className="text-[12.5px] font-semibold text-muted-foreground">Vehicle</label>
            <select id="mh-vehicle" className={inputClass} value={filter.vehicle_id} onChange={(event) => setFilter({ ...filter, vehicle_id: event.target.value })}><option value="">All vehicles</option>{(vehicles.data?.items || []).map((row) => <option key={row.id} value={row.id}>{row.vehicle_no}</option>)}</select></div>
          <div className="min-w-[150px] flex-1 space-y-1"><label htmlFor="mh-type" className="text-[12.5px] font-semibold text-muted-foreground">Type</label>
            <select id="mh-type" className={inputClass} value={filter.type} onChange={(event) => setFilter({ ...filter, type: event.target.value as MaintenanceType | "" })}><option value="">All types</option>{TYPES.map((value) => <option key={value} value={value}>{MAINT_TYPE_LABEL[value]}</option>)}</select></div>
          <div className="min-w-[140px] flex-1 space-y-1"><label htmlFor="mh-from" className="text-[12.5px] font-semibold text-muted-foreground">From</label><input id="mh-from" type="date" className={inputClass} value={filter.from} onChange={(event) => setFilter({ ...filter, from: event.target.value })} /></div>
          <div className="min-w-[140px] flex-1 space-y-1"><label htmlFor="mh-to" className="text-[12.5px] font-semibold text-muted-foreground">To</label><input id="mh-to" type="date" className={inputClass} value={filter.to} onChange={(event) => setFilter({ ...filter, to: event.target.value })} /></div>
        </div>
        {history.isLoading ? <LoadingState label="Loading maintenance…" /> : history.isError ? <ErrorState title="The maintenance history did not load" message={apiError(history.error)} onRetry={() => history.refetch()} /> : (
          <>
            <p className="text-[12.5px] text-muted-foreground" role="status">{count(rows.length)} entr{rows.length === 1 ? "y" : "ies"}</p>
            <DataTable rows={rows} columns={columns} rowKey={(row) => row.id} onRowClick={(row) => setOpenId(row.id)} rowLabel={(row) => `Open ${MAINT_TYPE_LABEL[row.type]} of ${row.vehicle_no} on ${day(row.date)}`}
              totals={{ cost: money(rows.filter((row) => row.status !== "VOID").reduce((sum, row) => sum + Number(row.total_cost || 0), 0)) }} empty="No maintenance in these dates." testId="maintenance-history" caption="Maintenance history"
              cardTitle={(row) => <span className="flex justify-between gap-2"><span>{row.vehicle_no} · {MAINT_TYPE_LABEL[row.type]}</span><span className="tabular-nums">{money(row.total_cost)}</span></span>} />
          </>
        )}
      </section>

      <Sheet open={Boolean(open)} onOpenChange={(value) => !value && setOpenId(null)} wide title={open ? `${MAINT_TYPE_LABEL[open.type]} · ${open.vehicle_no}` : ""} description={open ? `${day(open.date)}${open.garage ? ` · ${open.garage}` : ""}` : undefined} testId="maintenance-drawer"
        footer={open && canWrite && open.status !== "VOID" ? <div className="flex justify-end"><button type="button" className={secondaryButton} onClick={() => setVoiding(open)}><Trash2 className="h-4 w-4" aria-hidden="true" />Void entry</button></div> : undefined}>
        {open ? (
          <div className="space-y-4">
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <Fact label="Total">{money(open.total_cost)}</Fact>
              <Fact label="Bill no.">{open.bill_no || "—"}</Fact>
              <Fact label="Odometer">{km(open.odometer_km)}</Fact>
              <Fact label="Driver">{open.driver_name || "—"}</Fact>
              {open.expense_category ? <Fact label="Cost for">{EXPENSE_LABEL[open.expense_category]}</Fact> : null}
              {open.downtime_days ? <Fact label="Days off-road">{open.downtime_days}</Fact> : null}
              <Fact label="Status">{open.status === "VOID" ? <Chip tone="rose">Void</Chip> : <Chip tone="emerald">Active</Chip>}</Fact>
            </dl>
            {open.description ? <Fact label="Description">{open.description}</Fact> : null}
            {open.parts.length ? (
              <div className="overflow-x-auto rounded-lg border border-border">
                <table className="w-full text-[12.5px]">
                  <caption className="sr-only">Spares</caption>
                  <thead className="bg-[hsl(var(--surface-2))] text-left text-[11px] uppercase tracking-[.04em] text-muted-foreground"><tr><th className="px-3 py-1.5">Spare</th><th className="px-3 py-1.5">Position</th><th className="px-3 py-1.5">Serial no.</th><th className="px-3 py-1.5">Make</th><th className="px-3 py-1.5 text-right">Qty</th><th className="px-3 py-1.5 text-right">Rate</th><th className="px-3 py-1.5">Removed</th></tr></thead>
                  <tbody className="divide-y divide-border">{open.parts.map((part, index) => (
                    <tr key={part.id || index}><td className="px-3 py-1.5">{SPARE_LABEL[part.spare_type]}</td><td className="px-3 py-1.5">{part.position ? positionLabel(part.position) : "—"}</td><td className="px-3 py-1.5 font-mono">{part.serial_no}</td><td className="px-3 py-1.5">{part.make || "—"}</td><td className="px-3 py-1.5 text-right tabular-nums">{part.qty}</td><td className="px-3 py-1.5 text-right tabular-nums">{money(part.rate)}</td><td className="px-3 py-1.5 font-mono">{part.removed_serial_no || "—"}</td></tr>
                  ))}</tbody>
                </table>
              </div>
            ) : null}
            <DocumentsPanel entityType="MAINTENANCE" entityId={open.id} kinds={["EXPENSE_BILL", "OTHER"]} allowUpload={canWrite && open.status !== "VOID"} title="Bill photo" description="Kept in the Doc Vault against this entry."
              meta={{ ref_no: open.bill_no || undefined, party_name: open.garage || undefined, amount: open.total_cost, ref_date: open.date }} />
          </div>
        ) : null}
      </Sheet>
      <ReasonSheet open={Boolean(voiding)} onOpenChange={(value) => !value && setVoiding(null)} title="Void this entry?" description="It stays in the history as Void and leaves the vehicle cost." confirmLabel="Void entry"
        busy={voidEvent.isPending} error={voidEvent.isError ? apiError(voidEvent.error) : undefined}
        onConfirm={(reason) => voiding && voidEvent.mutate({ id: voiding.id, reason }, { onSuccess: () => { setVoiding(null); setOpenId(null) } })} />
    </div>
  )
}

export default function Page() {
  return <RoleGate allow={[...TRANSPORT_ROLES.costs]}><Suspense fallback={<LoadingState label="Loading maintenance…" />}><MaintenancePage /></Suspense></RoleGate>
}
