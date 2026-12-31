import { pasted } from './fixtures/clipboard';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test('says what LedFx is, who made it, and what to put in a report', async ({ page, request }) => {
	const { version } = await (await request.get('/api/v2/system')).json();
	await page.goto('/');
	await page.getByRole('link', { name: m.shared_ledfx_version({ version }) }).click();
	await expect(page.getByRole('heading', { name: m.page_about(), level: 1 })).toBeVisible();

	const made = page.getByRole('region', { name: m.about_made_by() });
	await expect(made.getByRole('link', { name: 'Austin Hodges' })).toBeVisible();
	await expect(page.getByRole('link', { name: m.about_link_guide() })).toHaveAttribute(
		'href',
		/docs\.ledfx/
	);

	// This LedFx runs with --offline, so it asks nobody.
	await page.getByRole('button', { name: m.update_check_button() }).click();
	await expect(page.getByText(m.update_check_offline())).toBeVisible();

	await page.getByRole('button', { name: m.about_details_copy() }).click();
	await expect(page.getByText(m.copy_button_done(), { exact: true })).toBeVisible();
	expect(await pasted(page)).toContain(version);

	await page.getByRole('main').locator('a[href$="#/licenses"]').click();
	await expect(page.getByRole('heading', { name: m.page_licenses(), level: 1 })).toBeVisible();
});

test.describe('on a phone', () => {
	const PHONE = 'Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 Mobile';
	test.use({ userAgent: PHONE, viewport: { width: 390, height: 844 } });

	test('a report names the computer of LedFx, and nothing else goes to GitHub', async ({
		page,
		request
	}) => {
		const system = await (await request.get('/api/v2/system')).json();
		// As on a Raspberry Pi: its "+" would arrive as a space.
		const platform = 'Linux-6.6.74+rpt-rpi-v8-aarch64-with-glibc2.36';
		await page.route('**/api/v2/system', (route) =>
			route.fulfill({ json: { ...system, platform, container: false } })
		);
		await page.goto('/#/about');

		const problem = page.getByRole('link', { name: m.about_link_problem() });
		const version = m.about_version_unreleased({ version: system.version });
		const install = m.installed_source();
		await expect
			.poll(async () => [...new URL((await problem.getAttribute('href'))!).searchParams])
			.toEqual(Object.entries({ template: 'bug_report.yml', version, system: platform, install }));

		await page.getByRole('button', { name: m.about_details_copy() }).click();
		await expect(page.getByText(m.copy_button_done(), { exact: true })).toBeVisible();
		const report = await pasted(page);
		for (const fact of [version, platform, install, PHONE]) expect(report).toContain(fact);
	});
});

test('copies on an address without https too', async ({ page }) => {
	await page.goto('/#/about');
	// As browsers have it on http://192.0.2.1:8888.
	await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
	await page.getByRole('button', { name: m.about_details_copy() }).click();
	await expect(page.getByText(m.copy_button_done(), { exact: true })).toBeVisible();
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
