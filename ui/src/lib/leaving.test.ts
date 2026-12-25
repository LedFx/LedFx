import { expect, test, vi } from 'vitest';
import { goTo, parseRoute, router } from './router.svelte';
import { watchDialog } from './state/open-dialogs';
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

/** A form that is being saved, until LedFx takes it or refuses it. */
function beginSave() {
	let isUnsaved = true;
	let answer = () => {};
	const saving = new Promise<void>((resolve) => (answer = resolve));
	const forget = watchUnsaved(
		() => isUnsaved,
		() => saving
	);
	const take = () => ((isUnsaved = false), answer());
	return { take, refuse: answer, forget, saving, isUnsaved: () => isUnsaved };
}

test('a step during a save goes on once LedFx has it', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { take, forget } = beginSave();
	goTo({ name: 'audio' });
	await at('#/audio');
	await at('#/devices');
	expect([router.current.name, router.leaving]).toEqual(['devices', undefined]);
	take();
	await shows('audio');
	expect(router.leaving).toBeUndefined();
	forget();
});

test('whoever says Stay stays, also when LedFx answers afterwards', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { take, forget } = beginSave();
	goTo({ name: 'audio' });
	await at('#/audio');
	await at('#/devices');
	router.stay();
	take();
	await new Promise((done) => setTimeout(done, 50));
	expect([router.current.name, location.hash]).toEqual(['devices', '#/devices']);
	forget();
});

test('it asks when LedFx refused the save', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { refuse, forget } = beginSave();
	goTo({ name: 'audio' });
	await at('#/audio');
	await at('#/devices');
	refuse();
	await asks();
	expect(router.current.name).toBe('devices');
	router.stay();
	forget();
});

test('it goes on from the page that the save opened, which Back leads to', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { take, forget } = beginSave();
	const arrives = new Promise((done) => window.addEventListener('popstate', done, { once: true }));
	goTo({ name: 'audio' });
	await arrives;
	goTo({ name: 'log' }, { replace: true }); // before the step is taken back
	take();
	await shows('audio');
	history.back();
	await shows('log');
	forget();
});

test('it also waits for a save that another form begins meanwhile', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const first = beginSave();
	const second = beginSave();
	let begun = false;
	second.forget();
	const forget = watchUnsaved(
		() => second.isUnsaved(),
		() => (begun ? second.saving : undefined)
	);
	goTo({ name: 'audio' });
	await at('#/audio');
	await at('#/devices');
	begun = true;
	first.take();
	await new Promise((done) => setTimeout(done, 50));
	expect([router.current.name, router.leaving]).toEqual(['devices', undefined]);
	second.take();
	await shows('audio');
	first.forget();
	forget();
});

test('of two steps during a save the last one counts', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { take, forget } = beginSave();
	for (const name of ['audio', 'scenes'] as const) {
		goTo({ name });
		await at(`#/${name}`);
		await at('#/devices');
	}
	take();
	await shows('scenes');
	forget();
});

test('it asks after a while when LedFx doesn’t answer, and still goes on by itself', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const { take, forget } = beginSave();
	goTo({ name: 'audio' });
	await at('#/audio');
	await at('#/devices');
	await vi.waitFor(() => expect(router.leaving).toBe(1), { timeout: 7000 });
	take();
	await shows('audio');
	expect(router.leaving).toBeUndefined();
	forget();
}, 10_000);

test('a link to the page one is on changes nothing about the way back', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	goTo({ name: 'settings' });
	await shows('settings');
	const forget = watchUnsaved(() => true);
	history.replaceState(null, ''); // what such a link does in Firefox, and no event comes

	for (const answer of [router.stay, router.leave]) {
		history.back();
		await asks();
		expect(router.leaving).toBe(-1);
		await at('#/settings');
		answer.call(router);
	}
	await shows('devices');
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

test('what takes a while opens its page only for who is still there', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const from = router.current;
	goTo({ name: 'audio' });
	await shows('audio');
	goTo({ name: 'log' }, { replace: true, from });
	goTo({ name: 'log' }, { from });
	expect([router.current.name, location.hash]).toEqual(['audio', '#/audio']);

	history.back(); // to the same page, but no longer for that
	await shows('devices');
	goTo({ name: 'log' }, { replace: true, from });
	expect(router.current.name).toBe('devices');

	goTo({ name: 'log' }, { replace: true, from: router.current });
	expect(router.current.name).toBe('log');

	// An address of the classic page is no exception.
	expect(parseRoute('#/home')).not.toBe(parseRoute('#/home'));
});

test('Back closes the dialog on top, and only then leaves the page', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	goTo({ name: 'settings' });
	await shows('settings');
	const closed: string[] = [];
	const forget = watchUnsaved(() => true);
	for (const name of ['below', 'on top']) {
		const close = watchDialog(() => {
			closed.push(name);
			close();
		});
	}
	const entries = history.length;

	for (const expected of [['on top'], ['on top', 'below']]) {
		history.back();
		await vi.waitFor(() => expect(closed).toEqual(expected));
		await at('#/settings');
		expect(router.leaving).toBeUndefined();
		expect(history.length).toBe(entries);
	}
	history.back();
	await asks();
	router.leave();
	await shows('devices');
	forget();
});

test('it closes also when the step leads to this very page', async () => {
	for (const name of ['settings', 'devices', 'settings'] as const) {
		goTo({ name });
		await shows(name);
	}
	const { place } = history.state;
	const close = vi.fn(() => forget());
	const forget = watchDialog(close);
	history.go(-2);
	await vi.waitFor(() => expect(close).toHaveBeenCalled());
	await vi.waitFor(() => expect(history.state.place).toBe(place));
	history.back();
	await shows('devices');
});

test('a link to the very page does nothing, unless it opens elsewhere', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const link = document.body.appendChild(document.createElement('a'));
	const follows = (init: MouseEventInit = {}) =>
		link.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...init }));
	link.href = '#/devices';
	expect(follows()).toBe(false);
	expect(follows({ ctrlKey: true })).toBe(true);
	link.href = '#/audio';
	expect(follows()).toBe(true);
	await shows('audio');
	link.remove();
});

test('a link in a dialog is followed', async () => {
	goTo({ name: 'devices' });
	await shows('devices');
	const close = vi.fn();
	const forget = watchDialog(close);
	goTo({ name: 'audio' });
	await shows('audio');
	expect(close).not.toHaveBeenCalled();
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

test('a page that the browser brings back asks again', async () => {
	const closes = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
	goTo({ name: 'devices' });
	await shows('devices');
	const forget = watchUnsaved(() => true);
	location.hash = '#/visualiser'; // Only the classic page has it.
	await asks();
	await at('#/devices');
	router.leave();
	await at('#/visualiser');
	expect(closes()).toBe(true);

	window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
	expect(closes()).toBe(false);
	forget();
});
