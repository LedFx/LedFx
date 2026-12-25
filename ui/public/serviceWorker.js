// The page of LedFx 2 registered a service worker here. This one replaces it, drops its caches, and
// removes itself. The browser may still have that page itself, and would show it again: so this asks
// LedFx for the page first, which takes its place there. The classic page has a worker of its own.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
	event.waitUntil(
		(async () => {
			for (const name of await caches.keys()) await caches.delete(name);
			// Before it removes itself: after that, Safari doesn't send it any more.
			const answer = await fetch('./', { cache: 'reload' }).catch(() => undefined);
			await self.registration.unregister();
			if (!answer?.ok) return; // LedFx is off. The old page brings this worker again on its next visit.
			const page = new URL('./', self.location.href).pathname;
			for (const client of await self.clients.matchAll({ type: 'window' })) {
				const url = new URL(client.url);
				if (url.pathname !== page) continue; // the classic page, perhaps during a login
				// To the same address with a "#" in it, Firefox only jumps within the page that is there.
				// The new page takes the "?" out again (router.svelte.ts).
				url.search = '?new-page';
				client.navigate(url.href);
			}
		})()
	);
});
