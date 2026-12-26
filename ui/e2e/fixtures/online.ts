import type { APIRequestContext, Page } from '@playwright/test';
import { read } from './ledfx';

/** The tests run LedFx with --offline, where it sends nothing, and the page asks for nothing. */
export async function online(page: Page, request: APIRequestContext) {
	const system = await read(request, '/api/v2/system');
	await page.route('**/api/v2/system', (route) =>
		route.request().method() === 'GET'
			? route.fulfill({ json: { ...system, offline: false } })
			: route.continue()
	);
}
