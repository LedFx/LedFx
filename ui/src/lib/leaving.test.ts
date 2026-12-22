import { expect, test, vi } from 'vitest';
import { goTo, router } from './router.svelte';
import { watchUnsaved } from './state/unsaved';

vi.stubGlobal('scrollTo', () => {}); // jsdom has none.

const shows = (name: string) => vi.waitFor(() => expect(router.current.name).toBe(name));
const asks = () => vi.waitFor(() => expect(router.leaving).toBeDefined());
const at = (hash: string) => vi.waitFor(() => expect(location.hash).toBe(hash));

test('a step away from unsaved changes waits, and a refused one leaves the history as it was', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	goTo({ name: 'audio' });
	await shows('audio');
	history.back();
	await shows('devices');
	goTo({ name: 'settings' });
	await shows('settings');
	let unsaved = true;
	const forget = watchUnsaved(() => unsaved);
	const entries = history.length;

	history.back();
	await asks();
	await at('#/settings');
	expect(router.current.name).toBe('settings');
	expect(history.length).toBe(entries);
	router.stay();

	history.back();
	await asks();
	await at('#/settings');
	router.leave();
	await shows('devices');
	expect(router.leaving).toBeUndefined();

	history.forward(); // Settings is still ahead, and the step there asks too.
	await asks();
	await at('#/devices');
	unsaved = false;
	history.forward();
	await shows('settings');
	forget();
});

test('a link asks, and a page that the app leaves by itself does not', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const forget = watchUnsaved(() => true);

	location.hash = '#/audio';
	await asks();
	await at('#/devices');
	router.leave();
	await shows('audio');

	const entries = history.length;
	goTo({ name: 'log' }, { replace: true });
	expect(router.current.name).toBe('log');
	expect(location.hash).toBe('#/log');
	expect(history.length).toBe(entries);
	expect(router.leaving).toBeUndefined();
	forget();
});

test('closing the tab asks while something is unsaved', () => {
	const closes = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
	expect(closes()).toBe(true);
	const forget = watchUnsaved(() => true);
	expect(closes()).toBe(false);
	forget();
	expect(closes()).toBe(true);
});
