import { expect, test } from 'vitest';
import { ApiError } from '$lib/api/errors';
import { Submission } from './submission.svelte';

test('keeps the reasons until the next answer', async () => {
	const submission = new Submission();
	const refused = submission.run(() =>
		Promise.reject(new ApiError(400, '1 invalid value(s)', { name: 'Required' }))
	);
	expect(submission.busy).toBe(true);
	expect(await refused).toBe(false);
	expect(submission.busy).toBe(false);
	expect(submission.problem).toBe('1 invalid value(s)');
	expect(submission.fields).toEqual({ name: 'Required' });

	const accepted = submission.run(() => Promise.resolve());
	expect(submission.problem).toBe('1 invalid value(s)');
	expect(await accepted).toBe(true);
	expect(submission.problem).toBeUndefined();
	expect(submission.fields).toEqual({});
});
