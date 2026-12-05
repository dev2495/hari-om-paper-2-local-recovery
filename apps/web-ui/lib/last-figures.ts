/**
 * 5 Dec 2026: the last figures a home page showed, kept in this browser so the next visit opens with numbers
 * straight away (dimmed while the fresh ones load, then they count to the new values). Only the Owner pack and
 * the sales / job-card totals use it. Cleared at sign-in and sign-out, so the next person on a shared PC never
 * sees them. Read-only display: nothing is ever saved or decided from these copies.
 */
const PREFIX = "hariom.last."
const MAX_ENTRIES = 6
const MAX_AGE_MS = 3 * 24 * 60 * 60 * 1000

type Stored = { at: number; data: unknown }

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage
  } catch {
    return null
  }
}

const keyOf = (queryKey: readonly unknown[]) => PREFIX + JSON.stringify(queryKey)

export function readLastFigures<T = unknown>(queryKey: readonly unknown[]): T | undefined {
  const store = storage()
  if (!store) return undefined
  try {
    const raw = store.getItem(keyOf(queryKey))
    if (!raw) return undefined
    const parsed = JSON.parse(raw) as Stored
    if (!parsed || typeof parsed.at !== "number" || Date.now() - parsed.at > MAX_AGE_MS) return undefined
    return parsed.data as T
  } catch {
    return undefined
  }
}

export function saveLastFigures(queryKey: readonly unknown[], data: unknown) {
  const store = storage()
  if (!store || data === undefined || data === null) return
  try {
    const own = Object.keys(store).filter((key) => key.startsWith(PREFIX) && key !== keyOf(queryKey))
    // Oldest first out, so a few periods and plants fit without filling the browser's storage.
    if (own.length >= MAX_ENTRIES) {
      own
        .map((key) => {
          try { return { key, at: (JSON.parse(store.getItem(key) || "{}") as Stored).at || 0 } } catch { return { key, at: 0 } }
        })
        .sort((a, b) => a.at - b.at)
        .slice(0, own.length - MAX_ENTRIES + 1)
        .forEach(({ key }) => store.removeItem(key))
    }
    store.setItem(keyOf(queryKey), JSON.stringify({ at: Date.now(), data } satisfies Stored))
  } catch {
    // Storage full or blocked: the page simply loads as before.
  }
}

export function clearLastFigures() {
  const store = storage()
  if (!store) return
  try {
    Object.keys(store).filter((key) => key.startsWith(PREFIX)).forEach((key) => store.removeItem(key))
  } catch {
    // Ignore storage errors.
  }
}
