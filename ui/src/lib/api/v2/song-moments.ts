// The moments in songs at which LedFx starts a scene, whatever plays the song.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { SceneId } from '../types';
import type { Song } from './now-playing';

export interface SongMoment {
	id: string;
	scene: SceneId;
	/** Its title and artist. */
	song: string;
	/** In milliseconds. */
	position: number;
}

export interface NewSongMoment {
	scene: SceneId;
	song: Song;
	position: number;
}

const LIST = '/api/v2/song-moments';
const ONE = '/api/v2/song-moments/{song_moment_id}';
const at = (song_moment_id: string) => ({ params: { path: { song_moment_id } } });

/** One made on the page of LedFx 2 can have no artist. */
export const nameOfSong = ({ title, artist }: Pick<Song, 'title' | 'artist'>) =>
	artist ? `${title} - ${artist}` : title;

/** By song, and in a song from its start. */
export async function getSongMoments(): Promise<SongMoment[]> {
	return (await answer(v2.GET(LIST)))
		.map(readMoment)
		.toSorted((a, b) => a.song.localeCompare(b.song) || a.position - b.position);
}

const readMoment = (moment: components['schemas']['SongMoment']): SongMoment => ({
	id: moment.id,
	scene: moment.scene_id as SceneId,
	song: nameOfSong(moment),
	position: moment.position_ms
});

export async function addSongMoment({ scene, song, position }: NewSongMoment): Promise<void> {
	const body = {
		scene_id: scene,
		title: song.title,
		artist: song.artist,
		duration_ms: Math.round(song.duration),
		song_id: song.spotifyId,
		position_ms: Math.round(position)
	};
	await answer(v2.POST(LIST, { body }));
}

export async function setSceneOfMoment(id: string, scene_id: SceneId): Promise<void> {
	await answer(v2.PATCH(ONE, { ...at(id), body: { scene_id } }));
}

export async function removeSongMoment(id: string): Promise<void> {
	await answer(v2.DELETE(ONE, at(id)));
}
