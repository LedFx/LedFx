// What somebody does to a layout.
import type { DeviceId } from '$lib/api/types';
import {
	ledsOf,
	SIMPLEST,
	type Block,
	type Corner,
	type Layout,
	type Mark,
	type Wiring
} from './layout';

const TURNED: Record<Corner, Corner> = {
	'top-left': 'top-right',
	'top-right': 'bottom-right',
	'bottom-right': 'bottom-left',
	'bottom-left': 'top-left'
};

/** Turns a block a quarter to the right. */
export function turn(block: Block): Block {
	const { across, down, wiring, marks, drawn } = block;
	const moved = (place: number) => (place % across) * down + down - 1 - Math.floor(place / across);
	const turned: (number | undefined)[] | undefined = drawn && Array(drawn.length).fill(undefined);
	drawn?.forEach((led, place) => (turned![moved(place)] = led));
	return {
		...block,
		across: down,
		down: across,
		wiring: {
			corner: TURNED[wiring.corner],
			along: wiring.along === 'rows' ? 'columns' : 'rows',
			zigzag: wiring.zigzag
		},
		marks: Object.fromEntries(
			Object.entries(marks).map(([place, mark]) => [moved(Number(place)), mark])
		),
		drawn: turned
	};
}

/**
 * Gives a block another size. If it had all LEDs of its device from its first on, it still does: a strip
 * of 256 that gets 16 across is 16 down.
 */
export function resize(
	block: Block,
	{ across, down }: { across?: number; down?: number },
	count: number | undefined
): Block {
	const left = (count ?? 0) - block.first;
	const hadAll = left > 0 && block.across * block.down >= left;
	const fill = (one: number) => Math.max(1, Math.ceil(left / one));
	return {
		...block,
		across: across ?? (hadAll ? fill(down!) : block.across),
		down: down ?? (hadAll ? fill(across!) : block.down),
		marks: {}
	};
}

/** Cuts off what is empty around the blocks. */
export function fit({ blocks }: Pick<Layout, 'blocks'>): Layout {
	const left = Math.min(...blocks.map(({ x }) => x));
	const top = Math.min(...blocks.map(({ y }) => y));
	const moved = blocks.map((block) => ({ ...block, x: block.x - left, y: block.y - top }));
	return { ...extent(moved), blocks: moved };
}

/** The size that the blocks need. */
const extent = (blocks: Block[]) => ({
	across: Math.max(1, ...blocks.map(({ x, across }) => x + across)),
	down: Math.max(1, ...blocks.map(({ y, down }) => y + down))
});

/** Gives the picture the size its blocks need. Empty edges that it had before stay. */
export function sized(before: Layout, blocks: Block[]): Layout {
	const [had, needs] = [extent(before.blocks), extent(blocks)];
	const side = (key: 'across' | 'down') =>
		before[key] > had[key] ? Math.max(before[key], needs[key]) : needs[key];
	return { across: side('across'), down: side('down'), blocks };
}

/** Puts a block in the place of one. If it is larger, those beside and below it make room. */
export function swap(blocks: Block[], at: number, block: Block): Block[] {
	const old = blocks[at]!;
	const wider = Math.max(0, block.across - old.across);
	const higher = Math.max(0, block.down - old.down);
	return blocks.map((other, i) => {
		if (i === at) return block;
		const isBelow = other.y >= old.y + old.down && other.x < block.x + block.across;
		const isBeside = other.x >= old.x + old.across && other.y < old.y + old.down;
		return {
			...other,
			x: isBeside ? other.x + wider : other.x,
			y: isBelow && other.x + other.across > block.x ? other.y + higher : other.y
		};
	});
}

/** Marks places of a block, or without a mark puts their LEDs back. */
export function mark(block: Block, places: number[], as: Mark | undefined): Block {
	if (block.drawn) {
		// Nobody knows which LED was there, so there is no way back but undo.
		const chosen = new Set(as && places);
		return { ...block, drawn: block.drawn.map((led, at) => (chosen.has(at) ? undefined : led)) };
	}
	const marks = { ...block.marks };
	for (const place of places) {
		if (as) marks[place] = as;
		else delete marks[place];
	}
	return { ...block, marks };
}

/** The places in the rectangle between two of a block. */
export function placesBetween(
	{ across }: Pick<Block, 'across'>,
	a: { column: number; row: number },
	b: { column: number; row: number }
): number[] {
	const [left, right] = [Math.min(a.column, b.column), Math.max(a.column, b.column)];
	const [top, bottom] = [Math.min(a.row, b.row), Math.max(a.row, b.row)];
	const places: number[] = [];
	for (let row = top; row <= bottom; row++) {
		for (let column = left; column <= right; column++) places.push(row * across + column);
	}
	return places;
}

export interface Available {
	id: DeviceId;
	pixels: number;
	/** What LedFx knows of its shape. */
	rows?: number;
	/** With rows: the grid of its first LEDs. More can come after it. */
	columns?: number;
}

/** Fewer than this in a square, and it is likelier a strip. */
const SMALLEST_PANEL = 64;

/** The likeliest shape of a device: what LedFx knows, or a square panel, or else a strip. */
export function guess({ id, pixels, rows = 1, columns }: Available, first = 0): Block {
	const left = pixels - first;
	const side = Math.sqrt(left);
	const down = rows > 1 ? rows : Number.isInteger(side) && left >= SMALLEST_PANEL ? side : 1;
	return {
		device: id,
		first,
		x: 0,
		y: 0,
		across: (first === 0 && columns) || Math.ceil(left / down),
		down,
		wiring: SIMPLEST,
		marks: {}
	};
}

/** Puts devices on a picture to start with: panels side by side, and strips below each other. */
export function arrange(devices: Available[]): Layout {
	const blocks = devices.map((device) => guess(device));
	const arePanels = blocks.every(({ down }) => down > 1);
	let next = 0;
	for (const block of blocks) {
		block[arePanels ? 'x' : 'y'] = next;
		next += arePanels ? block.across : block.down;
	}
	return { ...extent(blocks), blocks };
}

/** The first LED of a device that no block uses. */
export function firstFree(
	blocks: Block[],
	{ id, pixels }: Pick<Available, 'id' | 'pixels'>
): number {
	return Math.max(
		0,
		...blocks.filter(({ device }) => device === id).map((block) => ledsOf(block, pixels).next)
	);
}

export type Side = 'top' | 'right' | 'bottom' | 'left';
export interface Frame {
	counts: Record<Side, number>;
	/** Where the first LED is. */
	corner: Corner;
	clockwise: boolean;
}

/** The side that starts in a corner, going clockwise. */
const CLOCKWISE: Side[] = ['top', 'right', 'bottom', 'left'];
const STARTS: Record<Corner, number> = {
	'top-left': 0,
	'top-right': 1,
	'bottom-right': 2,
	'bottom-left': 3
};

/** A strip around something, such as a screen or a window: up to four blocks, with a hole between them. */
export function around(
	{ device, first }: Pick<Block, 'device' | 'first'>,
	{ counts, corner, clockwise }: Frame
): Block[] {
	const inner = Math.max(counts.top, counts.bottom);
	const high = Math.max(counts.left, counts.right);
	const left = counts.left ? 1 : 0;
	const top = counts.top ? 1 : 0;
	const middle = (space: number, count: number) => Math.floor((space - count) / 2);
	const where: Record<Side, { x: number; y: number }> = {
		top: { x: left + middle(inner, counts.top), y: 0 },
		bottom: { x: left + middle(inner, counts.bottom), y: top + high },
		left: { x: 0, y: top + middle(high, counts.left) },
		right: { x: left + inner, y: top + middle(high, counts.right) }
	};
	const start = STARTS[corner];
	// The other way round, the side before the corner comes first.
	const sides = CLOCKWISE.map((_, i) => CLOCKWISE[(clockwise ? start + i : start + 7 - i) % 4]!);
	let next = first;
	return sides
		.filter((side) => counts[side] > 0)
		.map((side) => {
			const isAcross = side === 'top' || side === 'bottom';
			const isForward = (side === 'top' || side === 'right') === clockwise;
			const wiring: Wiring = {
				corner: isForward ? 'top-left' : isAcross ? 'top-right' : 'bottom-left',
				along: isAcross ? 'rows' : 'columns',
				zigzag: false
			};
			const block: Block = {
				device,
				first: next,
				...where[side],
				across: isAcross ? counts[side] : 1,
				down: isAcross ? 1 : counts[side],
				wiring,
				marks: {}
			};
			next += counts[side];
			return block;
		});
}
