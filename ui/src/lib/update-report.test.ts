import { expect, test } from 'vitest';
import type { UpdateReport } from '$lib/api/types';
import { findingsOf } from './update-report';

type Removed = UpdateReport['removed'][number];
type Thing = NonNullable<Removed['thing']>;

const NOTHING: UpdateReport = {
	from: 5,
	to: 6,
	created_at: '2026-12-21T10:15:00+10:00',
	backup: null,
	acknowledged: false,
	ids: {
		devices: {},
		virtuals: {},
		scenes: {},
		playlists: {},
		integrations: {},
		pad_sets: {},
		user_presets: {}
	},
	renamed: [],
	removed: [],
	kept: []
};
const NAMES: Record<string, string> = { vrt_1: 'Whole room' };
const SETTINGS = {
	address: { name: 'light-settings', id: 'vrt_1' },
	label: 'Open its settings'
};
const textsOf = (changes: Partial<UpdateReport>) =>
	findingsOf({ ...NOTHING, ...changes }, (id) => NAMES[id]).map(({ text }) => text);

const thing = (kind: Thing['kind'], id: string | null, name: string | null = null): Thing => ({
	kind,
	id,
	name,
	effect_id: null
});
/** An entry. Its reason and path say nothing that the UI could use. */
const entry = (
	code: Removed['code'],
	about: Thing | null,
	missing: Removed['missing'] = null,
	path = 'somewhere.else'
): Removed => ({ code, thing: about, missing, path, reason: 'words of LedFx' });

test('new ids alone are nothing to tell', () => {
	expect(textsOf({ ids: { ...NOTHING.ids, virtuals: { room: 'vrt_1' } } })).toEqual([]);
});

test('says what has another name', () => {
	const renamed = { kind: 'virtual', id: 'vrt_2', from: 'Desk', to: 'Desk (2)' } as const;
	expect(textsOf({ renamed: [renamed] })).toEqual(['The light “Desk” is now called “Desk (2)”.']);
});

test('says what uses something that is not there, and leads to the light', () => {
	const kept = [
		{ ...entry('missing_reference', thing('virtual', 'vrt_1', 'Old name'), 'device'), value: 'x' }
	];
	expect(findingsOf({ ...NOTHING, kept }, (id) => NAMES[id])).toEqual([
		{ text: 'The light “Whole room” uses a device that doesn’t exist.', opens: SETTINGS }
	]);
});

test('says what LedFx took out, with the name it has in the report', () => {
	expect(
		textsOf({
			removed: [entry('missing_reference', thing('pad_set', 'ven_1', 'Stage'), 'virtual')]
		})
	).toEqual(['The set of pads “Stage” used a light that doesn’t exist. LedFx took it out.']);
});

test('says which light has empty pixels now, and leads to it', () => {
	const removed = [entry('became_gap', thing('virtual', 'vrt_1'))];
	expect(findingsOf({ ...NOTHING, removed }, (id) => NAMES[id])).toEqual([
		{
			text: 'The light “Whole room” has gaps that LedFx had mistaken for a device. They are empty now.',
			opens: SETTINGS
		}
	]);
});

test('has words for each code that it knows', () => {
	expect(
		textsOf({
			removed: [
				entry('gap_device', thing('device', null)),
				entry('second_own_virtual', thing('virtual', 'vrt_9', 'Desk'))
			],
			kept: [
				{ ...entry('equal_gradient', thing('gradient', 'grd_2', 'Sea')), value: 'Ocean' },
				entry('too_many_segments', thing('device', 'dev_1', 'Govee'))
			]
		})
	).toEqual([
		'The gradient “Sea” is the same as “Ocean”. Lights use that one now.',
		// Only LedFx knows the numbers.
		'The device “Govee”: words of LedFx.',
		'A device was only used for gaps, so LedFx removed it.',
		'The light “Desk” is no longer its device’s own light: another one is.'
	]);
});

test('says that lights go dark now, and how to let another program have them', () => {
	const removed = [entry('dark_when_a_light_stops', null, null, 'flush_on_deactivate')];
	const [text] = textsOf({ removed });
	expect(text).toMatch(/^A light that stops goes black now/);
	expect(text).toContain('“Send to the lights” off');
	expect(text).toContain('under Advanced');
});

test('says which Blenders changed, once that lights went, and why one stays', () => {
	const kept = [
		{
			...entry('light_of_a_blender_stays', thing('virtual', 'vrt_1')),
			reason: 'It stays, as it follows the song that plays',
			value: null
		}
	];
	const removed = [
		entry('unused_light_of_a_blender', thing('virtual', null)),
		entry('unused_light_of_a_blender', thing('virtual', null)),
		entry('blender_took_in_its_lights', thing('virtual', 'vrt_2', 'Wall')),
		entry('blender_took_in_its_lights', thing('user_preset', 'pst_1', 'Party')),
		entry('blender_can_light_up_again', thing('virtual', 'vrt_3', 'Shelf'))
	];
	const itself =
		'has a Blender that used lights without LEDs. Their effects are now part of it, so it may look a little different.';
	expect(findingsOf({ ...NOTHING, kept, removed }, (id) => NAMES[id])).toEqual([
		{
			text: 'The light “Whole room”: It stays, as it follows the song that plays.',
			opens: SETTINGS
		},
		{ text: 'LedFx removed lights without LEDs that old Blenders had left behind.' },
		{ text: `The light “Wall” ${itself}` },
		{ text: `The preset “Party” ${itself}` },
		{
			text: 'The light “Shelf” has a Blender that could stay dark because a light without LEDs was switched off. It has taken over that light’s effect, so it can light up again, though it may look a little different.'
		}
	]);
});

test('says once that scenes start at moments of songs again, and leads to those', () => {
	const kept = ['scn_1', 'scn_2'].map((id) => ({
		...entry('song_moments_start_again', thing('scene', id, id)),
		value: null
	}));
	expect(findingsOf({ ...NOTHING, kept }, () => undefined)).toEqual([
		{
			text: 'Scenes you chose for moments in songs can start again, whatever is playing the song.',
			opens: { address: { name: 'now-playing' }, label: 'See these moments' }
		}
	]);
});

test('gives the reason for a code that it does not know', () => {
	expect(textsOf({ removed: [entry('newer_code' as Removed['code'], null)] })).toEqual([
		'Something in your setup: words of LedFx.'
	]);
});

test('says the same thing once, and names a setting of LedFx itself', () => {
	const gone = (path: string, about: Thing | null, missing: Removed['missing']) =>
		entry('missing_reference', about, missing, path);
	expect(
		textsOf({
			removed: [
				gone('scenes.a.virtuals.b', thing('scene', 'scn_1', 'Film night'), 'virtual'),
				gone('scenes.a.virtuals.c', thing('scene', 'scn_1', 'Film night'), 'virtual'),
				gone('playlists.evening.items[1]', thing('playlist', null), 'scene'),
				gone('startup_scene_id', null, 'scene'),
				gone('user_presets.bars.x', thing('user_preset', null), 'user_preset')
			]
		})
	).toEqual([
		'The scene “Film night” used a light that doesn’t exist. LedFx took it out.',
		'A playlist used a scene that doesn’t exist. LedFx took it out.',
		'The startup scene used a scene that doesn’t exist. LedFx took it out.',
		'A preset used a preset that doesn’t exist. LedFx took it out.'
	]);
});
