import { flushSync } from 'svelte';
import { beforeEach, afterEach, describe, expect, test, vi } from 'vitest';
import { api } from '$lib/api/client';
import { ApiError } from '$lib/api/errors';
import type { LiveOptions } from '$lib/api/live';
import type { Notice } from '$lib/api/notices';
import { LedFx } from './ledfx.svelte';

let live: LiveOptions;
let schemaChanged: (type: string | null) => void;
const listeners: Record<string, (notices?: Notice[]) => void> = {};
vi.mock('$lib/api/live', async (original) => ({
	...(await original<object>()),
	Live: class {
		constructor(options: LiveOptions) {
			live = options;
		}
		onChanged = (topic: string, listener: () => void) => (listeners[topic] = listener);
		onPresetsChanged = () => () => {};
		onEffectSchemaChanged = (listener: (type: string | null) => void) => (schemaChanged = listener);
	}
}));
vi.mock('$lib/api/client', () => {
	const schemas = vi.fn(async () => ({
		effectTypes: [{ id: 'rainbow' }],
		deviceTypes: [],
		hubTypes: [],
		integrationTypes: [],
		soundServerTypes: [],
		settings: {},
		nowPlayingEffects: {}
	}));
	const none = vi.fn(async () => null);
	const reads = { schemas, updateReport: none, updates: none, presets: vi.fn(async () => []) };
	const names = ['virtuals', 'devices', 'system', 'scenes', 'playlists', 'player', 'venues'];
	names.push('integrations', 'palette', 'audio', 'soundServers', 'nowPlaying', 'config');
	names.push('savedEffects', 'effectType', 'onNetwork', 'hubs', 'virtual', 'device');
	return {
		api: { ...Object.fromEntries(names.map((name) => [name, vi.fn(async () => [])])), ...reads }
	};
});

const down = new ApiError(500, 'It broke.');
const settle = () => vi.advanceTimersByTimeAsync(0);
let ledfx: LedFx;
const connect = async () => {
	live.onStatus?.('ready');
	live.onReady?.();
	await settle();
};
beforeEach(() => {
	vi.useFakeTimers();
	ledfx = new LedFx();
	for (const read of [api.palette, api.venues, api.presets]) {
		vi.mocked(read)
			.mockReset()
			.mockResolvedValue([] as never);
	}
});
afterEach(() => vi.useRealTimers());

test.each([
	['what the device reports', { rows: 8, columns: 16 }, undefined, { rows: 8, columns: 16 }],
	['one row where nothing is known', { rows: null, columns: null }, undefined, { rows: 1 }],
	[
		'the rows of its light where the device says none',
		{ rows: null, columns: null },
		4,
		{ rows: 4 }
	],
	['the rows somebody set, over what it reports', { rows: 8, columns: 16 }, 4, { rows: 4 }]
])('the shape of a device is %s', (_, reported, set, shape) => {
	ledfx.virtuals = set ? [{ id: 'vrt_a', device_id: 'dev_a', config: { rows: set } } as never] : [];
	const device = { id: 'dev_a', pixels: 128, ...reported } as never;
	expect(ledfx.shapeOf(device)).toEqual({ id: 'dev_a', pixels: 128, ...shape });
});

test('what could not be read at first is read again, and then everything is there', async () => {
	vi.mocked(api.palette).mockRejectedValueOnce(down);
	await connect();
	expect(ledfx.loaded).toBe(false);
	expect(ledfx.error).toBe('It broke.');
	await vi.advanceTimersByTimeAsync(3000);
	expect(ledfx.loaded).toBe(true);
	expect(ledfx.error).toBeUndefined();
	expect(api.venues).toHaveBeenCalledTimes(1); // only what was missing
});

test('something else that can be read does not hide what cannot', async () => {
	await connect();
	vi.mocked(api.palette).mockRejectedValueOnce(down);
	listeners.palette!();
	await settle();
	listeners.venues!();
	await settle();
	expect(ledfx.error).toBe('It broke.');
	listeners.palette!();
	await settle();
	expect(ledfx.error).toBeUndefined();
});

test('without a connection it waits for one', async () => {
	vi.mocked(api.palette).mockRejectedValue(down);
	await connect();
	live.onStatus?.('reconnecting');
	vi.mocked(api.palette).mockClear();
	await vi.advanceTimersByTimeAsync(10_000);
	expect(api.palette).not.toHaveBeenCalled();
});

test('presets that something shows are read again after a reconnect', async () => {
	await connect();
	expect(api.presets).not.toHaveBeenCalled();
	const stop = $effect.root(() => {
		$effect(() => void ledfx.presetsOf('rainbow').list);
	});
	flushSync();
	await settle();
	expect(api.presets).toHaveBeenCalledTimes(1);
	await connect();
	expect(api.presets).toHaveBeenCalledTimes(2);
	stop();
	await settle();
	await connect();
	expect(api.presets).toHaveBeenCalledTimes(2);
});

test('the schema of one effect is read again, and dropped when the effect is gone', async () => {
	await connect();
	vi.mocked(api.schemas).mockClear();
	vi.mocked(api.effectType).mockResolvedValue({ id: 'eff_1', name: 'Mine' } as never);
	schemaChanged('eff_1');
	await settle();
	expect(ledfx.effectName('eff_1')).toBe('Mine');
	expect(api.effectType).toHaveBeenLastCalledWith('eff_1');

	vi.mocked(api.effectType).mockResolvedValue(undefined);
	schemaChanged('eff_1');
	await settle();
	expect(ledfx.effectType('eff_1')).toBeUndefined();
	expect(ledfx.effectType('rainbow')).toBeDefined();
	expect(api.schemas).not.toHaveBeenCalled();
});

test('a schema that could not be read is read again', async () => {
	await connect();
	vi.mocked(api.effectType)
		.mockRejectedValueOnce(down)
		.mockResolvedValue({ id: 'eff_1' } as never);
	schemaChanged('eff_1');
	await vi.advanceTimersByTimeAsync(5000);
	expect(ledfx.effectType('eff_1')).toBeDefined();
	expect(ledfx.error).toBeUndefined();
});

test('a saved effect that no light can run is still called by its name', async () => {
	await connect();
	ledfx.savedEffects = [{ id: 'eff_2', name: 'From a newer LedFx', available: false } as never];
	expect(ledfx.effectName('eff_2')).toBe('From a newer LedFx');
});

describe('of the lights', () => {
	const light = (id: string, name: string) => ({ id, name, effect: null }) as never;
	const changed = (id: string): Notice => ({ resource: 'virtual', id, change: 'changed' });
	beforeEach(async () => {
		vi.mocked(api.virtuals)
			.mockReset()
			.mockResolvedValue([light('vrt_a', 'A'), light('vrt_b', 'B')]);
		vi.mocked(api.virtual).mockReset();
		await connect();
		vi.mocked(api.virtuals).mockClear();
	});

	test('a notice that comes while one is read is not lost', async () => {
		let answer!: (light: never) => void;
		vi.mocked(api.virtual)
			.mockReturnValueOnce(new Promise((done) => (answer = done)))
			.mockResolvedValueOnce(light('vrt_b', 'B2'))
			.mockResolvedValueOnce(light('vrt_a', 'A3'));
		listeners.lights!([changed('vrt_a')]);
		listeners.lights!([changed('vrt_b')]);
		listeners.lights!([changed('vrt_a')]);
		answer(light('vrt_a', 'A2'));
		await settle();
		expect(ledfx.virtuals.map(({ name }) => name)).toEqual(['A3', 'B2']);
		expect(api.virtuals).not.toHaveBeenCalled();
	});

	test('all are read after a reconnect, also those that no notice named', async () => {
		vi.mocked(api.virtuals).mockResolvedValue([light('vrt_c', 'C')]);
		await connect();
		expect(ledfx.virtuals.map(({ name }) => name)).toEqual(['C']);
	});

	test('all are read after one could not be', async () => {
		vi.mocked(api.virtual).mockRejectedValueOnce(down);
		vi.mocked(api.virtuals).mockResolvedValue([light('vrt_a', 'A2'), light('vrt_b', 'B2')]);
		listeners.lights!([changed('vrt_a')]);
		await vi.advanceTimersByTimeAsync(3000);
		expect(ledfx.virtuals.map(({ name }) => name)).toEqual(['A2', 'B2']);
		expect(ledfx.error).toBeUndefined();
	});
});
