import { expect, test } from 'vitest';
import { ListDraft } from './list-draft.svelte';

const letters = (draft: ListDraft<{ letter: string }>) =>
	draft.items.map(({ letter }) => letter).join('');

test('shows what is stored until it is edited, and again after discarding', () => {
	const stored = [{ letter: 'a' }, { letter: 'b' }, { letter: 'c' }];
	const draft = new ListDraft(() => stored);
	expect(letters(draft)).toBe('abc');
	expect(draft.isChanged).toBe(false);

	draft.move(2, -1);
	draft.set(0, { letter: 'x' });
	draft.add({ letter: 'd' });
	draft.remove(2);
	expect(letters(draft)).toBe('xcd');
	expect(draft.isChanged).toBe(true);
	expect(stored[0]!.letter).toBe('a');

	draft.discard();
	expect(letters(draft)).toBe('abc');
});

test('a key stays with its item, and no two have the same', () => {
	const draft = new ListDraft(() => [{ letter: 'a' }, { letter: 'b' }]);
	draft.move(0, 1);
	draft.add({ letter: 'c' });
	expect(draft.items.map(({ key }) => key)).toEqual([1, 0, 2]);
});
