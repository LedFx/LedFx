// Work on an effect that nobody saved, kept in this browser: a phone throws pages away without asking.
import type { SavedEffect } from '$lib/api/types';
import { readStored, store } from '$lib/stored';
import type { Definition } from './wire';

interface Work {
	/** The saved version that it goes on from. */
	from: SavedEffect['definition'];
	now: Definition;
}

const keyOf = (effect: string) => `ledfx-ui:unsaved-effect:${effect}`;

export function keepWork(effect: string, work: Work): void {
	store(keyOf(effect), JSON.stringify(work));
}

export function forgetWork(effect: string): void {
	store(keyOf(effect), null);
}

export function workOn(effect: string): Work | undefined {
	const text = readStored(keyOf(effect));
	return text === null ? undefined : (JSON.parse(text) as Work);
}
