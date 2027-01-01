import type { VirtualId } from './api/types';
import { m } from './paraglide/messages.js';
import { getLocale } from './paraglide/runtime.js';

/** "A, B and C", as the language does it. */
export const inWords = (names: string[]) => new Intl.ListFormat(written()).format(names);

/** The first names, in quotation marks, and how many more there are: “A”, “B” and 2 more. */
export function firstNames(names: readonly string[], most: number): string {
	const shown = names.slice(0, most).map((name) => m.shared_quoted({ name }));
	const rest = names.length - shown.length;
	if (rest > 0) shown.push(m.shared_and_more({ count: rest }));
	return inWords(shown);
}

/** Our English is British: no comma before "and". */
const written = () => (getLocale() === 'en' ? 'en-GB' : getLocale());

/** How dates and times are written: in the page's language, as people do it where the browser is. */
export const region = () =>
	navigator.languages.find((each) => each.split('-')[0] === getLocale()) ?? written();

/** A time of day, always as long, so that one below another lines up. */
export const timeOfDay = (date: Date) =>
	date.toLocaleTimeString(region(), { hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** For what stays on a page that somebody can leave open for days. */
export const dayAndTime = (date: Date) =>
	date.toLocaleString(region(), { dateStyle: 'medium', timeStyle: 'medium' });

/** A sentence of LedFx's with a mark at its end, so that another can follow it. */
export const withStop = (sentence: string) =>
	/[.!?…。！？]$/.test(sentence) ? sentence : `${sentence}.`;

/** As somebody set it in the program that sends it: 0.6200000047683716 is 0.62. */
export const numberAsSent = (number: number) =>
	String(Number.isInteger(number) ? number : +number.toPrecision(6));

/** "A, B, C": a bare list, in a card or a table. */
export const listed = (names: string[]) => names.join(', ');

/** For lists that people read: "Strip 2" comes before "Strip 10". */
export const byName = (a: { name: string }, b: { name: string }) =>
	a.name.localeCompare(b.name, undefined, { numeric: true });

/**
 * Sorts a list as it is when its page opens. What comes later comes last, and what gets another name
 * stays where it is: nothing moves away from whoever is about to press it. Each page makes a new one.
 */
export function keptOrder<Item extends { name: string }>({
	idOf = (item: Item) => (item as Item & { id: string }).id,
	by = byName as (a: Item, b: Item) => number
} = {}) {
	const places = new Map<string, number>();
	return (items: readonly Item[]): Item[] => {
		for (const item of items.toSorted(by)) {
			if (!places.has(idOf(item))) places.set(idOf(item), places.size);
		}
		return items.toSorted((a, b) => places.get(idOf(a))! - places.get(idOf(b))!);
	};
}

/** What a select offers: each by its name, in that order, for its id. */
export const optionsByName = <Id extends string>(items: readonly { id: Id; name: string }[]) =>
	items.toSorted(byName).map(({ id, name }) => ({ value: id, label: name }));

/** LedFx sees "Calm" and "calm " as one name. */
export const isSameName = (a: string, b: string) =>
	a.trim().toLowerCase() === b.trim().toLowerCase();

/** The name, or the first of "name 2", "name 3" and so on that isn't taken. */
export function freeName(name: string, taken: readonly string[]): string {
	let free = name;
	for (let number = 2; taken.some((each) => isSameName(each, free)); number++) {
		free = m.shared_numbered_name({ name, number });
	}
	return free;
}

/** Whether a search finds something with these texts: each of its words is in one of them. */
export function isFound(search: string, ...texts: string[]): boolean {
	const text = texts.join('\n').toLowerCase();
	return search
		.toLowerCase()
		.split(/\s+/)
		.every((word) => text.includes(word));
}

/** Why lights didn't get an effect or their part of a scene, in LedFx's words. */
export const whyNot = (
	missed: readonly { virtual_id: VirtualId; reason: string }[],
	nameOf: (id: VirtualId) => string | undefined
) =>
	missed
		.map(({ virtual_id: id, reason }) =>
			withStop(m.shared_reason({ name: nameOf(id) ?? m.shared_removed_light(), reason }))
		)
		.join(' ');
