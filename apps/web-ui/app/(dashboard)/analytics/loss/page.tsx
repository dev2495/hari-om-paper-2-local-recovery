"use client"

import { useSupplierLoss, useGsmBfLoss, type LossReport } from "@/hooks/use-analytics"
import { useAnalyticsContext } from "@/components/providers/analytics-provider"
import { PartError, partErrorReason } from "@/components/reports/kpi-info"
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Cell } from "recharts"

// 30 Nov Stream E: the loss reports answer {rows, notes}. A winder shift with no reconciliation is skipped and named
// in the notes (it used to crash the whole report). Each chart has its own loading, failure and empty state.
function LossChart({
    title,
    subtitle,
    query,
    nameKey,
    rows,
    highTone,
}: {
    title: string
    subtitle: string
    query: { isLoading: boolean; isError: boolean; error: unknown; refetch: () => unknown }
    nameKey: string
    rows: any[]
    highTone: string
}) {
    return (
        <section className="flex h-96 flex-col rounded-xl border border-border bg-card p-6 shadow-sm">
            <h3 className="mb-2 font-semibold text-foreground">{title}</h3>
            <p className="mb-6 text-xs text-muted-foreground">{subtitle}</p>
            <div className="flex-1">
                {query.isLoading ? (
                    <p className="flex h-full items-center justify-center text-[13px] text-muted-foreground" role="status">Loading…</p>
                ) : query.isError ? (
                    <div className="flex h-full items-center justify-center px-4"><PartError reason={partErrorReason(query.error)} onRetry={() => void query.refetch()} /></div>
                ) : rows.length ? (
                    <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={rows} layout="vertical" margin={{ left: 20 }}>
                            <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="hsl(var(--chart-grid))" />
                            <XAxis type="number" tick={{ fontSize: 12 }} tickLine={false} axisLine={false} unit="%" />
                            <YAxis dataKey={nameKey} type="category" width={110} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} />
                            <Tooltip formatter={(value: number) => [`${Number(value).toLocaleString("en-IN", { maximumFractionDigits: 2 })}%`, "Loss"]} contentStyle={{ borderRadius: "8px", border: "1px solid hsl(var(--border))", background: "hsl(var(--popover))" }} cursor={{ fill: "hsl(var(--chart-grid))" }} />
                            <Bar dataKey="loss_percentage" name="Loss %" radius={[0, 4, 4, 0]}>
                                {rows.map((entry: any, index: number) => (
                                    <Cell key={`cell-${index}`} fill={Number(entry.loss_percentage) > 5 ? highTone : "hsl(var(--chart-axis))"} />
                                ))}
                            </Bar>
                        </BarChart>
                    </ResponsiveContainer>
                ) : (
                    <p className="flex h-full items-center justify-center text-center text-[13px] text-muted-foreground">No reconciled winder shifts in this period.</p>
                )}
            </div>
        </section>
    )
}

export default function LossAnalyticsPage() {
    const { startDate, endDate, plantId } = useAnalyticsContext()

    const supplierQuery = useSupplierLoss(startDate, endDate, plantId)
    const gsmQuery = useGsmBfLoss(startDate, endDate, plantId)
    const supplier: LossReport = supplierQuery.data || { rows: [], notes: [], skipped_shifts: [] }
    const gsm: LossReport = gsmQuery.data || { rows: [], notes: [], skipped_shifts: [] }

    // Top 10 of each
    const topSuppliers = supplier.rows.slice(0, 10)
    const topGsmBf = gsm.rows.slice(0, 10).map((d: any) => ({ ...d, name: `${d.gsm || "?"} GSM / ${d.bf || "?"} BF` }))
    const notes = Array.from(new Set([...supplier.notes, ...gsm.notes].filter(Boolean)))

    return (
        <div className="space-y-6">
            {notes.length ? (
                <ul className="space-y-1 rounded-xl border border-signal-amber-line bg-signal-amber-soft px-4 py-3 text-[13px] text-signal-amber-ink" aria-label="Notes on these numbers">
                    {notes.map((note) => <li key={note}>{note}</li>)}
                </ul>
            ) : null}
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                <LossChart
                    title="Material Loss % by Reel Supplier"
                    subtitle="Theoretical yield vs winder reconciliation output, per supplier."
                    query={supplierQuery}
                    nameKey="supplier_name"
                    rows={topSuppliers}
                    highTone="hsl(var(--chart-5))"
                />
                <LossChart
                    title="Loss % by GSM/BF Specification"
                    subtitle="Which paper properties are causing tears or yield issues."
                    query={gsmQuery}
                    nameKey="name"
                    rows={topGsmBf}
                    highTone="hsl(var(--chart-6))"
                />
            </div>
        </div>
    )
}
