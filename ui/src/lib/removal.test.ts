import { expect, test } from 'vitest';
import type { Removal, SceneRemoval } from './api/types';
import { removalSentences, sceneRemovalSentences } from './removal';
import { firstNames } from './text';
import { m } from '$lib/paraglide/messages.js';

const nameOf = (id: string) => id.toUpperCase();

const nothing = {
	devices: [],
	lights: [],
	shorter: [],
	changed: [],
	scenes: [],
	venues: [],
	nowPlaying: [],
	dmxLinks: 0,
	hasControls: false,
	integrations: []
} as Removal;

test('says nothing when nothing else is touched', () => {
	expect(removalSentences(nothing, nameOf)).toEqual([]);
});

test('names what goes and what changes, one line for each', () => {
	const removal = {
		devices: ['desk'],
		lights: ['desk', 'shelf'],
		shorter: ['room'],
		changed: ['wall'],
		scenes: ['calm'],
		venues: ['hall'],
		nowPlaying: ['gradient', 'album_art'],
		dmxLinks: 2,
		hasControls: true,
		integrations: ['wled']
	} as unknown as Removal;
	expect(removalSentences(removal, nameOf)).toEqual([
		m.removal_removed({ count: 2, names: firstNames(['DESK', 'SHELF'], 3) }),
		m.removal_shorter({ count: 1, names: firstNames(['ROOM'], 3) }),
		m.removal_changed({ count: 1, names: firstNames(['WALL'], 3) }),
		m.removal_scenes({ count: 1, names: firstNames(['CALM'], 3) }),
		m.removal_venues({ count: 1, names: firstNames(['HALL'], 3) }),
		m.removal_now_playing_gradient(),
		m.removal_now_playing_artwork(),
		m.removal_dmx_links({ count: 2 }),
		m.removal_controls_light(),
		m.removal_integrations({ count: 1, names: firstNames(['WLED'], 3) })
	]);
});

test("a device's own light isn't named, as it usually has the device's name", () => {
	const lights = ['shelf', 'room'] as unknown as Removal['lights'];
	expect(removalSentences({ ...nothing, lights }, nameOf, (id) => id === lights[0])).toEqual([
		m.removal_own_light(),
		m.removal_removed({ count: 1, names: firstNames(['ROOM'], 3) })
	]);
});

test('names three, and counts the rest', () => {
	const scenes = ['a', 'b', 'c', 'd', 'e'] as unknown as Removal['scenes'];
	expect(removalSentences({ ...nothing, scenes }, nameOf)).toEqual([
		m.removal_scenes({ count: 5, names: firstNames(['A', 'B', 'C', 'D', 'E'], 3) })
	]);
});

test('says what a scene takes with it', () => {
	const removal = {
		playlists: ['encore'],
		shorter: ['friday', 'night'],
		songMoments: 2,
		hasControls: true,
		triggers: { from: ['desk'], count: 3 },
		isStartup: true,
		isStartupPlaylist: true,
		isForSilence: true
	} as unknown as SceneRemoval;
	expect(sceneRemovalSentences(removal, nameOf)).toEqual([
		m.removal_playlists({ count: 1, names: firstNames(['ENCORE'], 3) }),
		m.removal_shorter_playlists({ count: 2, names: firstNames(['FRIDAY', 'NIGHT'], 3) }),
		m.removal_song_moments({ count: 2 }),
		m.removal_controls_scene(),
		m.removal_triggers({ count: 3, names: firstNames(['DESK'], 3) }),
		m.removal_startup(),
		m.removal_startup_playlist(),
		m.removal_for_silence()
	]);
});
