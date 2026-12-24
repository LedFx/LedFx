import { describe, expect, it, vi } from 'vitest';
import type { PlaylistId } from '$lib/api/types';
import { togglePlaylist } from './toggle-playlist';

const id = 'pls_1' as PlaylistId;

async function called(player: { playlist: string; paused: boolean } | null) {
	const api = { startPlaylist: vi.fn(), control: vi.fn() };
	await togglePlaylist({ player, api } as never, id);
	return { started: api.startPlaylist.mock.calls, controlled: api.control.mock.calls };
}

describe('togglePlaylist', () => {
	it('starts one that does not play', async () => {
		for (const player of [null, { playlist: 'pls_2', paused: true }]) {
			expect(await called(player)).toEqual({ started: [[id]], controlled: [] });
		}
	});
	it('lets a paused one go on', async () => {
		const played = await called({ playlist: id, paused: true });
		expect(played).toEqual({ started: [], controlled: [['resume']] });
	});
	it('pauses one that plays', async () => {
		const played = await called({ playlist: id, paused: false });
		expect(played).toEqual({ started: [], controlled: [['pause']] });
	});
});
