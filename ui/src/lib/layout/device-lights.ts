// Which LEDs of a device each light uses, as somebody sees them: along a strip, or on the rows and
// columns of a matrix.
import { GAP, type Device, type Segment, type Virtual } from '$lib/api/types';
import { lengthOf, rowsOf, totalOf } from './layout';

/** Where the LEDs of a device are. */
export interface Grid {
	across: number;
	/** 1 for a strip. */
	down: number;
	/** The LED in each place, along the rows from the top left. They count from 0. */
	leds: readonly (number | undefined)[];
}

/** From one place, LED, row or column to another, both of them included. */
export interface Stretch {
	start: number;
	end: number;
}

/** What to say of the LEDs that a light uses. */
export type Where =
	| { kind: 'leds' | 'rows' | 'columns'; stretches: Stretch[] }
	| { kind: 'block'; rows: Stretch; columns: Stretch }
	| { kind: 'many'; count: number };

export interface Use {
	light: Virtual;
	/** Of the grid. */
	places: ReadonlySet<number>;
	where: Where;
	/** The light has all LEDs of the device. */
	isWhole: boolean;
}

type Shared = Pick<Device, 'id' | 'pixels'>;

const range = (length: number) => Array.from({ length }, (_, i) => i);
const ledsOf = ({ start, end, invert }: Segment) =>
	range(lengthOf({ start, end })).map((i) => (invert ? end - i : start + i));

/** The LEDs of a device that a light uses. */
const ledsOn = ({ id, pixels }: Shared, { segments }: Virtual) =>
	new Set(
		segments
			.filter(({ device_id }) => device_id === id)
			.flatMap(ledsOf)
			.filter((led) => led < pixels)
	);

/**
 * Whether several lights use the device, or one has a part of it only: then no light's own preview says
 * what the device shows.
 */
export function isShared(device: Shared, lights: readonly Virtual[]): boolean {
	const counts = lights.map((light) => ledsOn(device, light).size).filter((count) => count > 0);
	return counts.length > 1 || counts.some((count) => count < device.pixels);
}

/**
 * A matrix as its own light has it, which knows how it is wired. Anything else is a strip, and so is a
 * matrix with LEDs that its own light has no place for.
 */
export function gridOf(device: Shared, lights: readonly Virtual[]): Grid {
	const strip = { across: device.pixels, down: 1, leds: range(device.pixels) };
	const own = lights.find(({ device_id }) => device_id === device.id);
	const down = own ? rowsOf(own) : 1;
	if (!own || down <= 1) return strip;

	const { segments, config } = own;
	const total = totalOf(segments);
	const repeats = config.mapping === 'copy' && segments.length > 1;
	if (repeats || total % down) return strip;
	const leds = segments.flatMap((segment) =>
		segment.device_id === device.id
			? ledsOf(segment)
			: Array<undefined>(lengthOf(segment)).fill(undefined)
	);
	const inPlace = leds.filter((led) => led !== undefined);
	const placed = new Set(inPlace);
	const hasEachOnce = placed.size === device.pixels && inPlace.length === device.pixels;
	return hasEachOnce ? { across: total / down, down, leds } : strip;
}

/**
 * Where to find the LED of each place in a preview of the device, which has them in the order of the
 * wire: center_offset lets that begin at another LED. Undefined when the preview is right as it is.
 */
export function wireOf(
	{ leds }: Grid,
	{ pixels, config }: Pick<Device, 'pixels' | 'config'>
): (number | undefined)[] | undefined {
	const offset = Number(config.center_offset ?? 0) % pixels;
	const wire = leds.map((led) =>
		led === undefined ? undefined : (led + offset + pixels) % pixels
	);
	return wire.every((led, place) => led === place) ? undefined : wire;
}

/** LedFx makes a preview smaller that has more rows or columns than this. */
const MOST_COLUMNS = 65_535;

/**
 * In how many rows LedFx has to send a device so that each of its LEDs comes as it is: one, or for a
 * very large device the fewest that it fills.
 */
export function rowsForEveryLed(pixels: number): number {
	for (let rows = 1; rows <= MOST_COLUMNS; rows++) {
		if (pixels % rows === 0 && pixels / rows <= MOST_COLUMNS) return rows;
	}
	return 1;
}

/** What goes on without a break, of the numbers from 0 to before count. */
function stretchesOf(count: number, has: (at: number) => boolean): Stretch[] {
	const found: Stretch[] = [];
	for (let at = 0; at < count; at++) {
		if (!has(at)) continue;
		const last = found.at(-1);
		if (last?.end === at - 1) last.end = at;
		else found.push({ start: at, end: at });
	}
	return found;
}

/** What a light has without a break, of the LEDs of a strip or of the rows of a matrix. */
export function stretchesIn({ across, down }: Grid, places: ReadonlySet<number>): Stretch[] {
	if (down === 1) return stretchesOf(across, (place) => places.has(place));
	// Any of its places: a row can begin without an LED.
	const rows = new Set([...places].map((place) => Math.floor(place / across)));
	return stretchesOf(down, (row) => rows.has(row));
}

/** Nobody reads more ranges than this: then it is how many LEDs there are. */
const MOST_STRETCHES = 3;

export function whereOf(grid: Grid, places: ReadonlySet<number>): Where {
	const { across, down, leds } = grid;
	const many: Where = { kind: 'many', count: places.size };
	if (down === 1) {
		const stretches = stretchesIn(grid, places);
		return stretches.length <= MOST_STRETCHES ? { kind: 'leds', stretches } : many;
	}
	const rowOf = (place: number) => Math.floor(place / across);
	const columnOf = (place: number) => place % across;
	const inRow = new Set([...places].map(rowOf));
	const inColumn = new Set([...places].map(columnOf));
	/** Whether the light has every LED there. */
	const hasAll = (isThere: (place: number) => boolean) =>
		leds.every((led, place) => led === undefined || places.has(place) || !isThere(place));

	const rows = stretchesIn(grid, places);
	const columns = stretchesOf(across, (column) => inColumn.has(column));
	if (rows.length <= MOST_STRETCHES && hasAll((place) => inRow.has(rowOf(place)))) {
		return { kind: 'rows', stretches: rows };
	}
	if (columns.length <= MOST_STRETCHES && hasAll((place) => inColumn.has(columnOf(place)))) {
		return { kind: 'columns', stretches: columns };
	}
	const isBlock =
		rows.length === 1 &&
		columns.length === 1 &&
		hasAll((place) => inRow.has(rowOf(place)) && inColumn.has(columnOf(place)));
	if (!isBlock) return many;
	return { kind: 'block', rows: rows[0]!, columns: columns[0]! };
}

/**
 * Which part of a light a device is, if other devices have LEDs of that light too. Nothing if each of
 * them shows the whole light.
 */
export function partOf({ id, pixels }: Shared, light: Virtual): Where | undefined {
	const { segments, config } = light;
	const isElsewhere = segments.some(({ device_id }) => device_id !== id && device_id !== GAP);
	if (!isElsewhere || config.mapping === 'copy') return undefined;

	const total = totalOf(segments);
	const down = Math.min(rowsOf(light), total);
	const across = Math.floor(total / down);
	const places = segments
		.flatMap((segment) => ledsOf(segment).map((led) => ({ led, device: segment.device_id })))
		.slice(0, across * down); // LedFx leaves out what doesn't fill a row
	const leds = places.map(({ device }, place) => (device === GAP ? undefined : place));
	const here = new Set(
		range(places.length).filter((place) => {
			const { led, device } = places[place]!;
			return device === id && led < pixels;
		})
	);
	return here.size > 0 ? whereOf({ across, down, leds }, here) : undefined;
}

/**
 * What each light uses, in the order of the device, and first the lights that have all of it. The
 * device's own light has all of it too, and is only among them if hasOwn says so: while it is off,
 * that says nothing about the others.
 */
export function usesOf(
	device: Shared,
	grid: Grid,
	lights: readonly Virtual[],
	hasOwn: boolean
): Use[] {
	const first = ({ places: [place = 0] }: Use) => place; // they are in order
	return lights
		.map((light) => {
			const leds = ledsOn(device, light);
			const places = new Set(
				range(grid.leds.length).filter((place) => leds.has(grid.leds[place] ?? -1))
			);
			const isWhole = leds.size === device.pixels;
			return { light, places, where: whereOf(grid, places), isWhole };
		})
		.filter(({ places }) => places.size > 0)
		.filter(({ light, isWhole }) => light.device_id !== device.id || hasOwn || !isWhole)
		.toSorted((a, b) => Number(b.isWhole) - Number(a.isWhole) || first(a) - first(b));
}

/** The places that no light uses. Where there is no LED, nothing is missing. */
export const unusedOf = ({ leds }: Grid, uses: readonly Use[]): ReadonlySet<number> =>
	new Set(
		range(leds.length).filter(
			(place) => leds[place] !== undefined && !uses.some(({ places }) => places.has(place))
		)
	);

const both = (a: Use, b: Use) => new Set([...a.places].filter((place) => b.places.has(place)));

/** Pairs of lights on the same LEDs, which can't be on at once. */
export const pairsOf = (uses: readonly Use[]) =>
	uses.flatMap((a, i) =>
		uses
			.slice(i + 1)
			.map((b) => ({ a, b, places: both(a, b) }))
			.filter(({ places }) => places.size > 0)
	);

/** Lights on the same LEDs lie in lanes beside each other. */
export function lanesOf(uses: readonly Use[]): Use[][] {
	const lanes: Use[][] = [];
	for (const use of uses) {
		const free = lanes.find((lane) => lane.every((other) => both(use, other).size === 0));
		if (free) free.push(use);
		else lanes.push([use]);
	}
	return lanes;
}
