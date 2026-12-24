import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { IntegrationId, SceneId } from '../types';
import { addSongMoment, getSongMoments } from './song-moments';

vi.mock('../http', async (load) => ({
	...(await load<typeof import('../http')>()),
	v2: { GET: vi.fn(), POST: vi.fn() },
	answer: (value: unknown) => value
}));

const id = 'itg_1' as IntegrationId;
const scene = 'scn_1' as SceneId;
beforeEach(() => {
	for (const call of [v2.GET, v2.POST]) vi.mocked(call).mockReset();
});

test('lists them by song, and in a song from its start', async () => {
	const at = (id: string, song_name: string, position_ms: number | null) => ({
		id,
		scene_id: scene,
		song_id: 'a',
		song_name,
		position_ms
	});
	const stored = [at('1', 'B', 5), at('2', 'A', 70.5), at('3', 'A', 9), at('4', 'C', null)];
	vi.mocked(v2.GET).mockResolvedValueOnce(stored as never);
	const moments = await getSongMoments(id);
	expect(moments.map((moment) => moment.id)).toEqual(['3', '2', '1', '4']);
	expect(moments[1]).toEqual({ id: '2', scene, song: 'A', position: 70.5 });
	expect(moments[3]!.position).toBeUndefined();
});

test('keeps a moment to the millisecond', async () => {
	await addSongMoment(id, { scene, songId: 'a', song: 'A - B', position: 1234.56 });
	expect(vi.mocked(v2.POST).mock.calls[0]?.[1]).toMatchObject({
		body: { scene_id: scene, song_id: 'a', song_name: 'A - B', position_ms: 1235 }
	});
});
