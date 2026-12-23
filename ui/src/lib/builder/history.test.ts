import { expect, test } from 'vitest';
import { History, LIMIT } from './history.svelte';

test('undoes and redoes, and says in words what', () => {
	const history = new History(1);
	expect([history.canUndo, history.canRedo, history.undoes, history.redoes]).toEqual([
		false,
		false,
		undefined,
		undefined
	]);
	history.change(2, { what: 'width of Waves' });
	expect(history.undoes).toBe('width of Waves');
	history.undo();
	expect(history.value).toBe(1);
	expect(history.redoes).toBe('width of Waves');
	history.redo();
	expect(history.value).toBe(2);
	expect(history.canRedo).toBe(false);
});

test('changes of one group are one step, which redoes to the last of them', () => {
	const history = new History(0);
	for (const value of [1, 2, 3]) history.change(value, { what: 'width', group: 'width' });
	history.undo();
	expect(history.value).toBe(0);
	expect(history.canUndo).toBe(false);
	history.redo();
	expect(history.value).toBe(3);
});

test.each([
	['another group', (h: History<number>) => h.change(9, { what: 'speed', group: 'speed' })],
	['a change without a group', (h: History<number>) => h.change(9, { what: 'add Sparks' })],
	['settle', (h: History<number>) => h.settle()],
	[
		'undo and redo',
		(h: History<number>) => {
			h.undo();
			h.redo();
		}
	]
])('%s ends a group', (_, end) => {
	const history = new History(0);
	history.change(1, { what: 'width', group: 'width' });
	end(history);
	const before = history.value;
	history.change(5, { what: 'width', group: 'width' });
	history.undo();
	expect(history.value).toBe(before);
});

test('a change after an undo drops what could be redone, and starts a step of its own', () => {
	const history = new History(0);
	history.change(1, { what: 'one', group: 'g' });
	history.change(2, { what: 'two' });
	history.undo();
	history.change(3, { what: 'three', group: 'g' });
	expect(history.canRedo).toBe(false);
	history.undo();
	expect(history.value).toBe(1);
});

test('the same value again is no change', () => {
	const history = new History('a');
	history.change('b', { what: 'b' });
	history.undo();
	history.change('a', { what: 'nothing' });
	expect(history.canUndo).toBe(false);
	expect(history.canRedo).toBe(true);
});

test('undo and redo do nothing at the ends', () => {
	const history = new History(1);
	history.undo();
	history.redo();
	expect(history.value).toBe(1);
});

test('keeps the last 200 steps', () => {
	const history = new History(0);
	for (let value = 1; value <= LIMIT + 5; value++) history.change(value, { what: 'count' });
	let steps = 0;
	for (; history.canUndo; steps++) history.undo();
	expect([LIMIT, steps, history.value]).toEqual([200, 200, 5]);
});

test('keeps the very values, not copies', () => {
	const first = { layers: [] };
	const history = new History<object>(first);
	history.change({}, { what: 'x' });
	history.undo();
	expect(history.value).toBe(first);
});
