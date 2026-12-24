import type { PlaylistId } from '$lib/api/types';
import type { LedFx } from './ledfx.svelte';

/** Plays a playlist. One that is loaded pauses, or goes on where it was. */
export async function togglePlaylist(
	{ player, api }: Pick<LedFx, 'player' | 'api'>,
	id: PlaylistId
): Promise<void> {
	if (player?.playlist !== id) await api.startPlaylist(id);
	else await api.control(player.paused ? 'resume' : 'pause');
}
