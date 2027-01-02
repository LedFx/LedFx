import { expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { SceneId, VirtualId } from '../types';
import { getLightRemoval, getSceneRemoval } from './removal';

vi.mock('../http');

test('leaves out what is being removed, and counts the DMX links', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce({
		device_ids: [],
		virtual_ids: ['own', 'copy'],
		shortened_virtual_ids: [],
		changed_virtual_ids: [],
		scene_ids: ['calm'],
		pad_set_ids: [],
		now_playing: ['track_text'],
		dmx_mappings: [{ integration_id: 'desk', entry_ids: ['a', 'b'] }],
		control_mapping_ids: ['x']
	} as never);
	await expect(getLightRemoval('own' as VirtualId)).resolves.toMatchObject({
		lights: ['copy'],
		scenes: ['calm'],
		nowPlaying: ['track_text'],
		dmxLinks: 2,
		hasControls: true
	});
});

test('counts what starts at a scene, and says which integrations have it', async () => {
	vi.mocked(v2.GET).mockResolvedValueOnce({
		playlist_ids: ['encore'],
		shortened_playlist_ids: [],
		song_moment_ids: ['x', 'y'],
		control_mapping_ids: ['z'],
		integrations: [{ integration_id: 'desk', entry_ids: ['a', 'b', 'c'] }],
		startup_scene: true,
		startup_playlist: false,
		silence_scene: false
	} as never);
	await expect(getSceneRemoval('calm' as SceneId)).resolves.toMatchObject({
		playlists: ['encore'],
		songMoments: 2,
		hasControls: true,
		triggers: { from: ['desk'], count: 3 },
		isStartup: true,
		isForSilence: false
	});
});
