import { expect, test } from 'vitest';
import type { QlcEvent } from './api/types';
import { happenings, isSame, labelOf } from './happenings';
import { m } from '$lib/paraglide/messages.js';

const events = [
	{
		type: 'effect_set',
		name: 'Effect set',
		filters: [{ name: 'effect_type', choices: [{ value: 'rainbow', label: 'Rainbow' }] }]
	},
	{ type: 'effect_cleared', name: 'Effect cleared', filters: [] },
	{
		type: 'scene_activated',
		name: 'Scene activated',
		filters: [
			{
				name: 'scene_id',
				choices: [
					{ value: 'scn_2', label: 'Party' },
					{ value: 'scn_1', label: 'Evening' }
				]
			}
		]
	}
] satisfies QlcEvent[];
const all = happenings(events);

test('scenes come first, by name, in our words', () => {
	expect(all.map(({ label }) => label)).toEqual([
		m.happenings_scene_starts({ name: 'Evening' }),
		m.happenings_scene_starts({ name: 'Party' }),
		m.happenings_effect_cleared(),
		m.happenings_effect_starts({ name: 'Rainbow' })
	]);
});

test('the filter is the one that LedFx names, with its value', () => {
	expect(all.at(-1)!.when).toEqual({ event: 'effect_set', filter: { effect_type: 'rainbow' } });
});

test.each([
	[
		{ event: 'effect_set', filter: { effect_type: 'rainbow' } },
		m.happenings_effect_starts({ name: 'Rainbow' })
	],
	[
		{ event: 'effect_set', filter: { effect_name: 'Real Strobe' } },
		m.happenings_effect_unknown({ name: 'Real Strobe' })
	],
	// A type is an id, which says nothing to people.
	[{ event: 'effect_set', filter: { effect_type: 'old_effect' } }, m.happenings_gone()],
	[{ event: 'scene_activated', filter: { scene_id: 'scn_9' } }, m.happenings_gone()]
])('a link for %o is called "%s"', (when, label) => {
	expect(labelOf(all, when)).toBe(label);
});

test('an event that this UI has never heard of is offered in the words of LedFx', () => {
	const added = happenings([
		{ type: 'sound_stopped', name: 'Sound stopped', filters: [] },
		{
			type: 'light_on',
			name: 'Light on',
			filters: [{ name: 'virtual_id', choices: [{ value: 'vrt_x', label: 'Shelf' }] }]
		}
	] as never);
	expect(added.map(({ label }) => label)).toEqual([
		'Sound stopped',
		m.happenings_choice({ event: 'Light on', choice: 'Shelf' })
	]);
});

test('a scene is told apart by its id, and never by its name', () => {
	const [evening, party, cleared] = all.map(({ when }) => when);
	expect(evening!.filter).toEqual({ scene_id: 'scn_1' });
	expect(isSame(evening!, { event: 'scene_activated', filter: { scene_id: 'scn_1' } })).toBe(true);
	expect(isSame(evening!, party!)).toBe(false);
	expect(isSame(evening!, cleared!)).toBe(false);
	expect(isSame({ event: 'scene_activated', filter: {} }, evening!)).toBe(false);
});
