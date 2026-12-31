import { expect, test } from 'vitest';
import { firstSteps } from './first-steps';
import type { LedFx } from './state/ledfx.svelte';
import { firstNames } from './text';
import { m } from '$lib/paraglide/messages.js';

const nothing = { offers: [], virtuals: [], devices: [], scenes: [], audio: { inputs: [] } };
const light = { id: 'vrt_1', effect: null };
const done = (has: object) =>
	firstSteps({ ...nothing, ...has } as unknown as LedFx).map(({ isDone }) => isDone);

test('each step is done by what LedFx has', () => {
	expect(done({})).toEqual([false, false, false, false]);
	expect(done({ devices: [{ type: 'wled' }], virtuals: [light] })).toEqual([
		true,
		false,
		false,
		false
	]);
	expect(done({ audio: { inputs: [{}], chosen: { available: true } } })).toEqual([
		false,
		true,
		false,
		false
	]);
	expect(done({ virtuals: [{ ...light, effect: {} }] })).toEqual([false, false, true, false]);
	expect(done({ scenes: [{}] })).toEqual([false, false, false, true]);
});

test('the first step names what LedFx found', () => {
	const about = (...names: string[]) =>
		firstSteps({ ...nothing, offers: names.map((name) => ({ name })) } as unknown as LedFx)[0]!
			.about;
	expect(about('Shelf')).toContain('Shelf');
	expect(about('Shelf', 'Desk', 'Bulb', 'Wall')).toBe(
		m.first_steps_device_found({ names: firstNames(['Shelf', 'Desk', 'Bulb', 'Wall'], 2) })
	);
	expect(about()).toBe(m.first_steps_device_about());
});

test('a light on the screen is no LEDs yet, and enough to go on', () => {
	const has = { devices: [{ type: 'dummy' }], virtuals: [light] };
	const steps = firstSteps({ ...nothing, ...has } as unknown as LedFx);
	expect(steps[0]).toMatchObject({ isDone: false, canWait: true });
	expect(steps[2]!.isReady).toBe(true);
});

test('without a light, the effect needs a new one first', () => {
	const next = (has: object) => firstSteps({ ...nothing, ...has } as unknown as LedFx)[2]!.to;
	expect(next({ devices: [{}] })).toBe('new light');
	expect(next({ devices: [{}], virtuals: [light] })).toEqual({ name: 'light', id: 'vrt_1' });
});

test('without a sound input, the effect and the scene can still be done', () => {
	const steps = (has: object) => firstSteps({ ...nothing, ...has } as unknown as LedFx);
	const ready = (has: object) => steps(has).map(({ isReady }) => isReady);
	expect(ready({})).toEqual([true, true, false, false]);
	expect(ready({ devices: [{}], virtuals: [light] })).toEqual([true, true, true, false]);
	expect(ready({ devices: [{}], virtuals: [{ ...light, effect: {} }] })[3]).toBe(true);
	expect(steps({})[1]!.canWait).toBe(true);
	expect(steps({ audio: { inputs: [{}] } })[1]!.canWait).toBe(false);
});

test('an input that is gone, or that LedFx can’t listen to, is not chosen yet', () => {
	const isDone = (chosen: object, state = 'idle') =>
		done({ audio: { inputs: [{}], chosen, state } })[1];
	expect(isDone({ available: true })).toBe(true);
	expect(isDone({ available: false })).toBe(false);
	expect(isDone({ available: true }, 'failed')).toBe(false);
});
