import { expect, test, vi } from 'vitest';
import { Choice } from './choice.svelte';

vi.mock('svelte-sonner', () => ({ toast: { error: vi.fn() } }));

test('of several in a row the last one stays, saved one at a time', async () => {
	const saved: string[] = [];
	let done = () => {};
	const choice = new Choice<string>(
		() => 'No',
		(one) => new Promise<void>((resolve) => (saved.push(one), (done = resolve)))
	);
	for (const one of ['a', 'b', 'c']) choice.choose(one);
	expect([saved, choice.wanted]).toEqual([['a'], 'c']);
	done();
	await vi.waitFor(() => expect(saved).toEqual(['a', 'c']));
	expect(choice.wanted).toBe('c');
	done();
	await vi.waitFor(() => expect(choice.wanted).toBeUndefined());
});

test('one that LedFx refuses isn’t wanted any more', async () => {
	const choice = new Choice<string>(
		() => 'No',
		() => Promise.reject(new Error('Not now'))
	);
	choice.choose('a');
	await vi.waitFor(() => expect(choice.wanted).toBeUndefined());
});
