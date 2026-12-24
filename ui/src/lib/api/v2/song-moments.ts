// The moments in songs at which LedFx starts a scene. A Spotify integration keeps them.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { IntegrationId, SceneId } from '../types';

export interface SongMoment {
	id: string;
	scene: SceneId;
	/** Its title and artist. */
	song: string;
	/** In milliseconds. An old one can have none, and starts nothing. */
	position?: number;
}

export interface NewSongMoment {
	scene: SceneId;
	songId: string;
	song: string;
	position: number;
}

const LIST = '/api/v2/integrations/{integration_id}/triggers';
const ONE = '/api/v2/integrations/{integration_id}/triggers/{trigger_id}';
const at = (integration_id: IntegrationId) => ({ params: { path: { integration_id } } });
const atOne = (integration_id: IntegrationId, trigger_id: string) => ({
	params: { path: { integration_id, trigger_id } }
});

/** By song, and in a song from its start. */
export async function getSongMoments(id: IntegrationId): Promise<SongMoment[]> {
	return (await answer(v2.GET(LIST, at(id))))
		.map(readMoment)
		.toSorted((a, b) => a.song.localeCompare(b.song) || (a.position ?? 0) - (b.position ?? 0));
}

const readMoment = (trigger: components['schemas']['Trigger']): SongMoment => ({
	id: trigger.id,
	scene: trigger.scene_id as SceneId,
	song: trigger.song_name,
	position: trigger.position_ms ?? undefined
});

export async function addSongMoment(id: IntegrationId, moment: NewSongMoment): Promise<void> {
	const body = {
		scene_id: moment.scene,
		song_id: moment.songId,
		song_name: moment.song,
		position_ms: Math.round(moment.position)
	};
	await answer(v2.POST(LIST, { ...at(id), body }));
}

export async function setSceneOfMoment(
	id: IntegrationId,
	moment: string,
	scene_id: SceneId
): Promise<void> {
	await answer(v2.PATCH(ONE, { ...atOne(id, moment), body: { scene_id } }));
}

export async function removeSongMoment(id: IntegrationId, moment: string): Promise<void> {
	await answer(v2.DELETE(ONE, atOne(id, moment)));
}
