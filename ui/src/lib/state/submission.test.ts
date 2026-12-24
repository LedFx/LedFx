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

test('gives the reasons that no setting shows, and not those that one does', async () => {
	const submission = new Submission();
	const fields = { name: 'Required', hidden: 'Too low' };
	await submission.run(() => Promise.reject(new ApiError(422, 'Required. Too low', fields)));
	expect(submission.unplaced((key) => key === 'name')).toBe('Too low');
	expect(submission.unplaced(() => true)).toBeUndefined();
	expect(submission.unplaced(() => false)).toBe('Required. Too low');
});

test('forgets the reason of a setting that has changed, also in the sentence', async () => {
	const submission = new Submission();
	const fields = { name: 'Required', speed: 'Too low' };
	await submission.run(() => Promise.reject(new ApiError(422, 'Required. Too low', fields)));
	submission.forget('colour');
	expect(submission.problem).toBe('Required. Too low');
	submission.forget('name');
	expect(submission.fields).toEqual({ speed: 'Too low' });
	expect(submission.problem).toBe('Too low');
	submission.forget('speed');
	expect(submission.problem).toBeUndefined();
});

test('an answer from before a dialog opened again does not count', async () => {
	const submission = new Submission();
	for (const settle of [
		() => Promise.resolve(),
		() => Promise.reject(new ApiError(503, 'No answer'))
	]) {
		let answer = () => {};
		const before = submission.run(async () => {
			await new Promise<void>((resolve) => (answer = resolve));
			await settle();
		});
		submission.startOver();
		expect(submission.busy).toBe(false);
		const now = submission.run(() => Promise.reject(new ApiError(400, 'Required')));
		expect(await now).toBe(false);
		answer();
		expect(await before).toBe(false);
		expect(submission.problem).toBe('Required');
	}
});
