import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { SceneId } from '../types';
import { addSongMoment, getSongMoments } from './song-moments';

vi.mock('../http', async (load) => ({
	...(await load<typeof import('../http')>()),
	v2: { GET: vi.fn(), POST: vi.fn() },
	answer: (value: unknown) => value
}));

const scene = 'scn_1' as SceneId;
beforeEach(() => {
	for (const call of [v2.GET, v2.POST]) vi.mocked(call).mockReset();
});

test('lists them by song, and in a song from its start', async () => {
	const at = (id: string, title: string, artist: string, position_ms: number) => ({
		id,
		scene_id: scene,
		title,
		artist,
		song_id: null,
		duration_ms: null,
		position_ms
	});
	const stored = [at('1', 'B', '', 5), at('2', 'A', 'Band', 70.5), at('3', 'A', 'Band', 9)];
	vi.mocked(v2.GET).mockResolvedValueOnce(stored as never);
	const moments = await getSongMoments();
	expect(moments.map((moment) => moment.id)).toEqual(['3', '2', '1']);
	expect(moments[1]).toEqual({ id: '2', scene, song: 'A - Band', position: 70.5 });
	expect(moments[2]!.song).toBe('B');
});

test('keeps a moment to the millisecond, with what tells the song from others', async () => {
	const song = { title: 'A', artist: 'B', duration: 200_000.4, spotifyId: 'a' };
	await addSongMoment({ scene, song, position: 1234.56 });
	expect(vi.mocked(v2.POST).mock.calls[0]?.[1]).toEqual({
		body: {
			scene_id: scene,
			title: 'A',
			artist: 'B',
			duration_ms: 200_000,
			song_id: 'a',
			position_ms: 1235
		}
	});
});
