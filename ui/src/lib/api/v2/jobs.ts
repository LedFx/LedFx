// Searches run as jobs of LedFx: start one, then read it at each of LedFx's notices until it has ended.
import { m } from '../../paraglide/messages.js';
import { ApiError, messageOf } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';

type Job = components['schemas']['Job'];
/** What any search finds. */
export type Found = NonNullable<Job['result']>[number];

/** A job is read this often without a notice, which the connection could be too broken to bring. */
export const FALLBACK_MS = 5000;

const listeners = new Set<(id: string | null) => void>();

/** LedFx's notice that a job is another now. Null: any could be. */
export function jobChanged(id: string | null): void {
	for (const listener of listeners) listener(id);
}

/**
 * Starts a job and follows it. Resolves when it has ended, or the signal aborts, which also cancels
 * it. is: what this kind of job finds. tell: gets all that were found so far, again and again.
 * Throws the job's problem, and when somebody else cancelled it.
 */
export async function runJob<Item extends Found>(
	start: () => Promise<Job>,
	is: (found: Found) => found is Item,
	tell: (found: Item[]) => void,
	signal: AbortSignal
): Promise<void> {
	// Heard from before the start: the first notice can come before the answer does.
	const changed = new Set<string | null>();
	let wake = () => {};
	const hear = (id: string | null) => {
		changed.add(id);
		wake();
	};
	listeners.add(hear);
	let job: Job | undefined;
	try {
		// Not stopped by the signal: without the answer there would be no job to cancel.
		job = await start();
		const params = { path: { job_id: job.id } };
		while (!signal.aborted) {
			const found: Found[] = job.result ?? [];
			tell(found.filter(is));
			if (job.problem) throw new ApiError(job.problem.status, job.problem.detail);
			if (job.status === 'cancelled') throw new Error(m.jobs_stopped());
			if (job.status !== 'running') return;
			const { id } = job;
			const isTold = () => changed.has(id) || changed.has(null);
			if (!isTold()) {
				await new Promise<void>((done) => {
					const go = () => {
						clearTimeout(timer);
						signal.removeEventListener('abort', go);
						wake = () => {};
						done();
					};
					const timer = setTimeout(go, FALLBACK_MS);
					signal.addEventListener('abort', go);
					wake = () => {
						if (isTold()) go();
					};
				});
			}
			if (signal.aborted) return;
			changed.clear();
			job = await answer(v2.GET('/api/v2/jobs/{job_id}', { params, signal }));
		}
	} catch (error) {
		if (!signal.aborted) throw error;
	} finally {
		listeners.delete(hear);
		if (signal.aborted && job) cancel(job);
	}
}

/** So that LedFx doesn't go on searching for nobody. */
function cancel({ id, status, can_cancel }: Job): void {
	if (status !== 'running' || !can_cancel) return;
	const params = { path: { job_id: id } };
	// Nothing to tell anyone: it ends by itself soon.
	void answer(v2.POST('/api/v2/jobs/{job_id}/cancel', { params })).catch(() => {});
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
