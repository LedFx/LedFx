import { expect, test } from 'vitest';
import { outsideLimits } from './limits';

test('says what a number has to be, only when it is outside the limits', () => {
	const limits = { min: 0.5, max: 10 };
	expect(outsideLimits(0.5, limits)).toBeUndefined();
	expect(outsideLimits(10, limits)).toBeUndefined();
	expect(outsideLimits(null, limits)).toBeUndefined();
	expect(outsideLimits(0, limits)).toBe('Enter a number from 0.5 to 10.');
	expect(outsideLimits(11, limits)).toBe('Enter a number from 0.5 to 10.');
	expect(outsideLimits(1.5, { min: 0.00001, max: 1, percentOf: 1 })).toBe(
		'Enter a number from 0.001% to 100%.'
	);
	expect(outsideLimits(0, { min: 1 })).toBe('Enter a number of at least 1.');
	expect(outsideLimits(2, { max: 1 })).toBe('Enter a number of at most 1.');
	expect(outsideLimits(0, { min: 0.0001, max: 604800 })).toBe(
		'Enter a number from 0.0001 to 604,800.'
	);
});
