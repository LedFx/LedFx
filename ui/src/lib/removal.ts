// What goes with a removal, as sentences for its dialog.
import type { Removal, SceneRemoval } from './api/types';
import { m } from './paraglide/messages.js';
import { firstNames } from './text';

type NameOf = (id: string) => string | undefined;
type Sentence = (inputs: { count: number; names: string }) => string;

/** As many as are named. The rest is counted. */
const MOST = 3;

/** The sentence about these, or none. */
function about(ids: string[], nameOf: NameOf, sentence: Sentence): string[] {
	// A device and its light usually have one name.
	const names = [...new Set(ids.map((id) => nameOf(id) ?? m.shared_no_name()))];
	if (names.length === 0) return [];
	return [sentence({ count: names.length, names: firstNames(names, MOST) })];
}

const NOW_PLAYING: Record<Removal['nowPlaying'][number], () => string> = {
	gradient: m.removal_now_playing_gradient,
	track_text: m.removal_now_playing_track,
	album_art: m.removal_now_playing_artwork
};

/** For a device, a hub or a light. isOwn: whether a light is the device's own, which has no other use. */
export function removalSentences(
	removal: Removal,
	nameOf: NameOf,
	isOwn: (light: Removal['lights'][number]) => boolean = () => false
): string[] {
	const { devices, lights, dmxLinks, hasControls } = removal;
	const others = lights.filter((id) => !isOwn(id));
	return [
		...(others.length < lights.length ? [m.removal_own_light()] : []),
		...about([...others, ...devices], nameOf, m.removal_removed),
		...about(removal.shorter, nameOf, m.removal_shorter),
		...about(removal.changed, nameOf, m.removal_changed),
		...about(removal.scenes, nameOf, m.removal_scenes),
		...about(removal.venues, nameOf, m.removal_venues),
		...removal.nowPlaying.map((part) => NOW_PLAYING[part]()),
		...(dmxLinks > 0 ? [m.removal_dmx_links({ count: dmxLinks })] : []),
		...(hasControls ? [m.removal_controls_light()] : []),
		...about(removal.integrations, nameOf, m.removal_integrations)
	];
}

export function sceneRemovalSentences(removal: SceneRemoval, nameOf: NameOf): string[] {
	const { songMoments, hasControls, triggers } = removal;
	const { count, from } = triggers;
	return [
		...about(removal.playlists, nameOf, m.removal_playlists),
		...about(removal.shorter, nameOf, m.removal_shorter_playlists),
		...(songMoments > 0 ? [m.removal_song_moments({ count: songMoments })] : []),
		...(hasControls ? [m.removal_controls_scene()] : []),
		...about(from, nameOf, ({ names }) => m.removal_triggers({ count, names })),
		...(removal.isStartup ? [m.removal_startup()] : []),
		...(removal.isStartupPlaylist ? [m.removal_startup_playlist()] : []),
		...(removal.isForSilence ? [m.removal_for_silence()] : [])
	];
}
