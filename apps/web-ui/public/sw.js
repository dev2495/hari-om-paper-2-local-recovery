/*
 * Hari Om ERP service worker (30 Nov 2026): phone alerts only.
 * It shows a pushed alert and opens the page it points to when tapped. It caches nothing and never
 * answers page or API requests (no fetch handler), so the app always loads fresh from the server.
 */
self.addEventListener("install", () => self.skipWaiting())
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()))

self.addEventListener("push", (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch (error) {
    data = { title: "Hari Om ERP", body: event.data ? event.data.text() : "" }
  }
  const title = data.title || "Hari Om ERP"
  const url = typeof data.url === "string" && data.url.startsWith("/") && !data.url.startsWith("//") ? data.url : "/"
  const options = {
    body: data.body || "",
    icon: "/icons/icon-192.png",
    badge: "/icons/icon-192.png",
    tag: data.tag || undefined,
    renotify: Boolean(data.tag),
    requireInteraction: data.category === "visitor",
    vibrate: [200, 100, 200],
    data: { url },
  }
  event.waitUntil(self.registration.showNotification(title, options))
})

self.addEventListener("notificationclick", (event) => {
  event.notification.close()
  const target = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin).href
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true })
    for (const client of windows) {
      if (client.url.startsWith(self.location.origin) && "focus" in client) {
        await client.focus()
        if ("navigate" in client) {
          try { await client.navigate(target) } catch (error) { /* a page that cannot be moved: it is focused anyway */ }
        }
        return
      }
    }
    if (self.clients.openWindow) await self.clients.openWindow(target)
  })())
})
