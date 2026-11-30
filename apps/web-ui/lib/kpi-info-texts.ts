// 30 Nov 2026 Stream E: what every KPI card's ⓘ says, how a card finds its part's failure, and the data line.
// The server sends `meta` with each report: { calculated_at, period: {start_date, end_date}, parts: {key: {ok, error}},
// data_notes: [{key, text, href, count}] }. Texts here say how each number is worked out, in plain words.
import type { DataNote, KpiInfoSpec } from "@/components/reports/kpi-info"
import { formatPeriod } from "@/components/reports/kpi-info"

type InfoText = { how: string; rowsHref?: string; rowsLabel?: string; pointInTime?: boolean }

export const KPI_INFO: Record<string, InfoText> = {
  // production
  active_job_cards: { how: "Job cards not yet completed or cancelled, counted by the production database (no cut-off).", rowsHref: "/production/job-cards", rowsLabel: "Open job cards", pointInTime: true },
  blocked_jobs: { how: "Open cards on a QC hold, or whose current stage is planned but not started (Dispatch hand-offs are not counted).", rowsHref: "/production/job-cards", rowsLabel: "Held cards", pointInTime: true },
  schedule_adherence_percent: { how: "Planned machine slots in the period that were done in their own slot, out of those that are finished (done, part done, moved or not run). The same figure as Planning performance.", rowsHref: "/reports/plan-vs-actual", rowsLabel: "Plan vs actual" },
  avg_machine_utilization_percent: { how: "Run hours logged on the floor (start to end time of each run) ÷ available shift hours (24 h a day, two 12-hour shifts) of every active machine in the period. Runs with no times are left out.", rowsHref: "/reports/production?tab=machines", rowsLabel: "Machine use per machine" },
  packed_qty: { how: "Pieces packed in the period: boxes packed, plus the packing form on older cards.", rowsHref: "/production/box-labels", rowsLabel: "Boxes" },
  runs: { how: "Floor runs submitted in the period (batch entries and old one-form stages).", rowsHref: "/reports/employees", rowsLabel: "Runs by operator" },
  operators: { how: "People who logged runs in the period, from the operator written on each floor entry.", rowsHref: "/reports/employees", rowsLabel: "Employee performance" },
  // sales and dispatch
  backlog_orders: { how: "Orders released or part released / part dispatched and not yet closed, right now.", rowsHref: "/sales-orders", rowsLabel: "Open orders", pointInTime: true },
  closed_orders: { how: "Orders closed (not cancelled) whose last dispatch fell in the period.", rowsHref: "/sales-orders?status=closed", rowsLabel: "Closed orders" },
  otif_percent: { how: "Of the orders closed in the period that have a due date: the share whose last dispatch was on or before the earliest line due date AND that went in full (ordered less short-closed and held).", rowsHref: "/reports/sales", rowsLabel: "Closed orders" },
  order_to_dispatch_days: { how: "Average days from the order date (PO date, else the order's own date) to its last dispatch, for orders closed in the period.", rowsHref: "/reports/sales", rowsLabel: "Closed orders" },
  release_to_dispatch_days: { how: "Average days from release to the last dispatch, for orders closed in the period.", rowsHref: "/reports/sales", rowsLabel: "Closed orders" },
  delayed_orders: { how: "Open orders with a line still to ship whose due date is before today.", rowsHref: "/reports/exceptions", rowsLabel: "Delayed orders", pointInTime: true },
  dispatch_qty: { how: "Pieces on dispatch records in the period (the sales order dispatch log).", rowsHref: "/logistics/dispatch", rowsLabel: "Dispatches" },
  ready_job_count: { how: "Cards on the dispatch register that still have pieces to ship.", rowsHref: "/logistics/dispatch", rowsLabel: "Ready to dispatch", pointInTime: true },
  sealed_dispatches: { how: "Challans sealed in the period (a card can ship in several challans; each counts).", rowsHref: "/logistics/dispatch", rowsLabel: "Challans" },
  // quality
  pass_rate: { how: "In-process inspections in the period that passed, out of those passed or failed. Record-only and pending readings are not counted as failures.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  checked: { how: "In-process inspections saved in the period, counted by the production database.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  failed: { how: "In-process inspections in the period with a FAIL result.", rowsHref: "/reports/quality", rowsLabel: "Failed inspections" },
  active_holds: { how: "Quality holds still open (not released), right now.", rowsHref: "/quality", rowsLabel: "QC holds", pointInTime: true },
  // stock
  total_value: { how: "Everything in stock at its rate (a reel's or lot's own rate, else the material's rate), in ₹ only. Items with no rate are listed, not counted as ₹0.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  no_cost_count: { how: "Items in stock with no rate on the reel, lot or material: they are left out of the stock value.", rowsHref: "/inventory/rm-costing", rowsLabel: "RM costing", pointInTime: true },
  low_stock_count: { how: "Materials whose usable stock is below their reorder level (the active stock-alert rule, else the material's reorder level). A material with no reorder level is never low.", rowsHref: "/inventory/stock-alerts", rowsLabel: "Stock alerts", pointInTime: true },
  usable_kg: { how: "Paper free to issue: unrestricted stock less what is reserved.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  qc_hold_qty: { how: "Paper waiting for incoming QC.", rowsHref: "/quality/incoming", rowsLabel: "Incoming QC", pointInTime: true },
  blocked_qty: { how: "Paper on hold: blocked, released only on a concession, or sent for rework.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  floor_entries_to_review: { how: "Floor entries saved with a flag the owner reviews (before planning, other machine, QC out of band…).", rowsHref: "/reports/exceptions", rowsLabel: "Entries", pointInTime: true },
  // variance
  theoretical_kg: { how: "What the month's output should have used by the spec (month-end close, theoretical consumption).", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  ledger_kg: { how: "Issued to production in the month by the stock book.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  actual_kg: { how: "Actual use entered at month end (opening + received − closing count). Blank until entered.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  variance_percent: { how: "(Actual − theoretical) ÷ theoretical, for the month of the period's end date.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  variance_value: { how: "Variance kg × each material's rate, from the month-end close.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  rejected_qty: { how: "Rejected pieces (bamboos at Winding and Oven) on floor runs in the period, by the reason written on the run.", rowsHref: "/reports/employees", rowsLabel: "Runs" },
  // 30 Nov Stream E (pages): more keys used by the dashboard and report pages.
  // production (more)
  planned_slots: { how: "Machine slots planned in the period, from the planning board.", rowsHref: "/reports/plan-vs-actual", rowsLabel: "Plan vs actual" },
  run_hours: { how: "Hours from start to end time of every timed floor run in the period, on every active machine.", rowsHref: "/reports/production?tab=machines", rowsLabel: "Machine use per machine" },
  available_hours: { how: "24 hours a day (two 12-hour shifts) for every active machine, for the days of the period up to today.", rowsHref: "/reports/production?tab=machines", rowsLabel: "Machine use per machine" },
  untimed_runs: { how: "Floor runs in the period with no start or end time. They are left out of machine use.", rowsHref: "/production/job-cards", rowsLabel: "Job cards" },
  machines_tracked: { how: "Active machines in the machine list (each counted even with no runs), plus any machine a run was logged on that is not in the list.", rowsHref: "/system/machines", rowsLabel: "Machines" },
  operator_count: { how: "People who logged runs in the period, from the operator written on each floor entry.", rowsHref: "/reports/employees", rowsLabel: "Employee performance" },
  // sales (more)
  otif_measured: { how: "Orders closed in the period that have a due date: the orders OTIF is measured on.", rowsHref: "/sales-orders?status=closed", rowsLabel: "Closed orders" },
  order_to_release_days: { how: "Average days from the order date to its release, for orders closed in the period.", rowsHref: "/reports/sales", rowsLabel: "Closed orders" },
  orders_created: { how: "Orders entered in the period (cancelled orders left out).", rowsHref: "/sales-orders?status=all", rowsLabel: "Orders" },
  open_orders: { how: "Orders not yet closed or cancelled, right now.", rowsHref: "/sales-orders", rowsLabel: "Open orders", pointInTime: true },
  approval_queue: { how: "Orders waiting for approval, right now.", rowsHref: "/sales-orders?status=draft", rowsLabel: "Waiting for approval", pointInTime: true },
  open_value: { how: "Quantity still to ship × line rate on open orders, in ₹. Orders with no rate are named in the missing-data line, not counted as ₹0.", rowsHref: "/sales-orders", rowsLabel: "Open orders", pointInTime: true },
  // dashboard cards from the sales and job-card totals (not the owner pack)
  open_order_book_value: { how: "Quantity still to ship × line rate on every open order, from the sales database.", rowsHref: "/sales-orders", rowsLabel: "Open orders", pointInTime: true },
  booked_value: { how: "Quantity × line rate on every order booked (not cancelled), all time.", rowsHref: "/sales-orders?status=all", rowsLabel: "All orders", pointInTime: true },
  dispatched_value: { how: "Quantity dispatched × line rate on every order, all time.", rowsHref: "/reports/dispatch", rowsLabel: "Dispatch", pointInTime: true },
  expired_open_count: { how: "Open orders whose expiry date is before today.", rowsHref: "/sales-orders", rowsLabel: "Open orders", pointInTime: true },
  hold_qty: { how: "Pieces customers asked to hold, on orders held and closed.", rowsHref: "/sales-orders?status=closed", rowsLabel: "Closed orders", pointInTime: true },
  open_cards: { how: "Job cards not yet completed or cancelled, counted by the production database.", rowsHref: "/production/job-cards", rowsLabel: "Open job cards", pointInTime: true },
  due_overdue: { how: "Open job cards whose due date (the card's own, else its order's) is before today.", rowsHref: "/production/job-cards?due=overdue", rowsLabel: "Overdue cards", pointInTime: true },
  jobs_blocked: { how: "Open job cards with an active QC hold, or sitting at the QC stage.", rowsHref: "/production/job-cards", rowsLabel: "Job cards", pointInTime: true },
  qc_holds: { how: "Active QC holds on open job cards (a card can carry more than one).", rowsHref: "/quality", rowsLabel: "QC holds", pointInTime: true },
  dispatch_ready: { how: "Open job cards whose current stage is Dispatch.", rowsHref: "/logistics/dispatch", rowsLabel: "Ready to dispatch", pointInTime: true },
  // quality (more)
  passed: { how: "In-process inspections in the period with a PASS result.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  pending_or_record_only: { how: "Inspections in the period that are pending or record-only. They are not counted as passed or failed.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  measured: { how: "Inspections in the period that passed or failed: the ones the pass rate is worked out on.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  compliance_percent: { how: "The same as the pass rate: passed ÷ (passed + failed) in the period.", rowsHref: "/reports/quality", rowsLabel: "Inspections" },
  // stock (more)
  reserved_kg: { how: "Paper reserved for job cards and not yet issued.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  low_stock_critical: { how: "Low-stock materials whose usable stock is at or below the safety stock (the critical level of the stock-alert rule).", rowsHref: "/inventory/stock-alerts", rowsLabel: "Stock alerts", pointInTime: true },
  no_reorder_level_count: { how: "Items with no reorder level set. They are never shown as low stock.", rowsHref: "/inventory/stock-alert-policies", rowsLabel: "Stock-alert rules", pointInTime: true },
  paper_kg: { how: "Kraft paper on hand in kg (reels and coils), in every stock state.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  paper_reels: { how: "Paper reels on hand, without a cap on the count.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  dispatch_ready_job_count: { how: "Cards on the dispatch register that still have pieces to ship.", rowsHref: "/logistics/dispatch", rowsLabel: "Ready to dispatch", pointInTime: true },
  occupied_locations: { how: "Racks holding any stock (kg, pieces or reels) right now.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  total_locations: { how: "Racks set up for the plant.", rowsHref: "/inventory", rowsLabel: "Stock overview", pointInTime: true },
  // exceptions
  low_stock_items: { how: "Materials whose usable stock is below their reorder level (the active stock-alert rule, else the material's reorder level). A material with no reorder level is never low.", rowsHref: "/inventory/stock-alerts", rowsLabel: "Stock alerts", pointInTime: true },
  active_qc_holds: { how: "Quality holds still open (not released), right now.", rowsHref: "/quality", rowsLabel: "QC holds", pointInTime: true },
  // variance (more)
  variance_kg: { how: "Actual use − theoretical use, in kg, for the month of the period's end date.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  rows_over_tolerance: { how: "Materials whose variance is over the usage limit set for them.", rowsHref: "/production/reconciliation/limits", rowsLabel: "Usage limits" },
  issued_vs_theory_kg: { how: "Issued to production by the stock book − theoretical use, in kg.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  count_vs_issued_kg: { how: "Actual use from the month-end count − issued by the stock book, in kg.", rowsHref: "/production/reconciliation", rowsLabel: "Month-end close" },
  // plants
  plant_rows: { how: "One row per plant you can see. A blank cell means that plant's figure could not be loaded; it is never shown as 0.", rowsHref: "/reports/plants", rowsLabel: "Plants" },
}

export type ReportMeta = {
  calculated_at?: string | null
  period?: { start_date?: string | null; end_date?: string | null } | null
  parts?: Record<string, { ok?: boolean; error?: string | null } | undefined> | null
  data_notes?: Array<{ key?: string; text: string; href?: string | null; count?: number }> | null
}

/** The ⓘ for one KPI: its text, the period (or "Right now"), when it was calculated and the rows behind it. */
export function kpiInfo(key: string, meta?: ReportMeta | null, overrides?: Partial<InfoText>): KpiInfoSpec {
  const text = { ...(KPI_INFO[key] || { how: "Worked out by the server from the records of the chosen plant." }), ...(overrides || {}) }
  return {
    how: text.how,
    period: text.pointInTime ? "Right now" : formatPeriod(meta?.period?.start_date, meta?.period?.end_date),
    calculatedAt: meta?.calculated_at || null,
    rowsHref: text.rowsHref,
    rowsLabel: text.rowsLabel,
  }
}

/** The reason a KPI's part failed, or null. */
export function kpiError(meta: ReportMeta | null | undefined, key: string): string | null {
  const status = meta?.parts?.[key]
  if (!status || status.ok !== false) return null
  return status.error || "Could not load."
}

/** The data line under the KPIs. */
export function dataNotes(meta?: ReportMeta | null): DataNote[] {
  return (meta?.data_notes || []).filter(Boolean).map((note) => ({ text: note.text, href: note.href || undefined }))
}

/** Numbers that may be missing (a failed part sends null): never shown as 0. */
export const isNum = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value)
