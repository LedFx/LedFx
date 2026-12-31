import { expect, test } from 'vitest';
import { outsideLimits } from './limits';
import { withUnit } from './percent';
import { m } from '$lib/paraglide/messages.js';

test('says what a number has to be, only when it is outside the limits', () => {
	const limits = { min: 0.5, max: 10 };
	expect(outsideLimits(0.5, limits)).toBeUndefined();
	expect(outsideLimits(10, limits)).toBeUndefined();
	expect(outsideLimits(null, limits)).toBeUndefined();
	expect(outsideLimits(0, limits)).toBe(m.limits_between({ min: '0.5', max: '10' }));
	expect(outsideLimits(11, limits)).toBe(m.limits_between({ min: '0.5', max: '10' }));
	expect(outsideLimits(1.5, { min: 0.00001, max: 1, percentOf: 1 })).toBe(
		m.limits_between({ min: withUnit('0.001', 1), max: withUnit('100', 1) })
	);
	expect(outsideLimits(0, { min: 1 })).toBe(m.limits_at_least({ min: '1' }));
	expect(outsideLimits(2, { max: 1 })).toBe(m.limits_at_most({ max: '1' }));
	expect(outsideLimits(0, { min: 0.0001, max: 604800 })).toBe(
		m.limits_between({ min: '0.0001', max: '604,800' })
	);
});
