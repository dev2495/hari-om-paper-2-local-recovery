"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"

import { api } from "@/lib/api"

/** My shortcuts, saved to the login (auth-service user_preferences), so the phone shows the same ones.
 * `shortcuts` is null until the person saves their own: the sidebar then shows the role's defaults. */
export type NavPreferences = { shortcuts: string[] | null; updated_at?: string | null }

const PREFERENCES_KEY = ["me-preferences"]

export function useNavPreferences(enabled = true) {
  return useQuery({
    queryKey: PREFERENCES_KEY,
    enabled,
    staleTime: 5 * 60_000,
    retry: 1,
    queryFn: async (): Promise<NavPreferences> => {
      const { data } = await api.get("/api/auth/me/preferences")
      return { shortcuts: Array.isArray(data?.shortcuts) ? data.shortcuts.map(String) : null, updated_at: data?.updated_at ?? null }
    },
  })
}

export function useSaveShortcuts() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (shortcuts: string[]) => {
      const { data } = await api.put("/api/auth/me/preferences", { shortcuts })
      return { shortcuts: Array.isArray(data?.shortcuts) ? data.shortcuts.map(String) : shortcuts, updated_at: data?.updated_at ?? null } as NavPreferences
    },
    // The star answers at once; a failed save puts the old list back.
    onMutate: async (shortcuts) => {
      await client.cancelQueries({ queryKey: PREFERENCES_KEY })
      const previous = client.getQueryData<NavPreferences>(PREFERENCES_KEY)
      client.setQueryData<NavPreferences>(PREFERENCES_KEY, { ...(previous || {}), shortcuts })
      return { previous }
    },
    onError: (_error, _shortcuts, context) => {
      if (context) client.setQueryData(PREFERENCES_KEY, context.previous)
    },
    onSuccess: (saved) => client.setQueryData(PREFERENCES_KEY, saved),
  })
}

export type RecordHit = { kind: string; kind_label: string; label: string; subtitle?: string; href: string }
export type RecordSearch = { query: string; items: RecordHit[]; warnings?: Array<{ source: string; message: string }> }

function useDebounced<T>(value: T, wait: number) {
  const [current, setCurrent] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setCurrent(value), wait)
    return () => window.clearTimeout(timer)
  }, [value, wait])
  return current
}

/** Records (order, job card, AIT reel, GRN, vendor, customer) for the Ctrl K search, plant-scoped by the BFF. */
export function useRecordSearch(query: string, enabled: boolean) {
  const debounced = useDebounced(query.trim(), 250)
  return useQuery<RecordSearch>({
    queryKey: ["record-search", debounced],
    enabled: enabled && debounced.length >= 2,
    staleTime: 30_000,
    retry: false,
    placeholderData: (previous) => previous,
    queryFn: async ({ signal }) => {
      const { data } = await api.get("/api/search/records", { params: { q: debounced }, signal })
      return { query: String(data?.query || debounced), items: Array.isArray(data?.items) ? data.items : [], warnings: data?.warnings || [] }
    },
  })
}
