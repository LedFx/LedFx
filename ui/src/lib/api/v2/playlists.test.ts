import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../errors';
import { v2 } from '../http';
import type { PlaylistId, SceneId } from '../types';
import { control, getPlayer, getPlaylists, savePlaylist } from './playlists';

vi.mock('../http');

const id = 'ply_1' as PlaylistId;
const scene = 'scn_1' as SceneId;
const at = { params: { path: { playlist_id: id } } };
const stored = {
	id,
	name: 'Friday',
	image: 'my cat.png',
	every_scene: false,
	items: [
		{ scene_id: scene, duration_ms: 90_000 },
		{ scene_id: 'gone', duration_ms: null }
	],
	missing_scene_ids: ['gone'],
	default_duration_ms: 30_000,
	mode: 'shuffle',
	timing: { jitter: { enabled: false, factor_min: 0.5, factor_max: 2 } }
};
const nothing = {
	playlist_id: null,
	paused: false,
	mode: null,
	timing: null,
	scene_ids: [],
	position: null,
	scene_id: null,
	duration_ms: null,
	remaining_ms: null
};

beforeEach(() => {
	for (const call of [v2.GET, v2.POST, v2.PATCH]) vi.mocked(call).mockReset();
});

test('reads a playlist in seconds and percent; times that are off count for nothing', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce([stored] as never);
	await expect(getPlaylists()).resolves.toEqual([
		{
			id,
			name: 'Friday',
			picture: 'my cat.png',
			every: false,
			items: [
				{ scene, seconds: 90 },
				{ scene: 'gone', seconds: null }
			],
			missing: ['gone'],
			seconds: 30,
			shuffle: true,
			shortest: 100,
			longest: 100
		}
	]);
});

test('no picture is empty here, and null in LedFx', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce([{ ...stored, image: null }] as never);
	await expect(getPlaylists()).resolves.toMatchObject([{ picture: '' }]);
	vi.mocked(v2.PATCH).mockResolvedValue(stored as never);
	await savePlaylist({ picture: 'builtin://flame.webp' }, id);
	await savePlaylist({ picture: '' }, id);
	expect(vi.mocked(v2.PATCH).mock.calls.map((call) => call[1])).toEqual(
		['builtin://flame.webp', null].map((image) => ({ ...at, body: { image } }))
	);
});

test('changes only what is given', async () => {
	vi.mocked(v2.PATCH).mockResolvedValue(stored as never);
	await savePlaylist({ name: 'Night' }, id);
	await savePlaylist({ every: true }, id);
	await savePlaylist({ items: [{ scene, seconds: 1.5 }], shuffle: false }, id);
	await savePlaylist({ seconds: 20, shortest: 50, longest: 100 }, id);
	expect(vi.mocked(v2.PATCH).mock.calls.map((call) => call[1])).toEqual(
		[
			{ name: 'Night' },
			{ every_scene: true },
			{ items: [{ scene_id: scene, duration_ms: 1500 }], mode: 'sequence' },
			{
				default_duration_ms: 20_000,
				timing: { jitter: { enabled: true, factor_min: 0.5, factor_max: 1 } }
			}
		].map((body) => ({ ...at, body }))
	);
	expect(v2.GET).not.toHaveBeenCalled();
});

test('makes a new one, and gives its id', async () => {
	vi.mocked(v2.POST).mockResolvedValueOnce(stored as never);
	const items = [{ scene, seconds: null }];
	await expect(savePlaylist({ name: 'Friday', items })).resolves.toBe(id);
	expect(vi.mocked(v2.POST).mock.calls[0]?.[1]).toEqual({
		body: { name: 'Friday', items: [{ scene_id: scene, duration_ms: null }] }
	});
});

test('counts the scene that plays from 1', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce({
		...nothing,
		playlist_id: id,
		scene_id: scene,
		scene_ids: ['a', scene, 'c'],
		position: 1,
		paused: true,
		duration_ms: 30_000,
		remaining_ms: 12_000
	} as never);
	await expect(getPlayer()).resolves.toEqual({
		playlist: id,
		scene,
		place: 2,
		count: 3,
		paused: true,
		progress: { position: 18_000, duration: 30_000, isPlaying: false, readAt: expect.any(Number) }
	});
});

test('has no player when nothing plays', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce(nothing as never);
	await expect(getPlayer()).resolves.toBeNull();
});

test('pauses and goes on by saying which, and skips and stops by asking', async () => {
	for (const action of ['pause', 'resume', 'next', 'stop'] as const) await control(action);
	expect(vi.mocked(v2.PATCH).mock.calls).toEqual(
		[true, false].map((paused) => ['/api/v2/playlist-player', { body: { paused } }])
	);
	expect(vi.mocked(v2.POST).mock.calls.map((call) => call[0])).toEqual([
		'/api/v2/playlist-player/next',
		'/api/v2/playlist-player/stop'
	]);
});

test('a refusal names the settings as this app does', async () => {
	const errors = [
		['default_duration_ms'],
		['items', 0, 'duration_ms'],
		['timing', 'jitter', 'factor_max']
	].map((path) => ({ loc: ['body', ...path], msg: path.join('.'), type: 'validation' }));
	vi.mocked(v2.PATCH).mockRejectedValueOnce(new ApiError(422, 'No', {}, errors));
	await expect(savePlaylist({ seconds: 1 }, id)).rejects.toMatchObject({
		fields: {
			seconds: 'default_duration_ms',
			'items.0': 'items.0.duration_ms',
			longest: 'timing.jitter.factor_max'
		}
	});
});
