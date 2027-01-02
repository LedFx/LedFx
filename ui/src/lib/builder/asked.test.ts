import { expect, test } from 'vitest';
import { askFor, takeAsked } from './asked';

test('counts once, and only for what was asked for', () => {
	expect(takeAsked('vrt_1', 'eff_1')).toBeUndefined();
	askFor('vrt_1', 'eff_1');
	expect(takeAsked('vrt_1', 'eff_1')).toBeDefined();
	expect(takeAsked('vrt_1', 'eff_1')).toBeUndefined();
	askFor('vrt_1', 'eff_1');
	expect(takeAsked('vrt_2', 'eff_1')).toBeUndefined();
	expect(takeAsked('vrt_1', 'eff_1')).toBeUndefined();
});
