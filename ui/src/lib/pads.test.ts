import { expect, test } from 'vitest';
import { resized } from './pads';

const grid = { rows: 2, columns: 2, pads: ['a', 'b', 'c', 'd'] };

test('a smaller grid keeps the pads that fit', () => {
	expect(resized(grid, { rows: 2, columns: 1 }).pads).toEqual(['a', 'c']);
});

test('a larger one keeps each pad in its row and column, and fills the rest with a rainbow', () => {
	expect(resized(grid, { rows: 2, columns: 3 }).pads).toEqual([
		'a',
		'b',
		'#00ff00',
		'c',
		'd',
		'#ff00ff'
	]);
});
