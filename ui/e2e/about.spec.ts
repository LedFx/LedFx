import { pasted } from './fixtures/clipboard';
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

		const problem = page.getByRole('link', { name: 'Report a problem' });
		const version = `${system.version}, not a release`;
		const install = 'From its source code';
		await expect
			.poll(async () => [...new URL((await problem.getAttribute('href'))!).searchParams])
			.toEqual(Object.entries({ template: 'bug_report.yml', version, system: platform, install }));

		await page.getByRole('button', { name: 'Copy' }).click();
		await expect(page.getByText('Copied', { exact: true })).toBeVisible();
		const lines = (await pasted(page)).split('\n');
		expect(lines).toContain(`System: ${platform}`);
		expect(lines).toContain(`Installed: ${install}`);
		expect(lines).toContain(`Browser: ${PHONE}`);
	});
});

test('copies on an address without https too', async ({ page }) => {
	await page.goto('/#/about');
	// As browsers have it on http://192.0.2.1:8888.
	await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
	await page.getByRole('button', { name: 'Copy' }).click();
	await expect(page.getByText('Copied', { exact: true })).toBeVisible();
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
