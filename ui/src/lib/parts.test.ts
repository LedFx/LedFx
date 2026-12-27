import { expect, test, vi } from 'vitest';
import type { Virtual } from './api/types';
import type { Field } from './schema/fields';
import { makePart, partOf } from './parts';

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

/** A light of 64 LEDs in 8 rows that needs a mask, beside others. */
async function make(...others: Virtual[]) {
	const of = {
		...light('wall', {}),
		name: 'Wall',
		pixel_count: 64,
		config: { rows: 8 }
	} as Virtual;
	const api = {
		addDevice: vi.fn(async () => ({ id: 'device', light: 'made' })),
		updateDevice: vi.fn(async () => {}),
		updateVirtual: vi.fn(async () => [])
	};
	const virtuals = [of, ...others];
	const namesOfLights = virtuals.map(({ name }) => name);
	const all = { ...ledfx(virtuals), api, namesOfLights } as unknown as Parameters<
		typeof makePart
	>[0];
	const id = await makePart(all, of, { ...mask, madeForItIcon: 'an-icon' });
	expect(api.updateVirtual).toHaveBeenCalledWith(id, { config: { rows: 8 } });
	return { id, ...api };
}
const helper = (id: string, name: string) =>
	({ ...light(id), name, device_id: `of-${id}`, blender_helper: true }) as Virtual;

test('a light that is made for a part is as large, and has a name that LedFx knows', async () => {
	const { id, addDevice } = await make();
	expect(id).toBe('made');
	const config = { name: 'Wall-mask', icon_name: 'an-icon', pixel_count: 64 };
	expect(addDevice).toHaveBeenCalledWith('dummy', config);
});

test('one that was left behind is used again, in the right size', async () => {
	const { id, addDevice, updateDevice } = await make(helper('old', 'Wall-mask'));
	expect(id).toBe('old');
	expect(addDevice).not.toHaveBeenCalled();
	expect(updateDevice).toHaveBeenCalledWith('of-old', { pixel_count: 64 });
});

test('one that another light still shows stays as it is', async () => {
	const stage = light('stage', { mask: 'old' });
	const { id, addDevice } = await make(helper('old', 'Wall-mask'), stage);
	expect(id).toBe('made');
	expect(addDevice).toHaveBeenCalledWith('dummy', expect.objectContaining({ name: 'Wall 2-mask' }));
});
