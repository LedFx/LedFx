import { expect, test } from 'vitest';
import type { LedFx } from './state/ledfx.svelte';
import { startOf, toneOf } from './wled-sound';

/** Two can be chosen at most. */
const withWleds = (...ids: string[]) =>
	({
		integrationType: () => undefined,
		fieldsOf: () => [
			{ key: 'device_ids', kind: 'references', source: 'devices', types: ['wled'], max: 2 }
		],
		devices: [{ id: 'bulb', type: 'lifx' }, ...ids.map((id) => ({ id, type: 'wled' }))]
	}) as unknown as LedFx;

test('starts with the WLEDs that LedFx has, or with all in the network', () => {
	expect(startOf(withWleds('a', 'b'))).toEqual({ send_to: 'chosen', device_ids: ['a', 'b'] });
	expect(startOf(withWleds())).toEqual({});
	expect(startOf(withWleds('a', 'b', 'c'))).toEqual({}); // more than can be chosen
});

test('a WLED that is being set up is no fault', () => {
	const tone = (state: string) => toneOf({ state } as Parameters<typeof toneOf>[0]);
	expect(['ready', 'restarting', 'no_answer'].map(tone)).toEqual(['good', 'neutral', 'bad']);
});
