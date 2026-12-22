// What a lighting desk sends: values from 0 to 255 on numbered channels, in numbered universes.
import { m } from './paraglide/messages.js';

/** The values of each universe, channel 1 first. */
export type DmxValues = Record<string, number[]>;

/** As LedFx sends them: a list of universes. */
export const valuesOf = (universes: readonly { universe: number; values: number[] }[]): DmxValues =>
	Object.fromEntries(universes.map(({ universe, values }) => [universe, values]));

/** What a part of a desk can do with lights, and the channels that it takes for that, in LedFx's order. */
export const PARTS = {
	press: [m.dmx_channel],
	color: [m.dmx_red, m.dmx_green, m.dmx_blue],
	wash: [m.dmx_dimmer, m.dmx_red, m.dmx_green, m.dmx_blue]
} as const;
export type DmxAction = keyof typeof PARTS;

/** In one universe. */
export const CHANNELS = 512;
/** Less is somebody who touches a fader, or a desk that isn't quite still. */
const MOVED = 64;

/** Channels that follow each other, as desks have them. */
export const channelsFrom = (first: number, action: DmxAction): number[] =>
	PARTS[action].map((_, i) => first + i);

/** The channel that went up most since the desk was at rest. */
export function moved(
	rest: DmxValues,
	now: DmxValues
): { universe: number; channel: number } | undefined {
	let most = MOVED - 1;
	let found;
	for (const [universe, values] of Object.entries(now)) {
		const before = rest[universe];
		if (!before) continue; // only just heard: it may have been like this all along
		for (const [i, value] of values.entries()) {
			const rise = value - (before[i] ?? 0);
			if (rise <= most) continue;
			most = rise;
			found = { universe: Number(universe), channel: i + 1 };
		}
	}
	return found;
}

/** The desk at rest: the lowest that each channel has been. */
export function atRest(rest: DmxValues, now: DmxValues): DmxValues {
	const lowest = (universe: string, values: number[]) => {
		const before = rest[universe];
		return before ? values.map((value, i) => Math.min(value, before[i] ?? 0)) : values;
	};
	return Object.fromEntries(
		Object.entries(now).map(([universe, values]) => [universe, lowest(universe, values)])
	);
}
