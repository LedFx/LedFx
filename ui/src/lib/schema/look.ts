// What an effect's settings look like. For any effect: only the kinds of its fields matter.
import type { Settings } from '$lib/api/types';
import type { Field } from './fields';

/**
 * The colours an effect shows with these settings: its gradient, or else its colours side by side.
 * Undefined when it has neither, so that its picture says more.
 */
export function colorsOf(
	fields: Field[],
	settings: Settings
): { gradient: string } | { colors: string[] } | undefined {
	const values = (kind: Field['kind']) =>
		fields
			.filter((field) => field.kind === kind)
			.map((field) => settings[field.key] ?? field.default)
			.filter((value): value is string => typeof value === 'string' && value !== '');

	const [gradient] = values('gradient');
	if (gradient) return { gradient };
	// Black is mostly a background, and says nothing about the effect.
	const colors = values('color').filter((color) => !/^(#0{3,8}|black)$/i.test(color));
	return colors.length > 0 ? { colors } : undefined;
}
