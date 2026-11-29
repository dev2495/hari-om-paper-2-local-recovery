"use client"

// The purchase order in the client's own format (sample U-III/17, plan 29 Nov 2026): letterhead, GST NO. /
// DATE / VENDOR on the left, P.O. No. and contact on the right, Sr / Item / Description in two rows / Rate /
// Qty / Amount, totals, numbered terms, the special instruction box and "FOR <unit>". The same layout serves
// open POs, dated POs and normal POs; the server sends every text ready to print (PoDocument).

import type { PoDocument } from "@/lib/api-open-orders"
import { cn } from "@/lib/utils"

export function PoDocumentView({ doc, className }: { doc: PoDocument; className?: string }) {
  const contact = doc.contact_person || doc.vendor.contact
  return (
    <section className={cn("po-print rounded-xl border border-border bg-card p-4 text-[13px] text-foreground sm:p-6", className)} data-testid="po-document">
      <header className="border-b-2 border-foreground/70 pb-3 text-center">
        <p className="text-[19px] font-bold uppercase tracking-wide sm:text-[22px]">{doc.letterhead.name}</p>
        {doc.letterhead.tagline ? <p className="mt-0.5 text-[12.5px] font-semibold uppercase tracking-[0.08em] text-muted-foreground">{doc.letterhead.tagline}</p> : null}
        <p className="mt-1 text-[12px] leading-5 text-muted-foreground">{[doc.letterhead.address, doc.letterhead.email, doc.letterhead.phone].filter(Boolean).join(" · ")}</p>
      </header>

      <div className="grid gap-4 border-b border-border py-3 sm:grid-cols-2">
        <dl className="grid grid-cols-[84px_minmax(0,1fr)] gap-x-2 gap-y-1 text-[12.5px]">
          <dt className="font-semibold">GST NO.:</dt><dd className="break-words font-mono">{doc.letterhead.gstin || "–"}</dd>
          <dt className="font-semibold">DATE:</dt><dd>{doc.date_text}</dd>
          <dt className="font-semibold">VENDOR:</dt>
          <dd className="min-w-0">
            <p className="break-words font-semibold uppercase">{doc.vendor.name}</p>
            {doc.vendor.address ? <p className="whitespace-pre-line break-words text-muted-foreground">{doc.vendor.address}</p> : null}
            {doc.vendor.gstin ? <p className="font-mono text-muted-foreground">GSTIN {doc.vendor.gstin}</p> : null}
          </dd>
        </dl>
        <div className="sm:text-right">
          <p className="text-[16px] font-bold tracking-wide">{doc.title || "PURCHASE ORDER"}</p>
          <p className="mt-1 text-[13.5px]"><span className="font-semibold">P.O. No.:</span> <span className="font-bold">{doc.po_no}</span></p>
          {doc.against_open_po ? <p className="mt-0.5 text-[12.5px]">Against open P.O. {doc.against_open_po}{doc.delivery_text ? <> · Delivery: <span className="font-semibold">{doc.delivery_text}</span></> : null}</p> : doc.delivery_text ? <p className="mt-0.5 text-[12.5px]">Delivery: <span className="font-semibold">{doc.delivery_text}</span></p> : null}
          {doc.expected_text ? <p className="mt-0.5 text-[12.5px]">Expected: <span className="font-semibold">{doc.expected_text}</span></p> : null}
          {contact ? <p className="mt-0.5 text-[12.5px]">Contact: {contact}</p> : null}
          {doc.revision_no ? <p className="mt-0.5 text-[12px] text-muted-foreground">Revision {doc.revision_no}{doc.approval_text ? ` · ${doc.approval_text}` : ""}</p> : doc.approval_text ? <p className="mt-0.5 text-[12px] text-muted-foreground">{doc.approval_text}</p> : null}
        </div>
      </div>

      {/* Phone: one card per line so no column is cut off. Print and wider screens keep the table. */}
      <ul className="divide-y divide-border sm:hidden print:hidden" aria-label="Lines">
        {doc.lines.map((line) => (
          <li key={line.sr} className="py-3">
            <p className="font-semibold"><span className="mr-1.5 text-muted-foreground">{line.sr}.</span>{line.item}</p>
            <p className="mt-0.5 text-[12.5px]">{line.rows[0]}</p>
            {line.rows[1] ? <p className="text-[12.5px] text-muted-foreground">{line.rows[1]}</p> : null}
            <dl className="mt-1.5 grid grid-cols-3 gap-2 text-[12.5px]">
              <div><dt className="text-[11.5px] text-muted-foreground">Rate</dt><dd className={cn("font-medium tabular-nums", line.rate_needed && "font-semibold text-signal-amber-ink")}>{line.rate_needed ? "Rate needed" : line.rate_text}</dd></div>
              <div><dt className="text-[11.5px] text-muted-foreground">Qty (kg)</dt><dd className="font-medium tabular-nums">{line.qty_text}</dd></div>
              <div className="text-right"><dt className="text-[11.5px] text-muted-foreground">Amount</dt><dd className="font-semibold tabular-nums">{line.amount_text}</dd></div>
            </dl>
          </li>
        ))}
        <li className="flex items-baseline justify-between gap-3 py-3 font-semibold"><span>Total</span><span className="text-right tabular-nums">{doc.total_qty_text} kg · {doc.total_amount_text}</span></li>
      </ul>
      <div className="hidden overflow-x-auto sm:block print:block">
        <table className="w-full min-w-[640px] border-collapse text-[12.5px]">
          <thead>
            <tr className="border-b border-foreground/60 text-left">
              <th scope="col" className="w-10 px-2 py-2 font-semibold">Sr.</th>
              <th scope="col" className="w-32 px-2 py-2 font-semibold">Item</th>
              <th scope="col" className="px-2 py-2 font-semibold">Description</th>
              <th scope="col" className="px-2 py-2 text-right font-semibold">Rate</th>
              <th scope="col" className="px-2 py-2 text-right font-semibold">Qty (kg)</th>
              <th scope="col" className="px-2 py-2 text-right font-semibold">Amount</th>
            </tr>
          </thead>
          <tbody>
            {doc.lines.map((line) => (
              <tr key={line.sr} className="border-b border-border align-top">
                <td className="px-2 py-2 tabular-nums">{line.sr}</td>
                <td className="px-2 py-2 font-semibold uppercase">{line.item}</td>
                <td className="px-2 py-2"><p>{line.rows[0]}</p>{line.rows[1] ? <p className="mt-0.5 text-muted-foreground">{line.rows[1]}</p> : null}</td>
                <td className={cn("px-2 py-2 text-right tabular-nums", line.rate_needed && "font-semibold text-signal-amber-ink")}>{line.rate_needed ? "Rate needed" : line.rate_text}</td>
                <td className="px-2 py-2 text-right tabular-nums">{line.qty_text}</td>
                <td className="px-2 py-2 text-right font-semibold tabular-nums">{line.amount_text}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t-2 border-foreground/60 font-bold">
              <td colSpan={4} className="px-2 py-2 text-right">Total</td>
              <td className="px-2 py-2 text-right tabular-nums">{doc.total_qty_text}</td>
              <td className="px-2 py-2 text-right tabular-nums">{doc.total_amount_text}</td>
            </tr>
          </tfoot>
        </table>
      </div>

      {doc.deliveries.length ? (
        <div className="mt-4 border-t border-border pt-3">
          <p className="text-[12.5px] font-semibold">DELIVERY SCHEDULE</p>
          <ul className="mt-1 grid gap-0.5 text-[12px] text-muted-foreground sm:grid-cols-2">
            {doc.deliveries.map((row, index) => <li key={index}>{row.date_text} · {row.item} · {row.qty_text}{row.received_text ? ` · received ${row.received_text}` : ""}{row.open_text ? ` · open ${row.open_text}` : ""}{row.confirmation ? ` · ${row.confirmation}` : ""}</li>)}
          </ul>
        </div>
      ) : null}

      <div className="mt-4 border-t border-border pt-3">
        <p className="text-[12.5px] font-semibold">TERMS AND CONDITIONS:</p>
        {doc.terms.length ? (
          <ol className="mt-1 list-decimal space-y-0.5 pl-5 text-[12.5px] leading-5">
            {doc.terms.map((term, index) => <li key={index}>{term}</li>)}
          </ol>
        ) : <p className="mt-1 text-[12.5px] text-muted-foreground">None</p>}
      </div>
      <div className="mt-3 rounded-lg border border-foreground/40 px-3 py-2">
        <p className="text-[12.5px]"><span className="font-semibold">SPECIAL INSTRUCTION:</span> {doc.special_instruction || ""}</p>
      </div>
      <footer className="mt-8 flex flex-wrap items-end justify-between gap-3">
        <p className="text-[12px] text-muted-foreground">{doc.computer_generated}</p>
        <p className="text-[13px] font-bold uppercase">{doc.footer}</p>
      </footer>
    </section>
  )
}
