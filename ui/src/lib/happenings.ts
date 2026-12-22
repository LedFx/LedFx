// Things that happen in LedFx, for other programs to follow. LedFx says which there are.
import type { QlcEvent } from './api/types';
import { m } from './paraglide/messages.js';
import { byName } from './text';

/** An event of LedFx, and what has to be in it. */
export interface Happening {
	event: string;
	filter: Record<string, string>;
}

/** Our words, where they are clearer than LedFx's, in the order to offer them. */
const WORDS: Record<string, (what: string) => string> = {
	scene_activated: (name) => m.happenings_scene_starts({ name }),
	effect_cleared: () => m.happenings_effect_cleared(),
	effect_set: (name) => m.happenings_effect_starts({ name })
};
const ORDER = Object.keys(WORDS);
const placeOf = (type: string) => (ORDER.includes(type) ? ORDER.indexOf(type) : ORDER.length);

/** All there are to choose from, by what they are called. */
export function happenings(events: QlcEvent[]): { label: string; when: Happening }[] {
	return events
		.toSorted((a, b) => placeOf(a.type) - placeOf(b.type))
		.flatMap(({ type, name, filters }) => {
			const words = WORDS[type];
			if (filters.length === 0)
				return [{ label: words?.('') ?? name, when: { event: type, filter: {} } }];
			return filters.flatMap((filter) =>
				filter.choices
					.map(({ value, label }) => ({ name: label, value }))
					.toSorted(byName)
					.map((choice) => ({
						label:
							words?.(choice.name) ?? m.happenings_choice({ event: name, choice: choice.name }),
						when: { event: type, filter: { [filter.name]: choice.value } }
					}))
			);
		});
}

/** What a link starts from. */
export function labelOf(all: ReturnType<typeof happenings>, when: Happening): string {
	const known = all.find((each) => isSame(each.when, when));
	if (known) return known.label;
	// LedFx keeps the name of an effect that it has no type for.
	const { effect_name: effect } = when.filter;
	return when.event === 'effect_set' && effect
		? m.happenings_effect_unknown({ name: effect })
		: m.happenings_gone();
}

export function isSame(a: Happening, b: Happening): boolean {
	const keys = Object.keys(a.filter);
	return (
		a.event === b.event &&
		keys.length === Object.keys(b.filter).length &&
		keys.every((key) => a.filter[key] === b.filter[key])
	);
}
