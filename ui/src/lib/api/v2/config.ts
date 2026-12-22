// LedFx's own settings, and its config as a whole.
import type { components } from '../generated/v2';
import { answer, v2 } from '../http';
import type { Settings } from '../types';

/** What an import could not do. */
export type Imported = components['schemas']['ConfigImported'];

export async function getConfig(): Promise<Settings> {
	return await answer(v2.GET('/api/v2/config'));
}

/** Changes some settings, also single ones of a section. Some wait for a restart: `system` says so. */
export async function updateConfig(changes: Settings): Promise<void> {
	await answer(v2.PATCH('/api/v2/config', { body: changes as never }));
}

/** Everything, to keep or to import. Without secrets, it says which are left out. */
export async function exportConfig(withSecrets: boolean): Promise<Settings> {
	const query = { include_secrets: withSecrets };
	return await answer(v2.GET('/api/v2/config/export', { params: { query } }));
}

/** Replaces everything with a config that was exported before. LedFx keeps a backup, and restarts. */
export async function importConfig(config: unknown): Promise<Imported> {
	return await answer(v2.POST('/api/v2/config/import', { body: config as never }));
}

/** Everything back to the defaults, without devices. LedFx keeps a backup, and restarts. */
export async function resetConfig(): Promise<void> {
	await answer(v2.POST('/api/v2/config/reset'));
}
