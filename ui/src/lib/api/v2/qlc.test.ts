import { expect, test } from 'vitest';
import { sentOf, valuesOf } from './qlc';

test('what a widget gets goes back as it came', () => {
	const sent = [
		{ widget_id: '1', value: null, action: 'release' as const },
		{ widget_id: '2', value: 0, action: null },
		{ widget_id: '3', value: 255, action: null }
	];
	expect(valuesOf(sent)).toEqual({ 1: 'release', 2: 0, 3: 255 });
	expect(sentOf(valuesOf(sent))).toEqual(sent);
});
