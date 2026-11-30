"use client"

/**
 * Job card back (30 Nov 2026, plan section 8): the hand-drawn landscape spec page, printed from the card's own
 * release record (the same frozen BOM as the front's "Paper … g, Glue … g"), never from a live recompute.
 * Blocks follow the plant's job card layout. A value that is not known prints as a blank cell to write in, never
 * 0.00. The page is 287 × 200 mm; the job card turns it a quarter onto the portrait sheet.
 */
import { useEffect, useRef } from "react"

import { NotchDiagramPanel } from "@/components/specs/NotchDiagramPanel"
import type { JobCardLayoutConfig, JobCardPrintFacts, MoistureBand } from "@/lib/job-card-layout"
import { allocateAdhesivePlies } from "@/lib/spec-print"

type DispatchRow = { dispatch_date?: string; dispatch_qty?: number; pending_qty?: number; vehicle_no?: string; vehicle?: string; sign?: string }

type Props = {
  facts: JobCardPrintFacts | null | undefined
  layout: JobCardLayoutConfig
  layoutVersion: string
  dispatchRows: DispatchRow[]
  loading?: boolean
  failed?: boolean
}

const DISPATCH_ROWS = 5

function fmt(value: number | null | undefined, digits = 2) {
  if (value == null || !Number.isFinite(Number(value))) return ""
  return Number(value).toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })
}
function unit(value: number | null | undefined, suffix: string, digits = 2) {
  const text = fmt(value, digits)
  return text ? `${text} ${suffix}` : ""
}
function trimNum(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return ""
  return String(Number(Number(value).toFixed(3)))
}
function bandText(band: MoistureBand) {
  if (!band) return ""
  if (band.min != null && band.max != null) return `${trimNum(band.min)}–${trimNum(band.max)}`
  if (band.min != null) return `≥ ${trimNum(band.min)}`
  if (band.max != null) return `≤ ${trimNum(band.max)}`
  return ""
}
function dmy(value: string | null | undefined) {
  const text = String(value || "")
  const match = text.match(/^(\d{4})-(\d{2})-(\d{2})/)
  return match ? `${match[3]}-${match[2]}-${match[1]}` : text
}

function Moisture({ band }: { band: MoistureBand }) {
  if (!band) return <span className="jcb-write" data-blank="true" />
  return (
    <span>
      <b>{fmt(band.mid, 1)}%</b> <span className="jcb-hint">({bandText(band)}, {band.source})</span>
    </span>
  )
}

export function JobCardBack({ facts, layout, layoutVersion, dispatchRows, loading, failed }: Props) {
  const fitRef = useRef<HTMLDivElement | null>(null)
  const blocks = layout.back_blocks
  const hindi = layout.language !== "EN"

  // The back stays one sheet: scale a long recipe down to fit, like the front.
  useEffect(() => {
    const inner = fitRef.current
    const box = inner?.parentElement
    if (!inner || !box || typeof ResizeObserver === "undefined") return
    const fit = () => {
      inner.style.transform = ""
      inner.style.width = ""
      const natural = inner.offsetHeight
      const room = box.clientHeight
      const scale = natural > room + 1 ? Math.max(0.6, room / natural) : 1
      inner.dataset.fit = scale.toFixed(3)
      if (scale < 1) {
        inner.style.transform = `scale(${scale})`
        inner.style.width = `${100 / scale}%`
      }
    }
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(inner)
    window.addEventListener("beforeprint", fit)
    return () => {
      observer.disconnect()
      window.removeEventListener("beforeprint", fit)
    }
  }, [facts, layout])

  if (!facts) {
    return (
      <div className="jcb-root" data-testid="spec-back">
        <p className="jcb-wait">{failed ? "The back could not load. Reload the page before printing." : loading ? "Loading the back…" : "No specification is linked to this job card."}</p>
        <JobCardBackStyles />
      </div>
    )
  }
  const back = facts.back
  const strip = back.size_strip
  const paper = back.paper
  const wetDry = back.wet_dry
  const adhesive = back.adhesive
  const tooling = back.tooling
  const packing = back.packing
  const weights = back.weight_table
  const allowance = back.bamboo_allowance
  const footer = back.footer
  const adhesivePlies = allocateAdhesivePlies(adhesive.rows.map((row) => ({ ratio: Number(row.ratio_pct || 0) })), Number(paper.total_plies || 0))
  const lossText = wetDry.moisture_loss_pct != null ? `${fmt(wetDry.moisture_loss_pct)}%` : ""
  const dispatchShown = dispatchRows.length > DISPATCH_ROWS ? dispatchRows.slice(-DISPATCH_ROWS) : dispatchRows
  const H = ({ children }: { children: string }) => (hindi ? <small>{children}</small> : null)

  const sizeCells: Array<[string, string]> = [
    ["Mandrel / ID", strip.mandrel],
    ["OD", unit(strip.od_mm, "mm")],
    ["Length", unit(strip.length_mm, "mm")],
    ["Dry weight", unit(strip.dry_weight_g, "g")],
    ["CS", unit(strip.cs_kgf, "kgf", 0)],
    ["Thickness", unit(strip.thickness_mm, "mm", 3)],
    ["Moisture loss", lossText],
    ["Pcs / bamboo", strip.pcs_per_bamboo ? String(strip.pcs_per_bamboo) : ""],
  ]
  const toolingRows: Array<[string, string, string, string]> = [
    ["Notch type", tooling.notch_type, "Box", packing.box],
    ["Blade", tooling.blade, "Qty / box", packing.qty_per_box ? `${packing.qty_per_box} pcs` : ""],
    ["Holder", tooling.holder, "Plastic", packing.plastic],
    ["Direction", tooling.direction, "Plastic / box", [packing.plastic_per_box ? `${packing.plastic_per_box} pc` : "", packing.plastic_weight_per_box_kg ? `${fmt(packing.plastic_weight_per_box_kg, 3)} kg` : ""].filter(Boolean).join(" · ")],
    ["Notch tool", tooling.notch_tool, "Fadda", [packing.fadda, packing.fadda_per_box ? `${packing.fadda_per_box} pcs` : ""].filter(Boolean).join(" · ")],
    ["Distance · depth", [tooling.distance_mm != null ? fmt(tooling.distance_mm, 1) : "", tooling.depth_mm != null ? fmt(tooling.depth_mm, 1) : ""].filter(Boolean).join(" · ") + (tooling.distance_mm != null || tooling.depth_mm != null ? " mm" : ""), "BOPP", packing.bopp == null ? "" : packing.bopp ? "Yes" : "No"],
    ["V + flat · punch", [tooling.v_flat, tooling.punch].filter(Boolean).join(" · "), "", ""],
  ]
  const drawingTitle = [back.drawing.notch_type, back.drawing.direction, back.drawing.distance_mm ? `distance ${fmt(back.drawing.distance_mm, 1)} mm` : "", back.drawing.depth_mm ? `depth ${fmt(back.drawing.depth_mm, 1)} mm` : "", back.drawing.tube_length_mm ? `tube ${fmt(back.drawing.tube_length_mm, 0)} mm` : ""].filter(Boolean).join(" · ")
  const leftHasContent = blocks.paper || blocks.wet_dry || blocks.bamboo_allowance || blocks.drawing
  const rightHasContent = blocks.adhesive || blocks.parchment || blocks.notch_packing || blocks.wet_dry || blocks.dispatch

  return (
    <div className="jcb-root" data-testid="spec-back" data-layout-version={layoutVersion}>
      <div className="jcb-fit" ref={fitRef}>
        {blocks.size_strip ? (
          <table className="jcb-table jcb-strip" data-testid="back-size-strip">
            <tbody>
              <tr>
                {sizeCells.map(([label, value]) => (
                  <td key={label}><span className="jcb-lbl">{label}</span><b>{value}</b></td>
                ))}
              </tr>
            </tbody>
          </table>
        ) : null}

        <div className="jcb-cols">
          {leftHasContent ? (
            <div className="jcb-col jcb-col-left">
              {blocks.paper ? (
                <table className="jcb-table jcb-paper" data-testid="spec-back-paper">
                  <colgroup>
                    <col style={{ width: "24%" }} /><col style={{ width: "17%" }} /><col style={{ width: "11%" }} /><col style={{ width: "12%" }} />
                    <col style={{ width: "10%" }} /><col style={{ width: "8%" }} /><col style={{ width: "18%" }} />
                  </colgroup>
                  <tbody>
                    <tr>
                      <td colSpan={7} className="jcb-band">
                        Paper combination <small>{[paper.paper_count ? `${paper.paper_count} paper${paper.paper_count === 1 ? "" : "s"}` : "", paper.total_plies ? `${paper.total_plies} plies` : "", paper.total_gsm ? `combined GSM ${fmt(paper.total_gsm, 0)}` : ""].filter(Boolean).join(" · ")}</small>
                      </td>
                    </tr>
                    <tr><th>Code</th><th>Variety</th><th>GSM</th><th>Plybond</th><th>Bulk</th><th>Ply</th><th>Weight</th></tr>
                    {paper.rows.map((row, index) => (
                      <tr key={`${row.paper_id}-${index}`} data-testid="back-paper-row">
                        <td><b>{row.code}</b></td>
                        <td>{row.variety}</td>
                        <td className="jcb-num">{fmt(row.gsm, 0)}</td>
                        <td className="jcb-num">{fmt(row.ply_bond, 2)}</td>
                        <td className="jcb-num">{fmt(row.bulk, 2)}</td>
                        <td className="jcb-num"><b>{row.plies ?? ""}</b></td>
                        <td className="jcb-num" data-testid="back-paper-weight"><b>{unit(row.weight_g, "g")}</b></td>
                      </tr>
                    ))}
                    {paper.rows.length === 0 ? <tr className="jcb-blank"><td colSpan={7} /></tr> : null}
                    <tr className="jcb-total">
                      <th colSpan={2}>Total paper</th>
                      <th className="jcb-num jcb-nowrap">{fmt(paper.total_gsm, 0)}</th>
                      <th /><th />
                      <th className="jcb-num">{paper.total_plies ?? ""}</th>
                      <th className="jcb-num jcb-nowrap" data-testid="back-paper-total">{unit(paper.total_weight_g, "g")}</th>
                    </tr>
                    {paper.notes.length ? <tr><td colSpan={7} className="jcb-note">{paper.notes.join(" ")}</td></tr> : null}
                  </tbody>
                </table>
              ) : null}

              {blocks.wet_dry ? (
                <table className="jcb-table" data-testid="back-wet-dry">
                  <colgroup><col style={{ width: "14%" }} /><col style={{ width: "20%" }} /><col style={{ width: "20%" }} /><col style={{ width: "46%" }} /></colgroup>
                  <tbody>
                    <tr><th /><th>ID</th><th>OD</th><th>Moisture</th></tr>
                    <tr><th>Wet <H>गीला</H></th><td>{unit(wetDry.wet.id_mm, "mm")}</td><td>{unit(wetDry.wet.od_mm, "mm")}</td><td data-testid="back-wet-moisture"><Moisture band={wetDry.wet.moisture} /></td></tr>
                    <tr><th>Dry <H>सूखा</H></th><td>{unit(wetDry.dry.id_mm, "mm")}</td><td>{unit(wetDry.dry.od_mm, "mm")}</td><td data-testid="back-dry-moisture"><Moisture band={wetDry.dry.moisture} /></td></tr>
                    <tr>
                      <td colSpan={4} className="jcb-loss">
                        Moisture loss wet → dry: <b>{lossText}</b>
                        {wetDry.dry_weight_g && wetDry.wet_weight_g ? (
                          <> · dry weight {unit(wetDry.dry_weight_g, "g")} ÷ (1 − {fmt(wetDry.moisture_loss_pct, 0)}%) = wet weight <b>{unit(wetDry.wet_weight_g, "g")}</b></>
                        ) : null}
                      </td>
                    </tr>
                  </tbody>
                </table>
              ) : null}

              {blocks.bamboo_allowance ? (
                <table className="jcb-table" data-testid="back-bamboo-allowance">
                  <tbody>
                    <tr><td colSpan={6} className="jcb-band">Bamboo allowance <small>cut, yield and trim</small></td></tr>
                    <tr><th>Usable length</th><th>Finished length</th><th>Trim length</th><th>Finished wet</th><th>Finished dry</th><th>Trim wet / dry</th></tr>
                    <tr>
                      <td>{unit(allowance.usable_length_mm, "mm", 0)}</td>
                      <td>{unit(allowance.finished_length_mm, "mm", 0)}</td>
                      <td>{unit(allowance.trim_length_mm, "mm", 0)}</td>
                      <td>{unit(allowance.finished_wet_g, "g")}</td>
                      <td>{unit(allowance.finished_dry_g, "g")}</td>
                      <td>{allowance.trim_wet_g != null || allowance.trim_dry_g != null ? `${fmt(allowance.trim_wet_g)} / ${fmt(allowance.trim_dry_g)} g` : ""}</td>
                    </tr>
                  </tbody>
                </table>
              ) : null}

              {blocks.drawing ? (
                <table className="jcb-table jcb-drawing" data-testid="spec-back-notch">
                  <tbody>
                    <tr><td className="jcb-band">Drawing <small>{drawingTitle}</small></td></tr>
                    <tr>
                      <td className="jcb-drawing-cell">
                        <NotchDiagramPanel
                          className="!border-0 !p-0 !shadow-none"
                          data={{
                            tubeLengthMm: Number(back.drawing.tube_length_mm || 0),
                            notchDistanceMm: Number(back.drawing.distance_mm || 0),
                            notchDepthMm: Number(back.drawing.depth_mm || 0),
                            notchType: back.drawing.notch_type || "",
                            tubeDirection: back.drawing.direction || "",
                            outerDiameterMm: Number(back.drawing.od_mm || 0),
                          }}
                        />
                      </td>
                    </tr>
                  </tbody>
                </table>
              ) : null}
            </div>
          ) : null}

          {rightHasContent ? (
            <div className="jcb-col jcb-col-right">
              {blocks.adhesive ? (
                <table className="jcb-table" data-testid="spec-back-adhesive">
                  <colgroup><col style={{ width: "40%" }} /><col style={{ width: "14%" }} /><col style={{ width: "20%" }} /><col style={{ width: "26%" }} /></colgroup>
                  <tbody>
                    <tr><td colSpan={4} className="jcb-band">Adhesive <small>parts total {adhesive.total_ratio_pct != null ? `${fmt(adhesive.total_ratio_pct, 0)}%` : ""}</small></td></tr>
                    <tr><th>Code</th><th>Ply</th><th>Part</th><th>Weight</th></tr>
                    {adhesive.rows.map((row, index) => (
                      <tr key={`${row.code}-${index}`}>
                        <td><b>{row.code}</b></td>
                        <td className="jcb-num">{adhesivePlies[index] || ""}</td>
                        <td className="jcb-num">{row.ratio_pct != null ? `${fmt(row.ratio_pct)}%` : ""}</td>
                        <td className="jcb-num"><b>{unit(row.weight_g, "g")}</b></td>
                      </tr>
                    ))}
                    {adhesive.rows.length === 0 ? <tr className="jcb-blank"><td colSpan={4} /></tr> : null}
                    <tr className="jcb-total">
                      <th>Total adhesive</th>
                      <th className="jcb-num">{paper.total_plies ?? ""}</th>
                      <th className="jcb-num">{adhesive.total_ratio_pct != null ? `${fmt(adhesive.total_ratio_pct, 0)}%` : ""}</th>
                      <th className="jcb-num jcb-nowrap">{unit(adhesive.total_weight_g, "g")}</th>
                    </tr>
                  </tbody>
                </table>
              ) : null}

              {blocks.parchment ? (
                <table className="jcb-table" data-testid="back-parchment">
                  <tbody>
                    <tr>
                      <th>Parchment <H>पार्चमेंट</H></th>
                      <td><span className="jcb-lbl">Bamboo length</span><b>{unit(back.parchment.bamboo_length_mm, "mm", 0)}</b></td>
                      <td><span className="jcb-lbl">Tube length</span><b>{unit(back.parchment.tube_length_mm, "mm", 0)}</b></td>
                      <td><span className="jcb-lbl">Dry basis</span><b>{unit(back.parchment.dry_basis_g, "g")}</b></td>
                    </tr>
                  </tbody>
                </table>
              ) : null}

              {blocks.notch_packing ? (
                <table className="jcb-table jcb-tooling" data-testid="back-notch-packing">
                  <colgroup><col style={{ width: "22%" }} /><col style={{ width: "28%" }} /><col style={{ width: "20%" }} /><col style={{ width: "30%" }} /></colgroup>
                  <tbody>
                    <tr><th colSpan={2}>Notch &amp; tooling</th><th colSpan={2}>Packing</th></tr>
                    {toolingRows.map(([a, b, c, d]) => (
                      <tr key={a}><td>{a}</td><td><b>{b}</b></td><td>{c}</td><td><b>{d}</b></td></tr>
                    ))}
                  </tbody>
                </table>
              ) : null}

              {blocks.wet_dry ? (
                <table className="jcb-table" data-testid="back-weight-table">
                  <tbody>
                    <tr><th /><th>Weight</th><th>Moisture</th><th>C.S</th><th>Pasting</th></tr>
                    <tr>
                      <th>Wet <H>गीला</H></th>
                      <td data-testid="back-wet-weight">{unit(weights.wet.weight_g, "g")}</td>
                      <td>{weights.wet.moisture ? `${fmt(weights.wet.moisture.mid, 1)}%` : ""}</td>
                      <td>{unit(weights.wet.cs_kgf, "kgf", 0)}</td>
                      <td />
                    </tr>
                    <tr>
                      <th>Dry <H>सूखा</H></th>
                      <td>{unit(weights.dry.weight_g, "g")}</td>
                      <td>{weights.dry.moisture ? `${fmt(weights.dry.moisture.mid, 1)}%` : ""}</td>
                      <td>{unit(weights.dry.cs_kgf, "kgf", 0)}</td>
                      <td>Visual OK / NG</td>
                    </tr>
                  </tbody>
                </table>
              ) : null}

              {blocks.dispatch ? (
                <table className="jcb-table jcb-dispatch" data-testid="print-dispatch">
                  <tbody>
                    <tr><td colSpan={5} className="jcb-band jcb-band-center">Dispatch <H>डिस्पैच</H></td></tr>
                    <tr><th>Date</th><th>Qty</th><th>Pending</th><th>Vehicle</th><th>Sign</th></tr>
                    {dispatchRows.length > DISPATCH_ROWS ? (
                      <tr><td colSpan={5} className="jcb-note">{dispatchRows.length - DISPATCH_ROWS} earlier dispatches are on the dispatch register.</td></tr>
                    ) : null}
                    {Array.from({ length: DISPATCH_ROWS }, (_, index) => {
                      const row = dispatchShown[index]
                      return (
                        <tr key={`dispatch-${index}`} className="jcb-blank" data-testid="print-dispatch-row">
                          <td>{row?.dispatch_date ? dmy(row.dispatch_date) : ""}</td>
                          <td className="jcb-num">{row?.dispatch_qty != null ? fmt(row.dispatch_qty, 0) : ""}</td>
                          <td className="jcb-num">{row?.pending_qty != null ? fmt(row.pending_qty, 0) : ""}</td>
                          <td>{row?.vehicle_no || row?.vehicle || ""}</td>
                          <td>{row?.sign || ""}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              ) : null}
            </div>
          ) : null}
        </div>

        <table className="jcb-table jcb-footer" data-testid="back-footer">
          <tbody>
            <tr>
              <td><span className="jcb-lbl">Spec no.</span><b>{footer.spec_no}</b></td>
              <td><span className="jcb-lbl">Version</span><b>{footer.version}</b></td>
              <td><span className="jcb-lbl">Date</span><b>{dmy(footer.date)}</b></td>
              <td><span className="jcb-lbl">Last updated</span><b>{dmy(footer.last_updated)}</b></td>
              <td><span className="jcb-lbl">Status</span><b>{footer.status}</b></td>
              <td><span className="jcb-lbl">Job card</span><b>{footer.job_card_no}</b></td>
              <td className="jcb-layout"><span className="jcb-lbl">Layout</span><b data-testid="back-layout-version">v{layoutVersion}</b></td>
            </tr>
          </tbody>
        </table>
      </div>
      <JobCardBackStyles />
    </div>
  )
}

function JobCardBackStyles() {
  return (
    <style jsx global>{`
      .jcb-root { box-sizing: border-box; width: 287mm; height: 200mm; overflow: hidden; background: #fff; color: #111; padding: 2mm; font-family: Arial, "Helvetica Neue", "Nirmala UI", "Mangal", "Noto Sans Devanagari", sans-serif; }
      .jcb-fit { transform-origin: top left; }
      .jcb-wait { margin: 20mm; font-size: 12pt; color: #475569; }
      .jcb-cols { display: grid; grid-template-columns: 54% 46%; gap: 0 2mm; align-items: start; margin-top: 1.2mm; }
      .jcb-col { display: grid; gap: 1.2mm; align-content: start; min-width: 0; }
      .jcb-root table.jcb-table { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 0; }
      .jcb-root table.jcb-table td, .jcb-root table.jcb-table th { border: 0.8pt solid #333; padding: 0.5mm 1.2mm; height: 5.4mm; vertical-align: middle; font-size: 8.4pt; line-height: 1.15; text-align: left; overflow-wrap: anywhere; color: #111; white-space: normal; letter-spacing: 0; }
      .jcb-root table.jcb-table th { background: #efefef; font-weight: 700; font-size: 8pt; }
      .jcb-root table.jcb-table th small, .jcb-root .jcb-band small { margin-left: 1.2mm; font-size: 7pt; font-weight: 600; letter-spacing: 0; text-transform: none; }
      .jcb-root table.jcb-table td.jcb-band { background: #3a3f44; color: #fff; font-weight: 800; letter-spacing: 0.08em; font-size: 8.6pt; text-transform: uppercase; }
      .jcb-root table.jcb-table td.jcb-band small { color: #fff; opacity: 0.9; }
      .jcb-root table.jcb-table td.jcb-band-center { text-align: center; letter-spacing: 0.18em; }
      .jcb-root table.jcb-table .jcb-num { text-align: right; font-variant-numeric: tabular-nums; }
      .jcb-root table.jcb-table .jcb-nowrap { white-space: nowrap; overflow-wrap: normal; }
      .jcb-root table.jcb-table tr.jcb-blank td { height: 6.4mm; }
      .jcb-root table.jcb-table td.jcb-note { font-size: 7pt; color: #475569; height: auto; }
      .jcb-root table.jcb-table td.jcb-loss { height: auto; font-size: 7.8pt; }
      .jcb-root .jcb-lbl { display: block; font-size: 6.8pt; color: #333; text-transform: uppercase; letter-spacing: 0.03em; line-height: 1.1; }
      .jcb-root .jcb-hint { font-size: 7pt; color: #555; }
      .jcb-root .jcb-write { display: inline-block; min-width: 18mm; }
      .jcb-strip td { width: 12.5%; }
      .jcb-strip td b { font-size: 9.4pt; }
      .jcb-root table.jcb-tooling td { height: 5mm; font-size: 7.8pt; }
      .jcb-root td.jcb-drawing-cell { height: auto; padding: 0.6mm 1.2mm; }
      .jcb-drawing-cell svg { width: 100%; height: auto; max-height: 40mm; }
      .jcb-drawing-cell p, .jcb-drawing-cell dl, .jcb-drawing-cell figcaption { display: none !important; }
      .jcb-footer { margin-top: 1.2mm !important; }
      .jcb-footer td b { font-size: 9pt; }
      .jcb-root table.jcb-footer td.jcb-layout { width: 9%; }
    `}</style>
  )
}
