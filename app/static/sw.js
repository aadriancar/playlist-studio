self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(
    "Playlist Studio is offline. Reconnect to the site and try again.",
    {headers: {"Content-Type": "text/plain; charset=utf-8"}}
  )));
});
