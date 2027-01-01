import { beforeEach, expect, test, vi } from 'vitest';
import { api } from '$lib/api/client';
import { ApiError } from '$lib/api/errors';
import type { Notice } from '$lib/api/notices';
import type { Device, System, Virtual } from '$lib/api/types';
import { readLights, type Lights } from './lights';

/** What LedFx has. Its answers are copies, as those over REST are. */
let there: { virtuals: Virtual[]; devices: Device[]; system: System };
const only = <Item extends { id: string }>(items: Item[], id: string): Item => {
	const item = items.find((each) => each.id === id);
	if (!item) throw new ApiError(404, 'No such thing.');
	return structuredClone(item);
};
vi.mock('$lib/api/client', () => ({
	api: {
		virtuals: vi.fn(async () => structuredClone(there.virtuals)),
		virtual: vi.fn(async (id: string) => only(there.virtuals, id)),
		devices: vi.fn(async () => structuredClone(there.devices)),
		device: vi.fn(async (id: string) => only(there.devices, id)),
		system: vi.fn(async () => structuredClone(there.system))
	}
}));

const LETTERS = [...'abcdef'];
const notice = (
	resource: Notice['resource'],
	id: string | null,
	change: Notice['change'] = 'changed'
): Notice => ({ resource, id, change });
/** Which requests there were, as "virtual vrt_a". */
const asked = () =>
	Object.entries(api).flatMap(([name, call]) =>
		vi
			.mocked(call as (...args: unknown[]) => unknown)
			.mock.calls.map(([id]) => (typeof id === 'string' ? `${name} ${id}` : name))
	);
const EVERYTHING = ['virtuals', 'devices', 'system'];

let known: Lights;
beforeEach(async () => {
	there = {
		virtuals: LETTERS.map((letter) => ({
			id: `vrt_${letter}`,
			name: letter,
			effect: { type: 'rainbow', config: {} }
		})) as unknown as Virtual[],
		devices: LETTERS.map((letter) => ({
			id: `dev_${letter}`,
			name: letter
		})) as unknown as Device[],
		system: { lights_off: false } as System
	};
	known = await readLights({ virtuals: [], devices: [], system: undefined }, null);
	vi.clearAllMocks();
});

test('without notices everything is read', async () => {
	expect(await readLights(known, null)).toEqual(there);
	expect(asked()).toEqual(EVERYTHING);
});

test('only the light that changed is read, and the others stay the same objects', async () => {
	there.virtuals[1]!.name = 'New name';
	const now = await readLights(known, [notice('virtual', 'vrt_b'), notice('virtual', 'vrt_b')]);
	expect(asked()).toEqual(['virtual vrt_b']);
	expect(now).toEqual(there);
	expect(now.virtuals[0]).toBe(known.virtuals[0]);
	expect(now.devices).toBe(known.devices);
});

test('a device and LedFx itself are read by themselves', async () => {
	there.devices[2]!.online = true;
	there.system.lights_off = true;
	const now = await readLights(known, [notice('device', 'dev_c'), notice('system', null)]);
	expect(asked()).toEqual(['device dev_c', 'system']);
	expect(now).toEqual(there);
	expect(now.virtuals).toBe(known.virtuals);
});

test('of many lights the list is read, and no device', async () => {
	for (const light of there.virtuals) light.active = true;
	const now = await readLights(
		known,
		there.virtuals.map(({ id }) => notice('virtual', id))
	);
	expect(asked()).toEqual(['virtuals']);
	expect(now).toEqual(there);
});

test('a preset that changed is read with the lights that run its effect, also as a part', async () => {
	there.virtuals[0]!.effect = { type: 'bars', config: {} };
	there.virtuals[1]!.effect = {
		type: 'blender',
		config: {},
		parts: { mask: { type: 'bars', config: {} }, background: null }
	};
	there.virtuals[2]!.effect = null;
	known = await readLights(known, null);
	vi.clearAllMocks();
	await readLights(known, [notice('preset', 'bars')]);
	expect(asked()).toEqual(['virtual vrt_a', 'virtual vrt_b']);
});

test.each([
	['a light that is not known yet', notice('virtual', 'vrt_new')],
	['a device that is not known yet', notice('device', 'dev_new')],
	['a light that was removed', notice('virtual', 'vrt_a', 'removed')],
	['any light', notice('virtual', null)]
])('everything is read after a notice about %s', async (_, about) => {
	await readLights(known, [notice('virtual', 'vrt_b'), about]);
	expect(asked()).toEqual(EVERYTHING);
});

test('a light that is gone by the time it is read is no error', async () => {
	there.virtuals.shift();
	there.devices.shift();
	expect(await readLights(known, [notice('virtual', 'vrt_a')])).toEqual(there);
});

test('another refusal is one', async () => {
	vi.mocked(api.virtual).mockRejectedValueOnce(new ApiError(500, 'It broke.'));
	await expect(readLights(known, [notice('virtual', 'vrt_a')])).rejects.toThrow('It broke.');
});
