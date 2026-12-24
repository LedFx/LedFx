// The page of LedFx 2 registered a service worker here. This one replaces it, drops its caches, and
// removes itself. The browser may still have that page itself, and would show it again: so this asks
// LedFx for the page first, which takes its place there.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
	event.waitUntil(
		(async () => {
			for (const name of await caches.keys()) await caches.delete(name);
			await self.registration.unregister();
			await fetch('./', { cache: 'reload' });
			for (const client of await self.clients.matchAll({ type: 'window' })) {
				// To the same address with a "#" in it, Firefox only jumps within the page that is there.
				// The new page takes the "?" out again (router.svelte.ts).
				const url = new URL(client.url);
				url.search = '?new-page';
				client.navigate(url.href);
			}
		})()
	);
});
