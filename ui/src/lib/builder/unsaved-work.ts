// Work on an effect that nobody saved, kept in this browser: a phone throws pages away without asking.
import type { SavedEffect, VirtualId } from '$lib/api/types';
import { readStored, store } from '$lib/stored';
import type { Definition } from './wire';

export interface Work {
	/** The saved version that it goes on from. Of a Blender that becomes layers, how they began. */
	from: SavedEffect['definition'];
	now: Definition;
	/** The one whose Blender became layers. */
	light?: VirtualId;
}

/** In place of an effect's id: a new one that began with the layers of a Blender. */
export const TURNED = 'turned';

/** effect: its id, or none for a new one. */
const keyOf = (effect = 'new') => `ledfx-ui:unsaved-effect:${effect}`;

export function keepWork(effect: string | undefined, work: Work): void {
	store(keyOf(effect), JSON.stringify(work));
}

export function forgetWork(effect: string | undefined): void {
	store(keyOf(effect), null);
}

export function workOn(effect: string | undefined): Work | undefined {
	const text = readStored(keyOf(effect));
	return text === null ? undefined : (JSON.parse(text) as Work);
}
