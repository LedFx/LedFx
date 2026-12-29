import { flushSync } from 'svelte';
import { expect, test, vi } from 'vitest';
import { connection } from './connection.svelte';
import { Submission } from './submission.svelte';

test('what an effect submits is not submitted again when LedFx is back', () => {
	const submission = new Submission();
	const action = vi.fn(() => Promise.resolve());
	const stop = $effect.root(() => {
		$effect(() => void submission.run(action));
	});
	flushSync();
	connection.times++;
	flushSync();
	expect(action).toHaveBeenCalledTimes(1);
	stop();
});
