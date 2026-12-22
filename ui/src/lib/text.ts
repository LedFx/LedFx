import type { VirtualId } from './api/types';
import { m } from './paraglide/messages.js';
import { getLocale } from './paraglide/runtime.js';

/** "A, B and C", as the language does it. */
export const inWords = (names: string[]) =>
	// Our English is British: no comma before "and".
	new Intl.ListFormat(getLocale() === 'en' ? 'en-GB' : getLocale()).format(names);

/** "A, B, C": a bare list, in a card or a table. */
export const listed = (names: string[]) => names.join(', ');

/** For lists that people read. */
export const byName = (a: { name: string }, b: { name: string }) => a.name.localeCompare(b.name);

/** LedFx sees "Calm" and "calm " as one name. */
export const isSameName = (a: string, b: string) =>
	a.trim().toLowerCase() === b.trim().toLowerCase();

/** Whether a search finds something with these texts. */
export const isFound = (search: string, ...texts: string[]) =>
	texts.join(' ').toLowerCase().includes(search.trim().toLowerCase());

/** Why lights didn't get an effect or their part of a scene, in LedFx's words. */
export const whyNot = (
	missed: readonly { virtual_id: VirtualId; reason: string }[],
	nameOf: (id: VirtualId) => string | undefined
) =>
	missed
		.map(({ virtual_id: id, reason }) => `${nameOf(id) ?? m.shared_removed_light()}: ${reason}`)
		.join(' ');
