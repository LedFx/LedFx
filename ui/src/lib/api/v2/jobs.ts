// Searches run as jobs of LedFx: start one, then ask until it has ended.
import { ApiError, messageOf } from '../errors';
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';

type Job = components['schemas']['Job'];
/** What any search finds. */
export type Found = NonNullable<Job['result']>[number];

const PAUSE_MS = 500;

/**
 * Starts a job and follows it. Resolves when it has ended, or the signal aborts.
 * is: what this kind of job finds. tell: gets all that were found so far, again and again.
 * Throws the job's problem.
 */
export async function runJob<Item extends Found>(
	start: (signal: AbortSignal) => Promise<Job>,
	is: (found: Found) => found is Item,
	tell: (found: Item[]) => void,
	signal: AbortSignal
): Promise<void> {
	try {
		let job = await start(signal);
		const params = { path: { job_id: job.id } };
		while (!signal.aborted) {
			const found: Found[] = job.result ?? [];
			tell(found.filter(is));
			if (job.problem) throw new ApiError(job.problem.status, job.problem.detail);
			if (job.status !== 'running') return;
			await new Promise((done) => setTimeout(done, PAUSE_MS));
			if (signal.aborted) return;
			job = await answer(v2.GET('/api/v2/jobs/{job_id}', { params, signal }));
		}
	} catch (error) {
		if (!signal.aborted) throw error;
	}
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
