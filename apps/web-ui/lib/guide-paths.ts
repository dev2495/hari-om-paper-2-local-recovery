/**
 * The "?" on every page (30 Nov 2026): which handbook chapter explains the page. The chapters are
 * docs/help-guide/chapters (served from public/docs/handbook); ids as in lib/handbook-chapters.ts. The first
 * prefix that holds the address wins, so longer addresses come first. Kept small on purpose: the page guides
 * in guide-content.ts carry the same chapter per page, but that file is too big to load on every page.
 */
const CHAPTER_BY_PREFIX: Array<[string, string]> = [
  ["/my-visitors", "ch-31"],
  ["/workspace/reports", "ch-27"],
  ["/workspace", "ch-01"],
  ["/settings/production-season", "ch-29"],
  ["/help/appearance", "ch-01"],
  ["/dashboard", "ch-02"],
  ["/landing", "ch-02"],
  ["/inbox", "ch-02"],
  ["/scan", "ch-03"],
  ["/sales-orders", "ch-04"],
  ["/specifications", "ch-05"],
  ["/specs", "ch-05"],
  ["/planning", "ch-12"],
  ["/production/job-cards/manage", "ch-11"],
  ["/production/job-cards/time-reconciliation", "ch-15"],
  ["/production/box-labels", "ch-10"],
  ["/production/job-cards", "ch-10"],
  ["/production/entry", "ch-13"],
  ["/production/reconciliation", "ch-15"],
  ["/quality", "ch-14"],
  ["/logistics/dispatch", "ch-16"],
  ["/inventory/fg-inward", "ch-26"],
  ["/purchase/scheduler", "ch-21"],
  ["/purchase/supplier-deliveries", "ch-21"],
  ["/purchase/discrepancies", "ch-22"],
  ["/purchase/debit-notes", "ch-22"],
  ["/purchase/registers", "ch-22"],
  ["/purchase/reports", "ch-27"],
  ["/purchase/inward", "ch-23"],
  ["/purchase/receipts", "ch-23"],
  ["/purchase", "ch-20"],
  ["/inventory/reels/issue", "ch-24"],
  ["/inventory/production-issue", "ch-24"],
  ["/inventory/issue-history", "ch-24"],
  ["/inventory/genealogy", "ch-24"],
  ["/inventory/stock-control", "ch-25"],
  ["/inventory/counts", "ch-25"],
  ["/inventory/locations", "ch-25"],
  ["/inventory/opening-stock", "ch-25"],
  ["/inventory", "ch-26"],
  ["/analytics", "ch-27"],
  ["/reports", "ch-27"],
  ["/documents", "ch-32"],
  ["/gate", "ch-31"],
  ["/system/gates", "ch-31"],
  ["/transport", "ch-33"],
  ["/masters/transport", "ch-33"],
  ["/masters", "ch-28"],
  ["/system", "ch-29"],
]

export function guideChapterFor(pathname: string): string | null {
  const path = (pathname || "/").split(/[?#]/)[0]
  const hit = CHAPTER_BY_PREFIX.find(([prefix]) => path === prefix || path.startsWith(prefix + "/"))
  return hit ? hit[1] : null
}

/** The page's own chapter in the handbook, else the page guide for the address. */
export function guideHrefFor(pathname: string): string {
  const chapter = guideChapterFor(pathname)
  const params = new URLSearchParams(chapter ? { tab: "handbook", chapter, route: pathname } : { route: pathname })
  return `/help?${params.toString()}`
}
