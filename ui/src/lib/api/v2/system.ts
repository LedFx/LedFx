// LedFx itself: what it is, whether it sends to the lights, and what became of an update.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';

export type System = components['schemas']['SystemInfo'];
/** What the last update of LedFx changed in the config. */
export type UpdateReport = components['schemas']['MigrationReport'];
/** Whether there is a newer LedFx, as far as this one knows. */
export type Updates = components['schemas']['LedFxUpdate'];
export type Release = components['schemas']['Release'];

/** A report as LedFx would send one, of a fault that didn't happen. */
export const getCrashReportExample = (): Promise<components['schemas']['CrashReport']> =>
	answer(v2.GET('/api/v2/system/crash-report-example'));

/** The files that others need to find a problem, and one zip file with just these in it. */
export type SupportPackage = components['schemas']['SupportPackage'];

/**
 * LedFx makes it anew each time, with what was recorded. Without a recording it records for 10
 * seconds first, unless `record` is false.
 */
export const getSupportPackage = (record: boolean, signal?: AbortSignal): Promise<SupportPackage> =>
	answer(v2.GET('/api/v2/system/support-package', { params: { query: { record } }, signal }));

/** What LedFx records while somebody makes a problem happen. */
export type ProblemRecording = components['schemas']['ProblemRecording'];

export const getRecording = (): Promise<ProblemRecording> =>
	answer(v2.GET('/api/v2/system/problem-recording'));

/** One that runs already goes on. */
export const startRecording = (): Promise<ProblemRecording> =>
	answer(v2.POST('/api/v2/system/problem-recording/start'));

export const stopRecording = (): Promise<ProblemRecording> =>
	answer(v2.POST('/api/v2/system/problem-recording/stop'));

/** Throws it away, also while it runs. */
export async function removeRecording(): Promise<void> {
	await answer(v2.DELETE('/api/v2/system/problem-recording'));
}

export const getSystem = (): Promise<System> => answer(v2.GET('/api/v2/system'));

/** All that LedFx lights is dark, whatever runs, or shows what runs by then. */
export async function setLightsOff(lights_off: boolean): Promise<void> {
	await answer(v2.PATCH('/api/v2/system', { body: { lights_off } }));
}

/** LedFx sends nothing to the lights, or goes on. */
export async function setPaused(sending_paused: boolean): Promise<void> {
	await answer(v2.PATCH('/api/v2/system', { body: { sending_paused } }));
}

export async function restart(): Promise<void> {
	await answer(v2.POST('/api/v2/system/restart'));
}

/** What LedFx knows since its last look. It asks nobody. */
export const getUpdates = (): Promise<Updates> => answer(v2.GET('/api/v2/system/update'));

/** LedFx asks GitHub, so only when somebody wants to know. */
export const checkForUpdate = (): Promise<Updates> =>
	answer(v2.POST('/api/v2/system/update/check'));

/** Null when nothing changed, and once someone has seen it. */
export async function getUpdateReport(): Promise<UpdateReport | null> {
	const report = await answer(v2.GET('/api/v2/system/migration-report'));
	return report?.acknowledged ? null : report;
}

/** Nobody is told about it again. */
export async function dismissUpdateReport(): Promise<void> {
	await answer(v2.PATCH('/api/v2/system/migration-report', { body: { acknowledged: true } }));
}
