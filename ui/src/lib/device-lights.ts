// What the page of a device says about the lights that share it.
import type { Virtual } from './api/types';
import type { Grid, Stretch, Use, Where } from './layout/device-lights';
import { pairsOf, unusedOf, whereOf } from './layout/device-lights';
import { lengthOf, totalOf } from './layout/layout';
import { m } from './paraglide/messages.js';
import { listed } from './text';

/** People count from 1. The word joiner keeps a range on one line. */
const rangeOf = ({ start, end }: Stretch) =>
	start === end ? `${start + 1}` : `${start + 1}–\u2060${end + 1}`;
/** "1–100, 181–200" */
export const rangesOf = (stretches: Stretch[]) => listed(stretches.map(rangeOf));

/** "Rows 1–8" */
export function sayWhere(where: Where): string {
	if (where.kind === 'many') return m.shared_pixels({ count: where.count });
	if (where.kind === 'block') {
		const { rows, columns } = where;
		return m.device_lights_block({
			rows: rangeOf(rows),
			rowCount: lengthOf(rows),
			columns: rangeOf(columns),
			columnCount: lengthOf(columns)
		});
	}
	const say = {
		leds: m.device_lights_leds,
		rows: m.device_lights_rows,
		columns: m.device_lights_columns
	}[where.kind];
	return say({ count: totalOf(where.stretches), ranges: rangesOf(where.stretches) });
}

function sayUnused(where: Where, count: number): string {
	if (where.kind === 'many' || where.kind === 'block') {
		return m.device_lights_unused_many({ count });
	}
	const say = {
		leds: m.device_lights_unused_leds,
		rows: m.device_lights_unused_rows,
		columns: m.device_lights_unused_columns
	}[where.kind];
	return say({ count: totalOf(where.stretches), ranges: rangesOf(where.stretches) });
}

/** The lights that have all LEDs. ownLight: the device's own, if it isn't among the uses. */
export const lightsWithAll = (uses: readonly Use[], ownLight?: Virtual): Virtual[] => [
	...(ownLight ? [ownLight] : []),
	...uses.filter(({ isWhole }) => isWhole).map(({ light }) => light)
];

/**
 * How the lights share the device, and what that changes to when one with all LEDs goes on or off.
 * count: how many LEDs it has.
 */
export function sayShare(
	grid: Grid,
	uses: readonly Use[],
	count: number,
	ownLight?: Virtual
): { now: string; others: string[] } {
	const withAll = lightsWithAll(uses, ownLight);
	const others = uses.length + (ownLight ? 1 : 0) - 1;
	const sayOn = ({ name }: Virtual) => m.device_lights_whole({ name, count, others });
	const whole = withAll.find(({ active }) => active);
	const none = sayParts(grid, uses, count);
	return { now: whole ? sayOn(whole) : none, others: [none, ...withAll.map(sayOn)] };
}

function sayParts(grid: Grid, uses: readonly Use[], count: number): string {
	const [only] = uses;
	if (only && uses.length === 1) {
		const { name } = only.light;
		return only.isWhole
			? m.device_lights_one_all({ name, count })
			: m.device_lights_one({ name, used: only.places.size, count });
	}
	const share = m.device_lights_share({ lights: uses.length, count });
	const unused = unusedOf(grid, uses);
	return unused.size > 0 ? `${share} ${sayUnused(whereOf(grid, unused), unused.size)}` : share;
}

/** Why not all of them can be on. */
export function sayClash(grid: Grid, uses: readonly Use[]): string | undefined {
	const [pair, ...others] = pairsOf(uses);
	if (!pair) return undefined;
	if (others.length > 0) return m.device_lights_clashes();
	const { a, b, places } = pair;
	const names = { first: a.light.name, second: b.light.name };
	const where = whereOf(grid, places);
	return where.kind === 'leds'
		? m.device_lights_clash_leds({ ...names, ranges: rangesOf(where.stretches) })
		: m.device_lights_clash(names);
}
