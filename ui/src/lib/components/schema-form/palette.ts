import type { Swatch, Virtual } from '$lib/api/types';

/** The saved one that a setting refers to by its id, or else one that looks the same. */
export function swatchOf(value: unknown, saved: Swatch[]): Swatch | undefined {
	if (typeof value !== 'string') return undefined;
	const css = value.toLowerCase();
	return (
		saved.find(({ id }) => id === value) ?? saved.find((each) => each.css.toLowerCase() === css)
	);
}

/** The CSS of a value that is either CSS or the id of a saved one. */
export function cssOf(value: unknown, saved: Swatch[]): string {
	return swatchOf(value, saved)?.css ?? (typeof value === 'string' ? value : '');
}

/** The lights whose effect holds the id of a saved one: they change when it does. */
export function lightsWith(id: string, lights: Virtual[]): Virtual[] {
	return lights.filter(({ effect }) => effect && Object.values(effect.config).includes(id));
}

/** A saved colour or gradient as a CSS background. */
export function backgroundOf(css: string): string | undefined {
	return cssGradient(css) ?? cssStripes([css]);
}

/** Colours side by side, as a CSS background. */
export function cssStripes(colors: string[]): string | undefined {
	const plain = colors.filter((color) =>
		/^(#[\da-f]{3,8}|[a-z]+|rgba?\([\d\s.,%]+\))$/i.test(color)
	);
	if (plain.length === 0) return undefined;
	const stops = plain.map(
		(color, i) => `${color} ${(i / plain.length) * 100}% ${((i + 1) / plain.length) * 100}%`
	);
	return `linear-gradient(90deg, ${stops.join(', ')})`;
}

/** The text as a CSS background, if it is a plain gradient. It comes from a config that others write. */
export function cssGradient(text: string): string | undefined {
	const isGradient = /^(linear|radial|conic)-gradient\((?:[^;(){}]|\([^;(){}]*\))*\)$/.test(text);
	return isGradient && !text.includes('url') ? text : undefined;
}
