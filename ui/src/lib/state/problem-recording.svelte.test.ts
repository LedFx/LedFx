import { expect, test, vi } from 'vitest';
import type { ProblemRecording } from '$lib/api/types';
import { download } from '$lib/download';
import { RecordedProblem } from './problem-recording.svelte';

vi.mock('$lib/download', () => ({ download: vi.fn() }));

const none: ProblemRecording = {
	state: 'none',
	started_at: null,
	duration_s: 0,
	longest_s: 600,
	ended_by_itself: false
};
const stopped = (started_at: string): ProblemRecording => ({
	...none,
	state: 'stopped',
	started_at
});

function setUp() {
	const answers: ((file_name: string) => void)[] = [];
	const supportPackage = vi.fn(
		() =>
			new Promise<{ file_name: string; files: []; zip_base64: string }>((resolve) =>
				answers.push((file_name) => resolve({ file_name, files: [], zip_base64: '' }))
			)
	);
	const call = () => Promise.reject(new Error('Not called here'));
	const problem = new RecordedProblem({
		supportPackage,
		startRecording: call,
		stopRecording: call,
		removeRecording: call
	});
	return { problem, answers, supportPackage };
}

test('whoever saves gets their file, also if somebody else records again meanwhile', async () => {
	const { problem, answers } = setUp();
	problem.isRead(stopped('A'));
	const saving = problem.stopAndSave();
	problem.isRead(stopped('B'));
	answers.forEach((answer) => answer('a.zip'));
	await saving;
	expect(download).toHaveBeenCalledWith('a.zip', expect.any(Blob));
	expect(problem.made).toBeUndefined(); // nobody saved B yet
});

test('what somebody saved stays saved when the page gets the same file later', async () => {
	const { problem, answers } = setUp();
	problem.isRead(stopped('A'));
	const looking = problem.look(new AbortController().signal);
	const saving = problem.stopAndSave();
	answers.pop()?.('a.zip');
	await saving;
	answers.pop()?.('a.zip');
	await looking;
	expect(problem.made?.isSaved).toBe(true);
});

test('each visit of the page gets a file of now, but what was recorded stays', async () => {
	const { problem, answers, supportPackage } = setUp();
	const visit = async () => {
		problem.opens();
		const looking = problem.look(new AbortController().signal);
		while (!problem.made?.hasRecording) {
			answers.forEach((answer) => answer('ledfx.zip'));
			await Promise.resolve();
		}
		await looking;
	};
	problem.isRead(none);
	await visit();
	await visit();
	expect(supportPackage).toHaveBeenCalledTimes(4);
	problem.isRead(stopped('A'));
	await visit();
	await visit();
	expect(supportPackage).toHaveBeenCalledTimes(5);
});
