// Until October 2026 the site had a service worker that kept old pages and map tiles, among them CARTO's "API KEY
// REQUIRED" pictures. An installed copy asks for this file again: this one deletes that worker's caches and removes itself.

// The names @ducanh2912/next-pwa 10.2.9 gave its caches. Any other cache of this address is not ours to delete.
const OLD_CACHES = new Set([
  `workbox-precache-v2-${self.registration.scope}`,
  'start-url',
  'google-fonts-webfonts',
  'google-fonts-stylesheets',
  'static-font-assets',
  'static-image-assets',
  'next-static-js-assets',
  'next-image',
  'static-audio-assets',
  'static-video-assets',
  'static-js-assets',
  'static-style-assets',
  'next-data',
  'static-data-assets',
  'apis',
  'pages-rsc-prefetch',
  'pages-rsc',
  'pages',
  'cross-origin',
]);

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) if (OLD_CACHES.has(key)) await caches.delete(key);
      await self.registration.unregister();
      for (const page of await self.clients.matchAll({ type: 'window' })) page.navigate(page.url).catch(() => {});
    })(),
  );
});
