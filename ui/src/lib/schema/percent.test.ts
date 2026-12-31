import { expect, test } from 'vitest';
import { fromShown, toShown, withUnit } from './percent';
import { m } from '$lib/paraglide/messages.js';

test('every whole percentage comes back as it was typed, and is sent without noise', () => {
	for (let percent = 0; percent <= 300; percent++) {
		const value = fromShown(percent, 1);
		expect(String(value).length).toBeLessThanOrEqual(4);
		expect(toShown(value, 1)).toBe(percent);
	}
	expect(fromShown(35, 1)).toBe(0.35);
	expect(toShown(0.29, 1)).toBe(29);
});

test('a value between two steps stays what it is', () => {
	expect(toShown(0.00001, 1)).toBe(0.001);
	expect(fromShown(0.001, 1)).toBe(0.00001);
	expect(toShown(0.0625, 1)).toBe(6.25);
});

test('the value that is 100% can be another, and a number that is no share stays as it is', () => {
	expect(toShown(8, 100)).toBe(8);
	expect(toShown(0.35)).toBe(0.35);
	expect(fromShown(0.35)).toBe(0.35);
	expect(withUnit('35', 1)).toBe(m.shared_percent({ number: '35' }));
	expect(withUnit('0.35')).toBe('0.35');
});
