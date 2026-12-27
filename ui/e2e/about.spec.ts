import { pasted } from './fixtures/clipboard';
import type { components } from '../src/lib/api/generated/v2';
import { expect, test } from './fixtures/ledfx';

test('says what LedFx is, who made it, and what to put in a report', async ({ page, request }) => {
	const { version } = await (await request.get('/api/v2/system')).json();
	await page.goto('/');
	await page.getByRole('link', { name: `LedFx ${version}` }).click();
	await expect(page.getByRole('heading', { name: 'About LedFx', level: 1 })).toBeVisible();

	const made = page.getByRole('region', { name: 'Made by' });
	await expect(made.getByRole('link', { name: 'Austin Hodges' })).toBeVisible();
	await expect(page.getByRole('link', { name: /^Guide/ })).toHaveAttribute('href', /docs\.ledfx/);

	// This LedFx runs from its source, so it asks nobody.
	await page.getByRole('button', { name: 'Check for updates' }).click();
	await expect(page.getByText('it asks nobody')).toBeVisible();

	await page.getByRole('button', { name: 'Copy' }).click();
	await expect(page.getByText('Copied', { exact: true })).toBeVisible();
	expect(await pasted(page)).toContain(`Version: ${version}, not a release`);

	const licenses = page.getByRole('link', { name: 'the work of others' });
	const address = new URL((await licenses.getAttribute('href'))!, page.url()).href;
	const texts = await (await request.get(address)).text();
	for (const work of ['svelte - ', 'SIL OPEN FONT LICENSE', 'shadcn-svelte', 'tailwindcss']) {
		expect(texts).toContain(work);
	}
});

test('copies on an address without https too', async ({ page }) => {
	await page.goto('/#/about');
	// As browsers have it on http://192.0.2.1:8888.
	await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
	await page.getByRole('button', { name: 'Copy' }).click();
	await expect(page.getByText('Copied', { exact: true })).toBeVisible();
});

test('links to a newer LedFx only where a page is', async ({ page }) => {
	let url = 'https://github.com/LedFx/LedFx/releases/tag/v99.0.0';
	let last_check_failed = false;
	await page.route('**/api/v2/system/update/check', (route) =>
		route.fulfill({
			json: {
				status: 'available',
				current_version: '2.2.0',
				latest: { version: '99.0.0', url, age_days: 3, notes: '' },
				checked_at: '2026-12-26T12:00:00Z',
				last_check_failed,
				installation: 'source',
				can_install: false,
				cannot_install_reason: null,
				cannot_install_message: null
			} satisfies components['schemas']['LedFxUpdate']
		})
	);
	await page.goto('/#/about');
	const check = page.getByRole('button', { name: 'Check for updates' });
	const newer = page.getByRole('status').filter({ hasText: '99.0.0' });
	await check.click();
	await expect(newer.getByRole('link')).toHaveAttribute('href', url);
	last_check_failed = true;
	await check.click();
	await expect(newer).toContainText('reach GitHub');
	await expect(newer.getByRole('link')).toBeVisible();
	url = 'javascript:alert(1)';
	await check.click();
	await expect(newer).toBeVisible();
	await expect(newer.getByRole('link')).toHaveCount(0);
});

test('the icons of the tab and of a home screen are there', async ({ page }) => {
	await page.goto('/#/about');
	const addresses = await page
		.locator('link[rel=icon], link[rel=apple-touch-icon]')
		.evaluateAll((links) => links.map((link) => (link as HTMLLinkElement).href));
	const manifest = await (await page.request.get('/manifest.json')).json();
	addresses.push(...manifest.icons.map(({ src }: { src: string }) => src));
	expect(addresses).toHaveLength(5);
	for (const address of addresses) {
		const answer = await page.request.get(new URL(address, page.url()).href);
		expect(answer, address).toBeOK();
		expect(answer.headers()['content-type'], address).toContain('image/');
	}
});
