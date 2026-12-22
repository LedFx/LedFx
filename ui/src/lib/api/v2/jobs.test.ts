import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../errors';
import type { components } from '../generated/v2';
import { v2 } from '../http';
import { FALLBACK_MS, jobChanged, runJob, searchEach } from './jobs';

vi.mock('../http');

const server = (name: string) => ({
	name,
	address: '192.0.2.1',
	port: 1,
	server_url: `ws://${name}`,
	server_id: null
});
type Server = ReturnType<typeof server>;
const isServer = (item: object): item is Server => 'server_url' in item;

type Job = components['schemas']['Job'];
const job = (
	status: Job['status'],
	names: string[],
	problem: Job['problem'] = null,
	can_cancel = true
) =>
	({
		id: 'job',
		kind: 'discover-sendspin',
		status,
		result: names.map(server),
		problem,
		can_cancel
	}) satisfies Job as never;

const start = (first: never) => () => Promise.resolve(first);
const names = (tell: ReturnType<typeof vi.fn>) =>
	tell.mock.calls.map(([found]) => (found as Server[]).map(({ name }) => name));

beforeEach(() => {
	vi.useFakeTimers();
	vi.mocked(v2.GET).mockReset();
	vi.mocked(v2.POST)
		.mockReset()
		.mockResolvedValue(job('cancelled', []));
});
afterEach(() => vi.useRealTimers());

test('tells what was found so far, until the job ends', async () => {
	vi.mocked(v2.GET)
		.mockResolvedValueOnce(job('running', ['a', 'b']))
		.mockResolvedValueOnce(job('succeeded', ['a', 'b', 'c']));
	const tell = vi.fn();
	const run = runJob(start(job('running', ['a'])), isServer, tell, new AbortController().signal);
	await vi.runAllTimersAsync();
	await run;
	expect(names(tell)).toEqual([['a'], ['a', 'b'], ['a', 'b', 'c']]);
	expect(v2.GET).toHaveBeenCalledTimes(2);
});

test('throws the job’s problem, after telling what it had found', async () => {
	const problem = {
		status: 503,
		title: 'Unavailable',
		detail: 'No answer.',
		type: 'about:blank',
		instance: '/api/v2/jobs/job'
	};
	const tell = vi.fn();
	const run = runJob(
		start(job('failed', ['a'], problem)),
		isServer,
		tell,
		new AbortController().signal
	);
	await expect(run).rejects.toEqual(new ApiError(503, 'No answer.'));
	expect(names(tell)).toEqual([['a']]);
});

test('asks no more once the page is left', async () => {
	const page = new AbortController();
	const tell = vi.fn();
	const run = runJob(start(job('running', [])), isServer, tell, page.signal);
	await vi.advanceTimersByTimeAsync(0);
	page.abort();
	await vi.runAllTimersAsync();
	await run;
	expect(v2.GET).not.toHaveBeenCalled();
	expect(tell).toHaveBeenCalledTimes(1);
});

test('a request that leaving the page stops is no failure', async () => {
	const page = new AbortController();
	vi.mocked(v2.GET).mockImplementation(() => {
		page.abort();
		return Promise.reject(new ApiError(0, 'LedFx doesn’t answer.')) as never;
	});
	const run = runJob(start(job('running', [])), isServer, vi.fn(), page.signal);
	await vi.runAllTimersAsync();
	await expect(run).resolves.toBeUndefined();
});

test('one search that fails lets the others go on, and says why', async () => {
	vi.mocked(v2.GET).mockResolvedValue(job('succeeded', ['late']));
	const tell = vi.fn();
	const signal = new AbortController().signal;
	const failed = vi.fn();
	const searching = searchEach(
		['lifx', 'wled'],
		(kind) =>
			kind === 'lifx'
				? runJob(() => Promise.reject(new ApiError(409, 'Busy.')), isServer, tell, signal)
				: runJob(start(job('running', [])), isServer, tell, signal),
		failed
	);
	await vi.advanceTimersByTimeAsync(0);
	expect(failed).toHaveBeenCalledWith('lifx', 'Busy.'); // while the other still runs
	await vi.runAllTimersAsync();
	await searching;
	expect(failed).toHaveBeenCalledTimes(1);
	expect(names(tell)).toEqual([[], ['late']]);
});

test('reads at a notice about the job, and without one only now and then', async () => {
	vi.mocked(v2.GET)
		.mockResolvedValueOnce(job('running', ['a', 'b']))
		.mockResolvedValueOnce(job('succeeded', ['a', 'b', 'c']));
	const tell = vi.fn();
	const run = runJob(start(job('running', ['a'])), isServer, tell, new AbortController().signal);
	await vi.advanceTimersByTimeAsync(0);
	jobChanged('another');
	await vi.advanceTimersByTimeAsync(FALLBACK_MS - 1);
	expect(v2.GET).not.toHaveBeenCalled();
	await vi.advanceTimersByTimeAsync(1);
	expect(v2.GET).toHaveBeenCalledTimes(1);
	jobChanged('job');
	await vi.advanceTimersByTimeAsync(0);
	expect(v2.GET).toHaveBeenCalledTimes(2);
	await run;
	expect(vi.getTimerCount()).toBe(0);
});

test('a notice that comes before the answer to the start is not lost', async () => {
	vi.mocked(v2.GET).mockResolvedValue(job('succeeded', ['a']));
	let answer!: (first: never) => void;
	const starting = () => new Promise<never>((done) => (answer = done));
	const run = runJob(starting, isServer, vi.fn(), new AbortController().signal);
	jobChanged('job');
	answer(job('running', []));
	await vi.advanceTimersByTimeAsync(0);
	expect(v2.GET).toHaveBeenCalledTimes(1);
	await run;
});

const cancelled = () => vi.mocked(v2.POST).mock.calls.map((call) => call[0]);

test('leaving the page cancels a search that can be', async () => {
	const page = new AbortController();
	const run = runJob(start(job('running', [])), isServer, vi.fn(), page.signal);
	await vi.advanceTimersByTimeAsync(0);
	expect(cancelled()).toEqual([]);
	page.abort();
	await run;
	expect(cancelled()).toEqual(['/api/v2/jobs/{job_id}/cancel']);
});

test('also one that LedFx had not answered yet when the page was left', async () => {
	const page = new AbortController();
	let answer!: (first: never) => void;
	const starting = () => new Promise<never>((done) => (answer = done));
	const run = runJob(starting, isServer, vi.fn(), page.signal);
	page.abort();
	answer(job('running', []));
	await run;
	expect(cancelled()).toHaveLength(1);
});

test('asks nothing of a search that has ended or can’t be cancelled', async () => {
	for (const first of [job('succeeded', []), job('running', [], null, false)]) {
		const page = new AbortController();
		const run = runJob(start(first), isServer, vi.fn(), page.signal);
		page.abort();
		await run;
	}
	expect(cancelled()).toEqual([]);
});

test('says that somebody else stopped it, after telling what it had found', async () => {
	const tell = vi.fn();
	const signal = new AbortController().signal;
	const run = runJob(start(job('cancelled', ['a'])), isServer, tell, signal);
	await expect(run).rejects.toThrow('The search was stopped.');
	expect(names(tell)).toEqual([['a']]);
});
