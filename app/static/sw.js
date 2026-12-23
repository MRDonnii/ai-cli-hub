// Tager kun imod beskeder og tryk på dem. Intet mellemgemmes, så siden altid er den nyeste.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('push', (e) => {
  let m = {};
  try { m = e.data.json(); } catch {}
  const jobs = [self.registration.showNotification(m.title || 'AI CLI Hub', {
    body: m.body || '', tag: m.chat || 'proeve', renotify: true, icon: '/static/icon-192.png', data: { chat: m.chat || '' },
  })];
  if (m.badge && self.navigator.setAppBadge) jobs.push(self.navigator.setAppBadge(m.badge).catch(() => {}));
  e.waitUntil(Promise.all(jobs));
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const chat = e.notification.data?.chat || '';
  e.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const page = open.find((c) => c.visibilityState === 'visible') || open[0];
    if (!page) return self.clients.openWindow(chat ? `/?samtale=${encodeURIComponent(chat)}` : '/');
    page.postMessage({ samtale: chat });
    return page.focus().catch(() => {});
  })());
});
