import type { PlaylistId } from '$lib/api/types';
import type { LedFx } from './ledfx.svelte';

/** One that is paused goes on. One that plays isn't started again: it would begin anew. */
export async function playPlaylist(
	{ player, api }: Pick<LedFx, 'player' | 'api'>,
	id: PlaylistId
): Promise<void> {
	if (player?.playlist !== id) await api.startPlaylist(id);
	else if (player.paused) await api.control('resume');
}
