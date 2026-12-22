// What uses something, as LedFx tells it before that is removed.
import type { components } from '../generated/v2';
import type { PlaylistId, SceneId, VirtualId } from '../types';

export interface Use {
	/** Those that are off count too. */
	lights: VirtualId[];
	scenes: SceneId[];
	playlists: PlaylistId[];
	/** Of the user. */
	presets: { effect: string; name: string }[];
	/** Saved effects, by their type. */
	effects: string[];
}

export const useOf = (usage: components['schemas']['Usage']): Use => ({
		lights: usage.virtual_ids as VirtualId[],
		scenes: usage.scene_ids as SceneId[],
		playlists: usage.playlist_ids as PlaylistId[],
		effects: usage.definition_ids,
		presets: usage.presets.map(({ effect_type: effect, name }) => ({ effect, name }))
});
