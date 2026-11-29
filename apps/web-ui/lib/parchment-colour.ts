/**
 * Parchment colour as printed on the job card and box labels (client 29 Nov 2026).
 *
 * The colour pickers save "NAME / VENDOR" (the master colour name and its parchment company). The card prints
 * the master's colour name exactly as saved, so only a trailing " / <vendor>" that is a real vendor name in
 * Masters › Parchment is removed. A colour whose own name has a slash ("RED / WHITE STRIPE") prints in full;
 * the 21 Nov rule cut every colour at its first " / ".
 */
const squash = (value: unknown) => String(value ?? "").replace(/\s+/g, " ").trim()

/** Vendor names from the parchment vendor master rows ({ name }). */
export function vendorNamesOf(rows: unknown): string[] {
  return (Array.isArray(rows) ? rows : []).map((row: any) => squash(row?.name)).filter(Boolean)
}

export function colourWithoutVendor(value: unknown, vendorNames: string[]): string {
  const text = squash(value)
  const cut = text.lastIndexOf(" / ")
  if (cut <= 0) return text
  const tail = text.slice(cut + 3).trim().toUpperCase()
  const known = new Set(vendorNames.map((name) => squash(name).toUpperCase()))
  return known.has(tail) ? text.slice(0, cut).trim() : text
}
