import type { api as Api } from '$lib/api/client';
import type { Topic } from '$lib/api/live';

type Calls = typeof Api;
type Changes = { [Name in keyof Calls]?: readonly Topic[] };

/**
 * What each call that changes something changes, in what the store keeps. The store reads it again
 * after the call, so a page shows the change before LedFx's notice about it comes. That notice is what
 * tells about the rest, such as a scene that is active no more since a light has another effect.
 */
export const CHANGES = {
	addDevice: ['lights'],
	addHub: ['hubs'],
	addIntegration: ['integrations'],
	// Its schema, which makes it a type of effect, is read on LedFx's notice.
	addSavedEffect: ['effects'],
	addScene: ['scenes'],
	addSceneOf: ['scenes'],
	addSoundServer: ['audio'],
	addSwatch: ['palette'],
	addVenue: ['venues'],
	addVirtual: ['lights'],
	addVirtuals: ['lights'],
	applyPreset: ['lights'],
	// The lights read their settings again: one that no longer fits was put right.
	changeSavedEffect: ['effects', 'lights'],
	changePads: ['venues'],
	chooseInput: ['audio'],
	control: ['playlists'],
	controlSong: ['nowPlaying'],
	copyEffect: ['lights'],
	dismissUpdateReport: ['report'],
	duplicateLight: ['lights'],
	ignoreOffer: ['onNetwork'],
	pair: ['hubs', 'lights'],
	pressPad: ['venues'],
	releasePads: ['venues'],
	removeDevice: ['lights'],
	// A venue and a light say whether a desk has a say in them.
	removeDmxLink: ['integrations', 'venues', 'lights'],
	removeHub: ['hubs', 'lights'],
	removeIntegration: ['integrations'],
	removePlaylist: ['playlists'],
	// A light says which preset it matches.
	removePreset: ['lights'],
	// The lights forget the settings they kept for it.
	removeSavedEffect: ['effects', 'lights'],
	removeRecording: ['problem'],
	removeScene: ['scenes', 'playlists'],
	removeSwatch: ['palette'],
	removeSoundServer: ['audio'],
	removeVenue: ['venues'],
	removeVirtual: ['lights'],
	renameScene: ['scenes'],
	retakeScene: ['scenes'],
	saveDraft: ['effects', 'lights'],
	saveDmxLink: ['integrations', 'venues', 'lights'],
	savePlaylist: ['playlists'],
	savePreset: ['lights'],
	setDeskPaused: ['integrations'],
	setIntegrationActive: ['integrations'],
	setUpWled: ['integrations'],
	setLightDeskPaused: ['lights'],
	setLightsOff: ['lights'],
	setPaused: ['lights'],
	setPlayersAsked: ['nowPlaying'],
	setScenePicture: ['scenes'],
	setVenueDeskPaused: ['venues'],
	setVenueLights: ['venues'],
	startEffect: ['lights'],
	startPlaylist: ['playlists'],
	startRecording: ['problem'],
	startScene: ['lights', 'scenes'],
	stopRecording: ['problem'],
	turn: ['lights'],
	updateConfig: ['config', 'lights'],
	updateDevice: ['lights'],
	updateEffect: ['lights'],
	updateHub: ['hubs', 'lights'],
	updateIntegration: ['integrations'],
	updateNowPlaying: ['nowPlaying'],
	updateSoundServer: ['audio'],
	updateSwatch: ['palette'],
	updateVenue: ['venues'],
	updateVirtual: ['lights']
} as const satisfies Changes;

/**
 * The calls, each of which reads what it changed before it resolves. A removal resolves first: its
 * page has to be left before the store forgets what it shows.
 */
export function readingAfter(
	calls: Calls,
	changes: Changes,
	read: (topics: readonly Topic[]) => Promise<unknown>
): Calls {
	const wrapped: Record<string, unknown> = { ...calls };
	for (const [name, topics] of Object.entries(changes)) {
		const call = calls[name as keyof Calls] as (...args: unknown[]) => Promise<unknown>;
		wrapped[name] = async (...args: unknown[]) => {
			const result = await call(...args);
			const reading = read(topics);
			if (!name.startsWith('remove')) await reading;
			return result;
		};
	}
	return wrapped as Calls;
}
