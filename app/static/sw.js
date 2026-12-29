// Tager kun imod beskeder og tryk på dem. Intet mellemgemmes, så siden altid er den nyeste.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('push', (e) => {
  let m = {};
  try { m = e.data.json(); } catch {}
  const jobs = [self.registration.showNotification(m.title || 'AI CLI Hub', {
    body: m.body || '', tag: m.chat || m.topic || 'proeve', renotify: true, icon: '/static/icon-192.png', data: { chat: m.chat || '', link: m.link || '' },
  })];
  // 0 betyder, at der ikke venter noget: så skal tallet på ikonet væk.
  if (typeof m.badge === 'number' && self.navigator.setAppBadge) jobs.push((m.badge ? self.navigator.setAppBadge(m.badge) : self.navigator.clearAppBadge()).catch(() => {}));
  e.waitUntil(Promise.all(jobs));
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const chat = e.notification.data?.chat || '', link = e.notification.data?.link || '';
  if (/^https:\/\//.test(link)) return e.waitUntil(self.clients.openWindow(link)); // en besked fra hubben om noget, der gøres på en anden side
  e.waitUntil((async () => {
    // Hubbens egne links: /?samtale=<id> åbner samtalen, /?side=<navn> en side (fx en påmindelse fra Puls)
    const to = new URLSearchParams(link.startsWith('/?') ? link.slice(2) : '');
    const samtale = chat || to.get('samtale') || '', side = to.get('side') || '';
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const main = open.filter((c) => new URL(c.url).pathname === '/'); // hentningssiden og spørgelinjen kan ikke vise en samtale
    const page = main.find((c) => c.visibilityState === 'visible') || main[0];
    if (!page) return self.clients.openWindow(samtale ? `/?samtale=${encodeURIComponent(samtale)}` : side ? `/?side=${encodeURIComponent(side)}` : '/');
    page.postMessage({ samtale, side });
    return page.focus().catch(() => {});
  })());
});
