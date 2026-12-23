import { expect, test } from 'vitest';
import { askFor, wasAskedFor } from './asked';

test('counts once, and only for what was asked for', () => {
	expect(wasAskedFor('vrt_1', 'eff_1')).toBe(false);
	askFor('vrt_1', 'eff_1');
	expect(wasAskedFor('vrt_1', 'eff_1')).toBe(true);
	expect(wasAskedFor('vrt_1', 'eff_1')).toBe(false);
	askFor('vrt_1', 'eff_1');
	expect(wasAskedFor('vrt_2', 'eff_1')).toBe(false);
	expect(wasAskedFor('vrt_1', 'eff_1')).toBe(false);
});
