import { expect, test } from 'vitest';
import type { Effect, Virtual } from './api/types';
import type { Field } from './schema/fields';
import { lightShownBy, ownParts, partFrom, partOf } from './parts';

const source = { key: 'source', label: 'Light', kind: 'reference', source: 'virtuals' } as Field;
const speed = { key: 'speed', label: 'Speed', kind: 'number' } as Field;
const MASK = { key: 'mask', label: 'Mask', help: 'It decides.' };

/** "mix" runs its mask itself, "copy" shows another light. */
function ledfx(virtuals: Virtual[], realOnes: string[] = []) {
	return {
		virtuals,
		devicesOf: ({ id }: Virtual) => [{ type: realOnes.includes(id) ? 'wled' : 'dummy' }],
		effectFields: (type: string) => (type === 'copy' ? [speed, source] : [speed]),
		effectType: (type: string) => ({ parts: type === 'mix' ? [MASK] : [] })
	} as unknown as Parameters<typeof partOf>[0];
}
const light = (id: string, effect: Effect | null = null) =>
	({ id, name: id, effect }) as unknown as Virtual;
const copy = (id: unknown): Effect => ({ type: 'copy', config: { source: id, speed: 'clouds' } });
const mix = (mask: Effect | null): Effect => ({ type: 'mix', config: {}, parts: { mask } });
const fire: Effect = { type: 'fire', config: {} };
const clouds = light('clouds', fire);

test('a part is the light that a setting names, and nothing else', () => {
	const wall = light('wall', copy('clouds'));
	const all = ledfx([wall, clouds]);
	expect(partOf(all, wall, 'source')).toEqual({
		key: 'source',
		label: 'Light',
		isOwn: false,
		light: clouds,
		place: { light: 'clouds' },
		effect: fire,
		hasLeds: false,
		alsoIn: []
	});
	expect(partOf(all, wall, 'speed')).toBeUndefined();
	expect(partOf(all, clouds, 'source')).toBeUndefined();
	for (const id of ['', 'gone', 'wall', undefined]) {
		expect(partFrom(all, wall, source, id)).toBeUndefined(); // chosen, and not saved yet
	}
});

test('a part is what the effect runs itself, also while it has none', () => {
	const wall = light('wall', mix(fire));
	const all = ledfx([wall]);
	const own = { ...MASK, isOwn: true, light: wall, place: { light: 'wall', part: 'mask' } };
	expect(ownParts(all, wall)).toMatchObject([{ ...own, effect: fire }]);
	expect(partOf(all, wall, 'mask')).toMatchObject({ ...own, effect: fire });
	expect(partOf(all, light('wall', mix(null)), 'mask')).toMatchObject({ effect: null });
	expect(ownParts(all, clouds)).toEqual([]);
	expect(ownParts(all, light('dark'))).toEqual([]);
});

test('it says where else a change of it shows, also inside another effect', () => {
	const wall = light('wall', copy('clouds'));
	const others = [light('stage', mix(copy('clouds'))), light('desk', mix(copy('wall')))];
	const part = partOf(ledfx([wall, clouds, ...others], ['clouds']), wall, 'source');
	expect(part).toMatchObject({ hasLeds: true, alsoIn: ['stage'] });
});

test('an effect that shows a light says which', () => {
	const all = ledfx([clouds]);
	expect(lightShownBy(all, copy('clouds'))).toBe(clouds);
	expect(lightShownBy(all, copy(''))).toBeNull();
	expect(lightShownBy(all, copy('gone'))).toBeNull();
	expect(lightShownBy(all, fire)).toBeUndefined();
});
