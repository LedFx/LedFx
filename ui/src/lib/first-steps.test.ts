import { expect, test } from 'vitest';
import { firstSteps } from './first-steps';
import type { LedFx } from './state/ledfx.svelte';

const nothing = { virtuals: [], devices: [], scenes: [], audio: { inputs: [] } };
const light = { id: 'vrt_1', effect: null };
const done = (has: object) =>
	firstSteps({ ...nothing, ...has } as unknown as LedFx).map(({ isDone }) => isDone);

test('each step is done by what LedFx has', () => {
	expect(done({})).toEqual([false, false, false, false]);
	expect(done({ devices: [{}], virtuals: [light] })).toEqual([true, false, false, false]);
	expect(done({ audio: { inputs: [{}], chosen: {} } })).toEqual([false, true, false, false]);
	expect(done({ virtuals: [{ ...light, effect: {} }] })).toEqual([false, false, true, false]);
	expect(done({ scenes: [{}] })).toEqual([false, false, false, true]);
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

test('an input that LedFx can’t listen to is not chosen yet', () => {
	expect(done({ audio: { inputs: [{}], chosen: {}, state: 'failed' } })[1]).toBe(false);
});
