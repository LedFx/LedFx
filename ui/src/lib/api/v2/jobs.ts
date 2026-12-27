// Searches run as jobs of LedFx: start one, then read it at each of LedFx's notices until it has ended.
import { m } from '../../paraglide/messages.js';
import { ApiError, canPass, messageOf } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';

export type Job = components['schemas']['Job'];
/** What any search finds. */
export type Found = Extract<Job['result'], unknown[]>[number];

/** A job is read this often without a notice, which the connection could be too broken to bring. */
export const FALLBACK_MS = 5000;

const listeners = new Set<(id: string | null) => void>();

/** LedFx's notice that a job is another now. Null: any could be. */
export function jobChanged(id: string | null): void {
	for (const listener of listeners) listener(id);
}

/** Until it is time to read again, the signal aborts, or `wakeBy` is given what ends it. */
const pause = (signal: AbortSignal, wakeBy: (go: () => void) => void = () => {}) =>
	new Promise<void>((done) => {
		const go = () => {
			clearTimeout(timer);
			signal.removeEventListener('abort', go);
			done();
		};
		const timer = setTimeout(go, FALLBACK_MS);
		signal.addEventListener('abort', go);
		wakeBy(go);
	});

/** Asks again while no answer comes: the job goes on without anybody who reads it. */
export async function readJob(job_id: string, signal: AbortSignal): Promise<Job> {
	for (;;) {
		try {
			return await answer(
				v2.GET('/api/v2/jobs/{job_id}', { params: { path: { job_id } }, signal })
			);
		} catch (error) {
			if (!canPass(error) || signal.aborted) throw error;
			await pause(signal);
		}
	}
}

/** Ends a job before its time. It may have ended by itself. */
export const cancelJob = (job_id: string): Promise<unknown> =>
	answer(v2.POST('/api/v2/jobs/{job_id}/cancel', { params: { path: { job_id } } })).catch(() => {});

/**
 * Starts a job and reads it at each of its notices. Gives it once it has ended, or nothing when the
 * signal aborts, which doesn't cancel it.
 * tell: gets it each time it was read.
 * Throws the job's problem, and when somebody cancelled it.
 */
export async function followJob(
	start: (signal: AbortSignal) => Promise<Job>,
	tell: (job: Job) => void,
	signal: AbortSignal
): Promise<Job | undefined> {
	// Heard from before the start: the first notice can come before the answer does.
	const changed = new Set<string | null>();
	let wake = () => {};
	const hear = (id: string | null) => {
		changed.add(id);
		wake();
	};
	listeners.add(hear);
	try {
		let job = await start(signal);
		while (!signal.aborted) {
			tell(job);
			if (signal.aborted) return;
			if (job.problem) throw new ApiError(job.problem.status, job.problem.detail);
			if (job.status === 'cancelled') {
				throw new Error(job.kind === 'pair' ? m.jobs_pairing_stopped() : m.jobs_stopped());
			}
			if (job.status !== 'running') return job;
			const isTold = () => changed.has(job.id) || changed.has(null);
			if (!isTold()) {
				await pause(signal, (go) => {
					wake = () => {
						if (isTold()) go();
					};
				});
				wake = () => {};
			}
			if (signal.aborted) return;
			changed.clear();
			job = await readJob(job.id, signal);
		}
	} catch (error) {
		if (!signal.aborted) throw error;
	} finally {
		listeners.delete(hear);
	}
}

/**
 * Starts a search and follows it. Resolves when it has ended, or the signal aborts. That doesn't
 * cancel it: LedFx gives the same one to everybody who searches meanwhile, and it ends by itself.
 * is: what this kind of search finds. tell: gets all that were found so far, again and again.
 */
export async function runJob<Item extends Found>(
	start: (signal: AbortSignal) => Promise<Job>,
	is: (found: Found) => found is Item,
	tell: (found: Item[]) => void,
	signal: AbortSignal
): Promise<void> {
	await followJob(
		start,
		({ result }) => tell(Array.isArray(result) ? (result as Found[]).filter(is) : []),
		signal
	);
}

/** Several searches at once. One that fails stops no other: each says at once why it did. */
export async function searchEach<Kind>(
	kinds: readonly Kind[],
	search: (kind: Kind) => Promise<void>,
	failed: (kind: Kind, reason: string) => void
): Promise<void> {
	await Promise.all(
		kinds.map((kind) => search(kind).catch((error: unknown) => failed(kind, messageOf(error))))
	);
}
