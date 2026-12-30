// What the page of a device says about the lights that share it.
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

const lightWithAll = (uses: readonly Use[]) =>
	uses.find(({ light, isWhole }) => light.active && isWhole)?.light;

/** How the lights share the device. count: how many LEDs it has. */
export function sayShare(grid: Grid, uses: readonly Use[], count: number): string {
	const whole = lightWithAll(uses);
	if (whole) return m.device_lights_whole({ name: whole.name, count });
	const [only] = uses;
	if (only && uses.length === 1) {
		return m.device_lights_one({ name: only.light.name, used: only.places.size, count });
	}
	const share = m.device_lights_share({ lights: uses.length, count });
	const unused = unusedOf(grid, uses);
	return unused.size > 0 ? `${share} ${sayUnused(whereOf(grid, unused), unused.size)}` : share;
}

/** Why not all of them can be on. While one light has all LEDs, sayShare says it. */
export function sayClash(grid: Grid, uses: readonly Use[]): string | undefined {
	const [pair, ...others] = pairsOf(uses);
	if (!pair || lightWithAll(uses)) return undefined;
	if (others.length > 0) return m.device_lights_clashes();
	const { a, b, places } = pair;
	const names = { first: a.light.name, second: b.light.name };
	const where = whereOf(grid, places);
	return where.kind === 'leds'
		? m.device_lights_clash_leds({ ...names, ranges: rangesOf(where.stretches) })
		: m.device_lights_clash(names);
}
