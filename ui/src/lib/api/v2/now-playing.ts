// What plays now, and what LedFx does with it.
import { thumbnailUrl } from '../address';
import { renaming } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { Progress } from '../../progress';
import type { VirtualId } from '../types';

type Answer = components['schemas']['NowPlaying'];

export type CoverStyle = Answer['config']['gradient']['variant'];
type Config = Answer['config'];
type Lights<Ids> = VirtualId[] | (null extends Ids ? null : never);
/**
 * What it does, by the names that LedFx has for it. Where null can stand for the lights it means
 * all of them, also those to come. A duration_s of 0: until something else starts.
 */
export type NowPlayingUses = {
	[Use in keyof Config]: Omit<Config[Use], 'virtual_ids'> & {
		virtual_ids: Lights<Config[Use]['virtual_ids']>;
	};
};
/** What tells a song from others, also from another recording of it. */
export interface Song {
	title: string;
	artist: string;
	/** In milliseconds. */
	duration: number;
	/** Where the player knows which song of Spotify's it is. */
	spotifyId?: string;
}

export type SongAction = Answer['actions'][number];
export interface NowPlaying {
	/** Who says what plays, by LedFx's name for it. */
	source?: string;
	track?: {
		title: string;
		about: string;
		isPaused: boolean;
		/** Where its player tells enough of it. A radio station doesn't. */
		song?: Song;
		/** Its page at Spotify. */
		spotifyUrl?: string;
		/** Not every player says where in the track it is. */
		progress?: Progress;
	};
	/** What its player does now, if asked. */
	actions: SongAction[];
	/** The address of a small picture of the cover. */
	cover?: string;
	/** Made from the cover. */
	gradients: Partial<Record<CoverStyle, string | null>>;
	uses: NowPlayingUses;
	/** LedFx asks the players on its computer what they play. */
	asksPlayers: boolean;
}

export async function getNowPlaying(): Promise<NowPlaying> {
	return readNowPlaying(await answer(v2.GET('/api/v2/now-playing')));
}

export function readNowPlaying({
	source,
	track,
	artwork,
	config,
	actions,
	local_players
}: Answer): NowPlaying {
	const known = [track?.title, track?.artist, track?.album].filter((text) => text) as string[];
	const [title, ...about] = known;
	return {
		source: source ?? undefined,
		track:
			track && title !== undefined
				? {
						title,
						about: about.join(' · '),
						isPaused: track.is_playing === false,
						song: songOf(track),
						spotifyUrl: (track.song_id !== null && track.url) || undefined,
						progress: progressOf(track)
					}
				: undefined,
		// Every cover has the same address in LedFx, so its hash makes a browser ask again.
		cover: artwork?.src
			? thumbnailUrl(artwork.src, { size: 256, version: artwork.hash ?? undefined })
			: undefined,
		actions,
		gradients: artwork?.gradients ?? {},
		uses: config as NowPlayingUses,
		asksPlayers: local_players
	};
}

function songOf(track: NonNullable<Answer['track']>): Song | undefined {
	const { title, artist, duration_ms: duration, song_id } = track;
	if (!title || !artist || !duration) return undefined;
	return { title, artist, duration, spotifyId: song_id ?? undefined };
}

function progressOf(track: NonNullable<Answer['track']>): Progress | undefined {
	if (track.position_ms === null) return undefined;
	return {
		position: track.position_ms,
		duration: track.duration_ms ?? undefined,
		isPlaying: track.is_playing === true,
		readAt: performance.now()
	};
}

/** Changes some settings of one use. */
export async function updateNowPlaying<Use extends keyof NowPlayingUses>(
	use: Use,
	changes: Partial<NowPlayingUses[Use]>
): Promise<void> {
	const body = { config: { [use]: changes } };
	const names = { [`config.${use}.*`]: '*' };
	await renaming(names, answer(v2.PATCH('/api/v2/now-playing', { body: body as never })));
}

export async function controlSong(action: SongAction): Promise<void> {
	await answer(v2.POST(`/api/v2/now-playing/${action}`));
}

export async function setPlayersAsked(local_players: boolean): Promise<void> {
	await answer(v2.PATCH('/api/v2/now-playing', { body: { local_players } }));
}
