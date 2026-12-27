import { expect, test } from 'vitest';
import type { Virtual } from './api/types';
import type { Field } from './schema/fields';
import { partOf } from './parts';

const mask = { key: 'mask', label: 'Mask', kind: 'reference', source: 'virtuals' } as Field;
const speed = { key: 'speed', label: 'Speed', kind: 'number' } as Field;
const light = (id: string, config?: object) =>
	({ id, name: id, effect: config ? { type: 'mix', config } : null }) as unknown as Virtual;

function ledfx(virtuals: Virtual[], realOnes: string[] = []) {
	return {
		virtuals,
		virtual: (id: string) => virtuals.find((each) => each.id === id),
		devicesOf: ({ id }: Virtual) => [{ type: realOnes.includes(id) ? 'wled' : 'dummy' }],
		effectFields: () => [mask, speed]
	} as unknown as Parameters<typeof partOf>[0];
}
const wall = light('wall', { mask: 'clouds', speed: 'clouds' });
const clouds = light('clouds');

test('a part is the light that a setting names, and nothing else', () => {
	const all = ledfx([wall, clouds]);
	expect(partOf(all, wall, mask)).toEqual({
		key: 'mask',
		label: 'Mask',
		light: clouds,
		hasLeds: false,
		alsoIn: []
	});
	expect(partOf(all, wall, speed)).toBeUndefined();
	for (const id of ['', 'gone', 'wall', undefined]) {
		expect(partOf(all, light('wall', { mask: id }), mask)).toBeUndefined();
	}
	expect(partOf(all, wall, mask, 'gone')).toBeUndefined(); // chosen, and not saved yet
});

test('it says where else a change of it shows', () => {
	const others = [light('stage', { mask: 'clouds' }), light('desk', { mask: 'wall' })];
	const part = partOf(ledfx([wall, clouds, ...others], ['clouds']), wall, mask);
	expect(part).toMatchObject({ hasLeds: true, alsoIn: ['stage'] });
});
