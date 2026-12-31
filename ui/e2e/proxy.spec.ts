import { startProxy } from '../scripts/services.ts';
import { expect, PANEL, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test('works in a folder of another server', async ({ page, request, ledfx }) => {
	const proxy = await startProxy(ledfx.url, '/ingress/Ab-1');
	const missing: string[] = [];
	page.on('response', (response) => {
		if (response.status() >= 400) missing.push(response.url());
	});
	await page.goto(proxy.url);
	await page.getByRole('link', { name: 'Panel' }).click();
	await expect(page).toHaveURL(`${proxy.url}#/lights/${PANEL}`);
	// Over the websocket, with a picture of the effects beside it.
	await expect(page.getByLabel(m.light_preview_label({ name: 'Panel' }))).toHaveJSProperty(
		'height',
		16
	);
	await expect(
		page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true })
	).toBeVisible();
	// An older LedFx doesn't have all that the UI asks for, in a folder or not.
	for (const url of new Set(missing)) {
		const path = url.replace(proxy.url, '/');
		expect((await request.get(path)).status(), path).toBe(404);
	}
	proxy.stop();
});

test('its script and styles come compressed', async ({ page }) => {
	const encodings: Record<string, string | undefined> = {};
	page.on('response', (response) => {
		const kind = /\/static\/.*\.(js|css)$/.exec(response.url())?.[1];
		if (kind) encodings[kind] = response.headers()['content-encoding'];
	});
	await page.goto('/');
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	expect(encodings).toEqual({ js: 'gzip', css: 'gzip' });
});
