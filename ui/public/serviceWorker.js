// The UI that LedFx shipped before this one registered a service worker here, and its cache would go on
// serving that UI. This one replaces it, drops the caches, and removes itself.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
	event.waitUntil(
		(async () => {
			for (const name of await caches.keys()) await caches.delete(name);
			await self.registration.unregister();
			for (const client of await self.clients.matchAll({ type: 'window' }))
				client.navigate(client.url);
		})()
	);
});
