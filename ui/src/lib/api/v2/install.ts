// LedFx updates itself: it downloads the new version, checks it, and starts as that.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import { followJob, readJob } from './jobs';

export type InstallStep = components['schemas']['InstallStep'];

/** Gives the job. There is one at a time: whoever asks meanwhile gets the same. */
export const startInstall = async (): Promise<string> =>
	(await answer(v2.POST('/api/v2/system/update/install'))).id;

/**
 * Resolves when LedFx has the new version ready, and ends to start it.
 * tell: gets what it does now, and whether that can still be cancelled.
 * Throws why it can't, and a 404 where the new LedFx answers already: it doesn't know the job.
 */
export async function followInstall(
	id: string,
	tell: (step: InstallStep, canCancel: boolean) => void
): Promise<void> {
	await followJob(
		(signal) => readJob(id, signal),
		({ progress, can_cancel }) =>
			tell((progress as InstallStep | null) ?? { doing: 'downloading' }, can_cancel),
		new AbortController().signal
	);
}
