// Service worker de Vocalia : le site s'ouvre même avec un réseau faible.
// Seuls les fichiers du site sont gardés ; l'API et les chansons ne sont jamais mises en cache ici.
const VERSION = 'vocalia-v3';
const SHELL = [
  './', 'index.html', 'config.js', 'manifest.webmanifest', 'css/app.css',
  'js/app.js', 'js/api.js', 'js/ui.js', 'js/langues.js', 'js/lexique.js', 'js/synchro.js', 'js/clip.js',
  'fonts/fraunces-var.woff2', 'fonts/atkinson-next-var.woff2',
  'icons/favicon.svg', 'icons/logo-mark.svg', 'icons/icon-192.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  const immutable = /\/(fonts|icons)\//.test(url.pathname);
  if (immutable) {
    // Polices et icônes : le cache d'abord.
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      const copy = res.clone();
      if (res.ok) caches.open(VERSION).then((c) => c.put(req, copy));
      return res;
    })));
    return;
  }
  // Pages, scripts et styles : le réseau d'abord, pour recevoir les mises à jour, sinon le cache.
  event.respondWith(fetch(req).then((res) => {
    const copy = res.clone();
    if (res.ok) caches.open(VERSION).then((c) => c.put(req.mode === 'navigate' ? 'index.html' : req, copy));
    return res;
  }).catch(() => caches.match(req.mode === 'navigate' ? 'index.html' : req)));
});
