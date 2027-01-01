import type { Page } from '@playwright/test';
import type { components } from '../../src/lib/api/generated/v2';

export type Updates = components['schemas']['LedFxUpdate'];
export const RELEASE = {
	version: '99.0.0',
	url: 'https://github.com/LedFx/LedFx/releases/tag/v99.0.0',
	age_days: 3,
	notes: '- Faster\n- <b>Bolder</b>'
};

/** LedFx says that there is a newer one. Returns what changes that for the next time it is asked. */
export async function newer(page: Page, installation: Updates['installation']) {
	let answer: Updates = {
		status: 'available',
		current_version: '3.0.0',
		latest: RELEASE,
		checked_at: '2026-12-26T12:00:00Z',
		last_check_failed: false,
		installation,
		can_install: false,
		cannot_install_reason: 'It can’t.',
		cannot_install_reason_message: null,
		install_job_id: null,
		last_install: null
	};
	for (const path of ['update', 'update/check'])
		await page.route(`**/api/v2/system/${path}`, (route) => route.fulfill({ json: answer }));
	return (changes: Partial<Updates>) => (answer = { ...answer, ...changes });
}
