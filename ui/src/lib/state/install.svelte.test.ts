import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import { Install } from './install.svelte';

const calls = { startInstall: vi.fn(), followInstall: vi.fn(), cancelJob: vi.fn() };
let install: Install;
beforeEach(() => {
	for (const call of Object.values(calls)) call.mockReset();
	calls.startInstall.mockResolvedValue('job_1');
	install = new Install(calls);
});

test('says why LedFx refuses, and can be tried again', async () => {
	calls.startInstall.mockRejectedValueOnce(new ApiError(409, 'Nothing newer.'));
	await install.start();
	expect(install.problem).toBe('Nothing newer.');
	expect(install.isUnderWay).toBe(false);
	await install.start();
	expect(install.problem).toBeUndefined();
	expect(install.isHandedOver).toBe(true);
	install.isBack();
	expect(install.isUnderWay).toBe(false);
});

test('a job that the new LedFx doesn’t know is no fault, and neither is one that was cancelled', async () => {
	for (const end of [new ApiError(404, 'No such job.'), new Error('Stopped.')]) {
		calls.followInstall.mockRejectedValueOnce(end);
		await install.follow(end.message);
		expect(install.problem).toBeUndefined();
		expect(install.isUnderWay).toBe(false);
	}
});

test('follows a job once, however often it hears of it', async () => {
	calls.followInstall.mockReturnValue(new Promise(() => {}));
	void install.follow('job_1');
	void install.follow('job_1');
	expect(calls.followInstall).toHaveBeenCalledOnce();
	await install.cancel();
	expect(calls.cancelJob).toHaveBeenCalledExactlyOnceWith('job_1');
});

test('an answer that comes after LedFx is back does not say that it is away', async () => {
	let end = () => {};
	calls.followInstall.mockReturnValue(new Promise<void>((done) => (end = done)));
	const following = install.follow('job_1');
	install.isBack();
	end();
	await following;
	expect(install.isUnderWay).toBe(false);
});

test('what is heard late of a cancelled job leaves the next one alone', async () => {
	let end: (why: Error) => void = () => {};
	calls.followInstall.mockReturnValueOnce(new Promise((_, refuse) => (end = refuse)));
	const first = install.follow('job_1');
	calls.followInstall.mockImplementationOnce((_, tell) => {
		tell({ doing: 'downloading', percent: 5 }, true);
		return new Promise(() => {});
	});
	void install.follow('job_2');
	end(new ApiError(503, 'The download broke off.'));
	await first;
	expect(install.step?.percent).toBe(5);
	expect(install.canCancel).toBe(true);
	expect(install.problem).toBeUndefined();
});

test('a second press can get the same job, and does not wait for ever', async () => {
	calls.followInstall.mockRejectedValueOnce(new ApiError(0, 'LedFx isn’t responding.'));
	await install.start();
	expect(install.problem).toBe('LedFx isn’t responding.');
	calls.followInstall.mockRejectedValueOnce(new ApiError(404, 'No such job.'));
	await install.start();
	expect(calls.followInstall).toHaveBeenCalledTimes(2);
	expect(install.isUnderWay).toBe(false);
});

test.each([
	['an answer', () => 'job_1'],
	[
		'a refusal',
		() => {
			throw new ApiError(503, 'Too late.');
		}
	]
])('%s that comes late leaves the job alone that another page began meanwhile', async (_, late) => {
	let answer = () => {};
	calls.startInstall.mockReturnValueOnce(new Promise<void>((done) => (answer = done)).then(late));
	calls.followInstall.mockImplementationOnce((_, tell) => {
		tell({ doing: 'downloading', percent: 5 }, true);
		return new Promise(() => {});
	});
	const pressed = install.start();
	void install.follow('job_2');
	answer();
	await pressed;
	expect(calls.followInstall).toHaveBeenCalledOnce();
	expect(install.step?.percent).toBe(5);
	expect(install.problem).toBeUndefined();
});

test('until the next job says something, nothing of the last one shows, nor its Cancel', () => {
	calls.followInstall.mockImplementationOnce((_, tell) => {
		tell({ doing: 'downloading', percent: 60 }, true);
		return new Promise(() => {});
	});
	void install.follow('job_1');
	expect(install.canCancel).toBe(true);
	calls.followInstall.mockReturnValueOnce(new Promise(() => {}));
	void install.follow('job_2');
	expect(install.step).toEqual({ doing: 'downloading' });
	expect(install.canCancel).toBe(false);
	expect(install.isUnderWay).toBe(true);
});
