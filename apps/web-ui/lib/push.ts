/**
 * Phone alerts by web push (30 Nov 2026, plan §10). The browser registers public/sw.js (push and
 * notificationclick only, no caching), asks once for permission, and sends its push endpoint to
 * /api/auth/push/subscriptions. The server keeps one row per device and sends visitor alerts to it.
 *
 * Android: Chrome, allow once; alerts arrive even with the ERP closed. iPhone: Safari › Share › Add to Home
 * Screen first (iOS 16.4 or later), open the ERP from that icon, then allow.
 */
import { api } from "@/lib/api"

export type PushState =
  | "unsupported" // this browser has no web push
  | "ios-needs-install" // iPhone / iPad in Safari: add to the home screen first
  | "server-off" // the server has phone alerts switched off
  | "denied" // the person blocked alerts for this site
  | "off" // can be turned on
  | "on" // this device gets alerts

export type PushConfig = { enabled: boolean; public_key: string | null; devices: number; categories: string[] }

const SW_PATH = "/sw.js"

export function isIos(): boolean {
  if (typeof navigator === "undefined") return false
  const ua = navigator.userAgent || ""
  return /iPad|iPhone|iPod/.test(ua) || (ua.includes("Macintosh") && typeof document !== "undefined" && "ontouchend" in document)
}

export function isStandalone(): boolean {
  if (typeof window === "undefined") return false
  return window.matchMedia?.("(display-mode: standalone)").matches || (navigator as any).standalone === true
}

export function pushSupported(): boolean {
  return typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window
}

function keyBytes(base64: string): Uint8Array {
  const padded = (base64 + "=".repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/")
  const raw = window.atob(padded)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i)
  return out
}

export async function pushConfig(): Promise<PushConfig> {
  const { data } = await api.get<PushConfig>("/api/auth/push/config")
  return data
}

async function registration(): Promise<ServiceWorkerRegistration> {
  const existing = await navigator.serviceWorker.getRegistration("/")
  if (existing) return existing
  return navigator.serviceWorker.register(SW_PATH, { scope: "/" })
}

export async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null
  const reg = await navigator.serviceWorker.getRegistration("/")
  return reg ? reg.pushManager.getSubscription() : null
}

/** What the "Allow phone alerts" button should say on this device. */
export async function pushState(config?: PushConfig | null): Promise<PushState> {
  if (!pushSupported()) return isIos() && !isStandalone() ? "ios-needs-install" : "unsupported"
  if (config && !config.enabled) return "server-off"
  if (Notification.permission === "denied") return "denied"
  const subscription = await currentSubscription()
  return subscription && Notification.permission === "granted" ? "on" : "off"
}

function deviceLabel(): string {
  const ua = navigator.userAgent || ""
  const os = /Android/.test(ua) ? "Android" : isIos() ? "iPhone" : /Windows/.test(ua) ? "Windows" : /Mac/.test(ua) ? "Mac" : "Computer"
  const browser = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser"
  return `${os} · ${browser}${isStandalone() ? " (app)" : ""}`
}

/** Ask permission (must run from a tap), subscribe and tell the server. */
export async function turnOnPush(): Promise<PushState> {
  if (!pushSupported()) return isIos() && !isStandalone() ? "ios-needs-install" : "unsupported"
  const config = await pushConfig()
  if (!config.enabled || !config.public_key) return "server-off"
  const permission = await Notification.requestPermission()
  if (permission !== "granted") return permission === "denied" ? "denied" : "off"
  const reg = await registration()
  await navigator.serviceWorker.ready
  let subscription = await reg.pushManager.getSubscription()
  const wanted = keyBytes(config.public_key)
  if (subscription) {
    // A subscription made with another server key cannot receive our alerts: make a new one.
    const current = subscription.options?.applicationServerKey
    const same = current && new Uint8Array(current as ArrayBuffer).every((byte, index) => byte === wanted[index])
    if (!same) {
      await subscription.unsubscribe().catch(() => undefined)
      subscription = null
    }
  }
  if (!subscription) subscription = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: wanted as BufferSource })
  const json = subscription.toJSON()
  await api.post("/api/auth/push/subscriptions", { endpoint: json.endpoint, keys: json.keys, device_label: deviceLabel() })
  return "on"
}

export async function turnOffPush(): Promise<PushState> {
  const subscription = await currentSubscription()
  if (subscription) {
    await api.post("/api/auth/push/subscriptions/remove", { endpoint: subscription.endpoint }).catch(() => undefined)
    await subscription.unsubscribe().catch(() => undefined)
  }
  return pushSupported() ? "off" : "unsupported"
}

export async function sendTestPush(): Promise<{ ok: boolean; message: string }> {
  const { data } = await api.post<{ ok: boolean; message: string }>("/api/auth/push/test", {})
  return data
}

/** Keep the server's copy of this device fresh (the browser may rotate the endpoint). Quiet on failure. */
export async function refreshPushSubscription(): Promise<void> {
  try {
    if (!pushSupported() || Notification.permission !== "granted") return
    const subscription = await currentSubscription()
    if (!subscription) return
    const json = subscription.toJSON()
    await api.post("/api/auth/push/subscriptions", { endpoint: json.endpoint, keys: json.keys, device_label: deviceLabel() })
  } catch {
    // Next visit tries again.
  }
}
