import { expect, test } from 'vitest';
import type { Removal, SceneRemoval } from './api/types';
import { removalSentences, sceneRemovalSentences } from './removal';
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
		integrations: ['wled']
	} as unknown as Removal;
	expect(removalSentences(removal, nameOf)).toEqual([
		'“DESK” and “SHELF” are removed with it.',
		'“ROOM” stays, without the LEDs of this device.',
		'“WALL” has an effect setting that goes back to its default.',
		'The scene “CALM” changes.',
		'The set of pads “HALL” loses a light.',
		'Now playing no longer shows colors from the cover there.',
		'Now playing no longer shows the cover there.',
		m.removal_dmx_links({ count: 2 }),
		m.removal_integrations({ count: 1, names: '“WLED”' })
	]);
});

test("a device's own light isn't named, as it usually has the device's name", () => {
	const lights = ['shelf', 'room'] as unknown as Removal['lights'];
	expect(removalSentences({ ...nothing, lights }, nameOf, (id) => id === lights[0])).toEqual([
		'Its own light is removed with it.',
		'“ROOM” is removed with it.'
	]);
});

test('names three, and counts the rest', () => {
	const scenes = ['a', 'b', 'c', 'd', 'e'] as unknown as Removal['scenes'];
	expect(removalSentences({ ...nothing, scenes }, nameOf)).toEqual([
		'The scenes “A”, “B”, “C” and 2 more change.'
	]);
});

test('says what a scene takes with it', () => {
	const removal = {
		playlists: ['encore'],
		shorter: ['friday', 'night'],
		songMoments: 2,
		triggers: { from: ['desk'], count: 3 },
		isStartup: true,
		isStartupPlaylist: true,
		isForSilence: true
	} as unknown as SceneRemoval;
	expect(sceneRemovalSentences(removal, nameOf)).toEqual([
		'The playlist “ENCORE” has no other scene, and is removed with it.',
		'The playlists “FRIDAY” and “NIGHT” stay, without this scene.',
		'It no longer starts at 2 moments in songs.',
		'3 triggers of “DESK” are removed with it.',
		m.removal_startup(),
		m.removal_startup_playlist(),
		'This is your scene for silence. Once it is removed, your lights won’t switch to a scene when the sound stops.'
	]);
});
