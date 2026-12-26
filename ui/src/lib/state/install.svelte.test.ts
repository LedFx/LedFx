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
