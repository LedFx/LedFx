// Cutting a light into parts, one after another in the light's own order: the order of its segments,
// each backwards when it is inverted (ledfx/virtuals.py). A matrix goes along its rows from the top,
// so it is cut between rows.
import { GAP, type Segment, type Settings, type Virtual } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';
import { lengthOf, sharedLeds, totalOf, type Block } from './layout';

export interface Plan {
	/** Where it can be cut: between LEDs, or between the rows of a matrix. */
	unit: 'LED' | 'row';
	units: number;
	/** How many places of the light one of these takes. */
	width: number;
}

type Light = Pick<Virtual, 'segments' | 'config'>;

export const ledsIn = (segments: Segment[]) =>
	totalOf(segments.filter(({ device_id }) => device_id !== GAP));

/** Undefined for a light with nothing to split, and a reason for one that can't be. */
export function planOf(
	{ segments, config }: Light,
	isGone: (segment: Segment) => boolean
): Plan | { reason: string } | undefined {
	if (ledsIn(segments) < 2) return undefined;
	const rows = Number(config.rows ?? 1);
	if (segments.some(isGone)) return { reason: m.split_missing_device() };
	if (usesTwice(segments)) return { reason: m.split_uses_twice() };
	if (rows <= 1) return { unit: 'LED', units: totalOf(segments), width: 1 };
	if (config.mapping === 'copy' && segments.length > 1) return { reason: m.split_repeats_matrix() };
	if (totalOf(segments) % rows) return { reason: m.split_uneven_rows() };
	return { unit: 'row', units: rows, width: totalOf(segments) / rows };
}

function usesTwice(segments: Segment[]): boolean {
	const blocks = segments
		.filter(({ device_id }) => device_id !== GAP)
		.map((each) => ({
			device: each.device_id,
			first: each.start,
			across: lengthOf(each),
			down: 1,
			x: 0,
			y: 0,
			wiring: { corner: 'top-left', along: 'rows', zigzag: false },
			marks: {}
		})) as Block[];
	return sharedLeds(blocks, () => undefined).length > 0;
}

/** The places of a light from one to before another, as segments. */
export function cut(segments: Segment[], from: number, to: number): Segment[] {
	let at = 0;
	return segments.flatMap((segment) => {
		const length = lengthOf(segment);
		const first = Math.max(0, from - at);
		const after = Math.min(length, to - at);
		at += length;
		if (first >= after) return [];
		const { start, end, invert } = segment;
		return [
			invert
				? { ...segment, start: end - after + 1, end: end - first }
				: { ...segment, start: start + first, end: start + after - 1 }
		];
	});
}

/** A border is the number of units before it. */
export const evenBorders = (units: number, count: number) =>
	Array.from({ length: count - 1 }, (_, i) => Math.round(((i + 1) * units) / count));

export const lengthsOf = (borders: number[], units: number) =>
	[...borders, units].map((end, i) => end - (borders[i - 1] ?? 0));

/** It stops one short of its neighbours, so that every part keeps something. */
export function moveBorder(borders: number[], at: number, to: number, units: number): number[] {
	const low = (borders[at - 1] ?? 0) + 1;
	const high = (borders[at + 1] ?? units) - 1;
	return borders.map((border, i) =>
		i === at ? Math.min(high, Math.max(low, Math.round(to))) : border
	);
}

/** Takes from the part after it, or for the last part from the one before. */
export function setLength(
	borders: number[],
	part: number,
	length: number,
	units: number
): number[] {
	return part < borders.length
		? moveBorder(borders, part, (borders[part - 1] ?? 0) + length, units)
		: moveBorder(borders, part - 1, units - length, units);
}

export interface Part {
	config: Settings;
	segments: Segment[];
}

/** What each part is made of: the light's settings, and its slice of the segments. */
export function partsOf(light: Light, { width }: Plan, borders: number[]): Part[] {
	const ends = [...borders, totalOf(light.segments) / width];
	return ends.map((end, i) => {
		const start = ends[i - 1] ?? 0;
		const segments = cut(light.segments, start * width, end * width);
		const config: Settings = { ...light.config };
		if (Number(light.config.rows ?? 1) > 1) {
			config.rows = end - start;
			// LedFx turns only a matrix.
			if (end - start === 1) config.rotate = 0;
		}
		return { config, segments };
	});
}
