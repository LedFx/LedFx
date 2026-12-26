// Playlists, and the one that plays.
import { renaming } from '../errors';
import { DEFAULT_DURATION_MS } from '../generated/limits';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { PlaylistId, SceneId } from '../types';
import type { Progress } from '../../progress';

type Shown = components['schemas']['Playlist'];

/** How long a scene can play, in seconds. */
export const SECONDS_LIMITS = {
	min: DEFAULT_DURATION_MS.min / 1000,
	max: DEFAULT_DURATION_MS.max / 1000
};

/** LedFx's names for what `write` sends under another, for its refusals. */
const NAMES = {
	default_duration_ms: 'seconds',
	image: 'picture',
	'items.*': 'items.*',
	every_scene: 'every',
	mode: 'shuffle',
	'timing.jitter.factor_min': 'shortest',
	'timing.jitter.factor_max': 'longest'
};

export interface PlaylistItem {
	scene: SceneId;
	/** Null: as long as the playlist says. */
	seconds: number | null;
}

export interface Playlist {
	id: PlaylistId;
	name: string;
	/** Its own, by its path or its address on the web. Empty: its scenes side by side. */
	picture: string;
	/** Every scene there is when it starts. It has no items then. */
	every: boolean;
	items: PlaylistItem[];
	/** Scenes in its items that are gone. */
	missing: SceneId[];
	seconds: number;
	shuffle: boolean;
	/** Each time is a random share of what was set, in percent. Both 100: exactly what was set. */
	shortest: number;
	longest: number;
}

/** What plays now. */
export interface Player {
	playlist: PlaylistId;
	scene: SceneId;
	/** From 1. */
	place: number;
	count: number;
	paused: boolean;
	/** Of the scene. */
	progress: Progress;
}

/** The shortest and the longest time are one setting in LedFx: both, or neither. */
type Changes = Partial<Omit<Playlist, 'id' | 'missing' | 'shortest' | 'longest'>> &
	({ shortest: number; longest: number } | { shortest?: never; longest?: never });

const at = (id: PlaylistId) => ({ params: { path: { playlist_id: id } } });

function read(playlist: Shown): Playlist {
	const { enabled, factor_min, factor_max } = playlist.timing.jitter;
	return {
		id: playlist.id as PlaylistId,
		name: playlist.name,
		picture: playlist.image ?? '',
		every: playlist.every_scene,
		items: playlist.items.map(({ scene_id, duration_ms }) => ({
			scene: scene_id as SceneId,
			seconds: duration_ms === null ? null : duration_ms / 1000
		})),
		missing: playlist.missing_scene_ids as SceneId[],
		seconds: playlist.default_duration_ms / 1000,
		shuffle: playlist.mode === 'shuffle',
		shortest: enabled ? Math.round(factor_min * 100) : 100,
		longest: enabled ? Math.round(factor_max * 100) : 100
	};
}

/** What LedFx is sent for some of the settings. */
function write({
	name,
	picture,
	every,
	items,
	seconds,
	shuffle,
	shortest,
	longest
}: Changes) {
	return {
		...(name !== undefined && { name }),
		...(picture !== undefined && { image: picture || null }),
		...(every !== undefined && { every_scene: every }),
		...(items && {
			items: items.map(({ scene, seconds }) => ({
				scene_id: scene,
				duration_ms: seconds === null ? null : Math.round(seconds * 1000)
			}))
		}),
		...(seconds !== undefined && { default_duration_ms: Math.round(seconds * 1000) }),
		...(shuffle !== undefined && {
			mode: shuffle ? ('shuffle' as const) : ('sequence' as const)
		}),
		...(shortest !== undefined && {
			timing: {
				jitter: {
					enabled: shortest !== 100 || longest !== 100,
					factor_min: shortest / 100,
					factor_max: longest / 100
				}
			}
		})
	};
}

export async function getPlaylists(): Promise<Playlist[]> {
	return (await answer(v2.GET('/api/v2/playlists'))).map(read);
}

/** Saves a new playlist, or with an id, changes some of an existing one. */
export async function savePlaylist(changes: Changes, id?: PlaylistId): Promise<PlaylistId> {
	const body = write(changes);
	const saved = id
		? v2.PATCH('/api/v2/playlists/{playlist_id}', { ...at(id), body })
		: v2.POST('/api/v2/playlists', { body: { ...body, name: changes.name ?? '' } });
	return (await renaming(NAMES, answer(saved))).id as PlaylistId;
}

export async function removePlaylist(id: PlaylistId): Promise<void> {
	await answer(v2.DELETE('/api/v2/playlists/{playlist_id}', at(id)));
}

export async function startPlaylist(id: PlaylistId): Promise<void> {
	await answer(v2.POST('/api/v2/playlists/{playlist_id}/start', { ...at(id), body: {} }));
}

/** For the playlist that plays. */
export async function control(
	action: 'stop' | 'pause' | 'resume' | 'next' | 'previous'
): Promise<void> {
	if (action === 'pause' || action === 'resume') {
		const body = { paused: action === 'pause' };
		await answer(v2.PATCH('/api/v2/playlist-player', { body }));
	} else {
		await answer(v2.POST(`/api/v2/playlist-player/${action}`));
	}
}

export async function getPlayer(): Promise<Player | null> {
	const player = await answer(v2.GET('/api/v2/playlist-player'));
	const { playlist_id, scene_id, scene_ids, position, paused } = player;
	if (playlist_id === null || scene_id === null) return null;
	return {
		playlist: playlist_id as PlaylistId,
		scene: scene_id as SceneId,
		place: (position ?? 0) + 1,
		count: scene_ids.length,
		paused,
		progress: {
			position: (player.duration_ms ?? 0) - (player.remaining_ms ?? 0),
			duration: player.duration_ms ?? undefined,
			isPlaying: !paused,
			readAt: performance.now()
		}
	};
}
