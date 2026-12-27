import type { APIRequestContext, Page } from '@playwright/test';
import { read } from './ledfx';
import type { Updates } from './newer';

/**
 * The tests run LedFx with --offline, where it sends nothing, and the page asks for nothing. For the
 * page, it is a release that is online here.
 */
export async function online(
	page: Page,
	request: APIRequestContext,
	installation: Updates['installation'] = 'windows_setup'
) {
	const system = await read(request, '/api/v2/system');
	await page.route('**/api/v2/system', (route) =>
		route.request().method() === 'GET'
			? route.fulfill({ json: { ...system, offline: false, is_release: true } })
			: route.continue()
	);
	const updates = await read(request, '/api/v2/system/update');
	await page.route('**/api/v2/system/update', (route) =>
		route.fulfill({ json: { ...updates, status: 'turned_off', installation } })
	);
}
