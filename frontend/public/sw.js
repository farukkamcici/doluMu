// Until October 2026 the site had a service worker that kept old pages and map tiles, among them CARTO's "API KEY
// REQUIRED" pictures. An installed copy asks for this file again: this one deletes all that and removes itself.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) await caches.delete(key);
      await self.registration.unregister();
      for (const page of await self.clients.matchAll({ type: 'window' })) page.navigate(page.url).catch(() => {});
    })(),
  );
});
