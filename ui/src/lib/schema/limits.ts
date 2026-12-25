import { m } from '$lib/paraglide/messages.js';
import { getLocale } from '$lib/paraglide/runtime.js';
import { toShown, withUnit } from './percent';

/** Why a number can't be saved, when it is outside what its setting takes. */
export function outsideLimits(
	value: unknown,
	{ min, max, percentOf }: { min?: number; max?: number; percentOf?: number }
): string | undefined {
	if (typeof value !== 'number') return;
	const shown = (limit: number) =>
		withUnit(
			toShown(limit, percentOf).toLocaleString(getLocale(), { maximumFractionDigits: 20 }),
			percentOf
		);
	const isLow = min !== undefined && value < min;
	const isHigh = max !== undefined && value > max;
	if (!isLow && !isHigh) return;
	if (min === undefined) return m.limits_at_most({ max: shown(max!) });
	if (max === undefined) return m.limits_at_least({ min: shown(min) });
	return m.limits_between({ min: shown(min), max: shown(max) });
}
