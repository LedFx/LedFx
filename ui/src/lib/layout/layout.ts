// Where the LEDs of a light are, as somebody sees them from the front: a grid of places, and blocks of
// LEDs on it. LedFx has one list of segments instead, which goes along the rows from the top left. Only
// that list is stored: blocks() finds the blocks in it again.
import { GAP, type DeviceId, type Segment, type Virtual } from '$lib/api/types';

/** 1 for a strip. */
export const rowsOf = ({ config }: Pick<Virtual, 'config'>) => Number(config.rows ?? 1);

export const CORNERS = ['top-left', 'top-right', 'bottom-left', 'bottom-right'] as const;
export type Corner = (typeof CORNERS)[number];

/** How the wire goes through a block. */
export interface Wiring {
	/** Where its first LED is. */
	corner: Corner;
	along: 'rows' | 'columns';
	/** Each line starts where the one before it ended. */
	zigzag: boolean;
}

/** A place without a light in it. "none": there is no LED. "dark": there is one, which stays dark. */
export type Mark = 'none' | 'dark';

export interface Block {
	device: DeviceId;
	/** Its first LED on the device. Like LedFx, this counts from 0. */
	first: number;
	x: number;
	y: number;
	across: number;
	down: number;
	wiring: Wiring;
	/** By place: along the rows of the block, from its top left. */
	marks: Readonly<Record<number, Mark>>;
	/** The LED in each place, when no wiring explains them. */
	drawn?: readonly (number | undefined)[];
}

export interface Layout {
	across: number;
	down: number;
	blocks: Block[];
}

/** LedFx takes no more in one light. */
export const MOST_SEGMENTS = 4096;

export const SIMPLEST: Wiring = { corner: 'top-left', along: 'rows', zigzag: false };
const WIRINGS: Wiring[] = [false, true].flatMap((zigzag) =>
	(['rows', 'columns'] as const).flatMap((along) =>
		CORNERS.map((corner) => ({ corner, along, zigzag }))
	)
);

type Size = Pick<Block, 'across' | 'down'>;

export const isLine = ({ across, down }: Size) => across === 1 || down === 1;

/** A few LEDs of a line, to draw its wiring with. Nothing for a panel, which has its own picture. */
export function sampleOf(size: Size): Partial<Size> {
	if (!isLine(size)) return {};
	return size.down === 1 ? { across: 6, down: 1 } : { across: 1, down: 6 };
}

type Stretch = Pick<Segment, 'start' | 'end'>;

/** How many LEDs a segment has: its end is one of them. */
export const lengthOf = ({ start, end }: Stretch) => end - start + 1;
export const totalOf = (segments: readonly Stretch[]) =>
	segments.reduce((sum, each) => sum + lengthOf(each), 0);

/** The places of a block in the order of the wire. */
export function wireOrder({ across, down }: Size, { corner, along, zigzag }: Wiring): number[] {
	const length = along === 'rows' ? across : down;
	const fromRight = corner.endsWith('right');
	const fromBottom = corner.startsWith('bottom');
	return Array.from({ length: across * down }, (_, step) => {
		const line = Math.floor(step / length);
		const at = zigzag && line % 2 ? length - 1 - (step % length) : step % length;
		const [column, row] = along === 'rows' ? [at, line] : [line, at];
		return (
			(fromBottom ? down - 1 - row : row) * across + (fromRight ? across - 1 - column : column)
		);
	});
}

/** The LED in each place of a block, and the one after its last. count: how many the device has. */
export function ledsOf(block: Block, count = Infinity) {
	const { first, marks, drawn } = block;
	if (drawn) return { leds: drawn, next: Math.max(-1, ...drawn.map((led) => led ?? -1)) + 1 };
	const leds: (number | undefined)[] = Array(block.across * block.down).fill(undefined);
	let next = first;
	for (const place of wireOrder(block, block.wiring)) {
		if (marks[place] === 'none' || next >= count) continue;
		if (!marks[place]) leds[place] = next;
		next++;
	}
	return { leds, next };
}

export interface Led {
	block: number;
	led: number;
}

/** What is in each place of the picture, and the pairs of blocks that want the same place. */
export function pictureOf(layout: Layout, countOf: (device: DeviceId) => number | undefined) {
	const places: (Led | undefined)[] = Array(layout.across * layout.down).fill(undefined);
	const collisions = new Set<string>();
	layout.blocks.forEach((block, index) => {
		const { leds } = ledsOf(block, countOf(block.device));
		leds.forEach((led, place) => {
			if (led === undefined) return;
			const x = block.x + (place % block.across);
			const at = (block.y + Math.floor(place / block.across)) * layout.across + x;
			const other = places[at];
			if (other) collisions.add(`${other.block} ${index}`);
			places[at] = { block: index, led };
		});
	});
	return { places, collisions: [...collisions].map((pair) => pair.split(' ').map(Number)) };
}

/** An SVG path over places that have something in common: a rectangle for each stretch in a row. */
export function pathOver({ across, down }: Size, has: (place: number) => boolean): string {
	let path = '';
	for (let row = 0; row < down; row++) {
		for (let column = 0; column < across; column++) {
			const from = column;
			while (column < across && has(row * across + column)) column++;
			if (column > from) path += `M${from} ${row}h${column - from}v1h${from - column}z`;
		}
	}
	return path;
}

/** Pairs of blocks that use the same LED. */
export function sharedLeds(
	blocks: Block[],
	countOf: (device: DeviceId) => number | undefined
): number[][] {
	const ranges = blocks.map((block) => {
		const { leds, next } = ledsOf(block, countOf(block.device));
		return { leds, first: block.first, next };
	});
	return blocks.flatMap((block, a) =>
		blocks.flatMap((other, b) => {
			const [one, two] = [ranges[a]!, ranges[b]!];
			// Most have nothing in common, and that is quick to see.
			const mayShare =
				a < b && block.device === other.device && one.first < two.next && two.first < one.next;
			if (!mayShare) return [];
			const used = new Set(one.leds);
			return two.leds.some((led) => led !== undefined && used.has(led)) ? [[a, b]] : [];
		})
	);
}

/** What LedFx stores. Places without an LED become gaps. */
export const toSegments = (layout: Layout, countOf: (device: DeviceId) => number | undefined) =>
	segmentsOf(layout, pictureOf(layout, countOf).places);

/** The same, for a picture that is there already. */
export function segmentsOf(layout: Layout, places: (Led | undefined)[]): Segment[] {
	const segments: Segment[] = [];
	/** 1 or -1 once the segment has a direction. */
	let step = 0;
	let last = 0;
	for (const place of places) {
		const device_id = place ? layout.blocks[place.block]!.device : GAP;
		const current = segments.at(-1);
		if (current?.device_id === device_id) {
			const led = place ? place.led : last + 1;
			const by = led - last;
			if (Math.abs(by) === 1 && (step === 0 || step === by)) {
				step = by;
				last = led;
				if (by > 0) current.end = led;
				else current.start = led;
				current.invert = by < 0;
				continue;
			}
		}
		last = place?.led ?? 0;
		step = 0;
		segments.push({ device_id, start: last, end: last, invert: false });
	}
	return segments;
}

interface Cell {
	x: number;
	y: number;
	led: number;
}

/** The blocks in what LedFx stores. */
export function fromSegments(segments: readonly Segment[], rows: number): Layout {
	const total = totalOf(segments);
	const down = Math.min(Math.max(1, rows), Math.max(1, total));
	// LedFx leaves out what doesn't fill a row.
	const across = Math.max(1, Math.floor(total / down));
	const devices = new Map<DeviceId, Cell[]>();
	let at = 0;
	for (const { device_id, start, end, invert } of segments) {
		for (let i = 0; i <= end - start; i++, at++) {
			if (device_id === GAP || at >= across * down) continue;
			if (!devices.has(device_id)) devices.set(device_id, []);
			const led = invert ? end - i : start + i;
			devices.get(device_id)!.push({ x: at % across, y: Math.floor(at / across), led });
		}
	}
	const blocks = [...devices].flatMap(([device, cells]) => findBlocks(device, cells));
	return { across, down, blocks };
}

/** Many blocks of a device, or tiny ones, are nothing to work with: then it is one that somebody drew. */
const MOST_BLOCKS = 24;
const FEWEST_LEDS = 3;

function findBlocks(device: DeviceId, cells: Cell[]): Block[] {
	const box = boxOf(cells);
	if (cells.length * 2 >= box.across * box.down) {
		const whole = explain(device, cells);
		if (whole) return [whole];
	}
	const groups = panels(lines([...cells].sort((a, b) => a.led - b.led)));
	const blocks = groups.map((group) => explain(device, group));
	const areUseful = blocks.length <= MOST_BLOCKS && cells.length >= blocks.length * FEWEST_LEDS;
	if (areUseful && blocks.every((block) => block !== undefined)) return blocks;

	const drawn: (number | undefined)[] = Array(box.across * box.down).fill(undefined);
	for (const { x, y, led } of cells) drawn[(y - box.y) * box.across + x - box.x] = led;
	return [{ device, first: 0, ...box, wiring: SIMPLEST, marks: {}, drawn }];
}

function boxOf(cells: Cell[]) {
	let [left, top, right, bottom] = [Infinity, Infinity, 0, 0];
	for (const { x, y } of cells) {
		left = Math.min(left, x);
		top = Math.min(top, y);
		right = Math.max(right, x);
		bottom = Math.max(bottom, y);
	}
	return { x: left, y: top, across: right - left + 1, down: bottom - top + 1 };
}

/** The wiring that has these LEDs in these places, with the fewest that stay dark. */
function explain(device: DeviceId, cells: Cell[]): Block | undefined {
	const box = boxOf(cells);
	const ledAt = new Map(cells.map(({ x, y, led }) => [(y - box.y) * box.across + x - box.x, led]));
	let best: Block | undefined;
	let fewest = Infinity;
	for (const wiring of WIRINGS) {
		if (!isUseful(wiring, box)) continue;
		const marks: Record<number, Mark> = {};
		let empty: number[] = [];
		let first: number | undefined;
		let last = 0;
		let dark = 0;
		const isRight = wireOrder(box, wiring).every((place) => {
			const led = ledAt.get(place);
			if (led === undefined) return empty.push(place);
			// LEDs that the wire has between this one and the last are there, in the dark.
			const between = first === undefined ? 0 : led - last - 1;
			if (between < 0 || between > empty.length) return false;
			empty.forEach((each, i) => (marks[each] = i < between ? 'dark' : 'none'));
			empty = [];
			first ??= led;
			last = led;
			dark += between;
			return true;
		});
		if (!isRight || dark >= fewest) continue;
		for (const place of empty) marks[place] = 'none';
		fewest = dark;
		best = { device, first: first!, ...box, wiring, marks };
	}
	return best;
}

/** A single line has two ends, and nothing else to choose. */
export function isUseful({ corner, along, zigzag }: Wiring, { across, down }: Size): boolean {
	if (!isLine({ across, down })) return true;
	return down === 1
		? along === 'rows' && !zigzag && corner.startsWith('top')
		: along === 'columns' && !zigzag && corner.endsWith('left');
}

/** Pieces of the wire that go straight on. */
function lines(cells: Cell[]): Cell[][] {
	const found: Cell[][] = [];
	for (const cell of cells) {
		const line = found.at(-1);
		const last = line?.at(-1);
		const before = line?.at(-2);
		const follows =
			last &&
			cell.led === last.led + 1 &&
			Math.abs(cell.x - last.x) + Math.abs(cell.y - last.y) === 1 &&
			(!before || (cell.x - last.x === last.x - before.x && cell.y - last.y === last.y - before.y));
		if (follows) line!.push(cell);
		else found.push([cell]);
	}
	return found;
}

/** Lines side by side, joined into rectangles. */
function panels(all: Cell[][]): Cell[][] {
	const found: Cell[][][] = [];
	for (const line of all) {
		const panel = found.at(-1);
		if (panel && continues(panel, line)) panel.push(line);
		else found.push([line]);
	}
	return found.map((panel) => panel.flat());
}

function continues(panel: Cell[][], line: Cell[]): boolean {
	const last = panel.at(-1)!;
	const before = panel.at(-2);
	if (line.length !== last.length || line.length === 1) return false;
	const by = offset(last, line);
	if (!by) return false;
	const earlier = before && offset(before, last);
	return !earlier || (earlier.x === by.x && earlier.y === by.y && earlier.isTurned === by.isTurned);
}

/** From one line to the next beside it, if it is that. */
function offset(a: Cell[], b: Cell[]) {
	const [from, to] = [boxOf(a), boxOf(b)];
	const isAcross = from.down === 1;
	const isBeside =
		from.across === to.across &&
		from.down === to.down &&
		(isAcross ? from.x === to.x : from.y === to.y) &&
		Math.abs(isAcross ? to.y - from.y : to.x - from.x) === 1;
	const start = (line: Cell[], box: { x: number; y: number }) =>
		line[0]!.x === box.x && line[0]!.y === box.y;
	return (
		isBeside && {
			x: to.x - from.x,
			y: to.y - from.y,
			isTurned: start(a, from) !== start(b, to)
		}
	);
}
