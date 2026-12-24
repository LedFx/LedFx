// Gradients as CSS text, the way LedFx keeps them, and as colors at places, the way people edit them.

export interface Stop {
	/** #rrggbb */
	color: string;
	/** 0 to 100 */
	at: number;
}

/** Whether CSS is a gradient and not a color. */
export const isGradient = (css: string) => css.includes('gradient(');

/** A CSS color as #rrggbb. Undefined for one by name. */
export function hexOf(css: string): string | undefined {
	const hex = /^#([\da-f]{3}|[\da-f]{6})(?:[\da-f]{2})?$/i.exec(css.trim())?.[1]?.toLowerCase();
	if (hex) return `#${hex.length === 3 ? hex.replaceAll(/./g, '$&$&') : hex}`;
	const parts = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec(css.trim())?.slice(1);
	return parts && hexFrom(parts.map(Number));
}

/** The stops of a linear gradient. Undefined for anything else, and for colors by name. */
export function parseGradient(css: string): Stop[] | undefined {
	const inside = /^linear-gradient\((.*)\)$/is.exec(css.trim())?.[1];
	if (!inside) return undefined;
	const parts = inside.split(/,(?![^(]*\))/).map((part) => part.trim());
	if (/^(-?[\d.]+deg|to )/i.test(parts[0]!)) parts.shift();
	const stops = parts.map((part, i) => {
		const [, color = part, at] = /^(.*?)\s+(-?[\d.]+)%$/.exec(part) ?? [];
		return { color: hexOf(color)!, at: at ? Number(at) : (i / (parts.length - 1)) * 100 };
	});
	return stops.length > 1 && stops.every(({ color }) => color) ? stops : undefined;
}

export function formatGradient(stops: Stop[]): string {
	// Rounded: a very small number would be written as 1e-7, which isn't read back.
	const parts = sorted(stops).map(
		({ color, at }) => `rgb(${channels(color).join(', ')}) ${+at.toFixed(2)}%`
	);
	return `linear-gradient(90deg, ${parts.join(', ')})`;
}

/** The color the gradient has at a place. */
export function colorAt(stops: Stop[], at: number): string {
	const all = sorted(stops);
	const after = all.find((stop) => stop.at >= at) ?? all.at(-1)!;
	const before = all.findLast((stop) => stop.at <= at) ?? all[0]!;
	const share = after.at === before.at ? 0 : (at - before.at) / (after.at - before.at);
	const to = channels(after.color);
	return hexFrom(channels(before.color).map((from, i) => from + (to[i]! - from) * share));
}

/** The middle of the widest space between two stops. */
export function widestGap(stops: Stop[]): number {
	const places = sorted(stops).map(({ at }) => at);
	const gaps = places
		.slice(1)
		.map((at, i) => ({ size: at - places[i]!, middle: (at + places[i]!) / 2 }));
	return Math.round(gaps.toSorted((a, b) => b.size - a.size)[0]!.middle);
}

const sorted = (stops: Stop[]) => stops.toSorted((a, b) => a.at - b.at);
const channels = (hex: string) => [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));
const hexFrom = (values: number[]) =>
	`#${values.map((value) => Math.min(255, Math.round(value)).toString(16).padStart(2, '0')).join('')}`;
