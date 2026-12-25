import { startProxy } from '../scripts/services.ts';
import { expect, test } from './fixtures/ledfx';

test.use({ onlyV2: false });

test('the classic page is a click away, and leads back', async ({ page }) => {
	const missing: string[] = [];
	page.on('response', (response) => {
		if (response.status() === 404) missing.push(response.url());
	});
	await page.goto('/#/settings');
	await page.getByRole('link', { name: 'Classic page' }).click();
	await expect(page).toHaveURL(/\/classic\//);
	await expect(page.locator('#root')).not.toBeEmpty();
	expect(missing).toEqual([]);
	// Not by its role: the classic page may have a dialog open, which hides all else from it.
	await page.getByText('New page').click();
	await expect(page.getByRole('heading', { name: 'Desk' })).toBeVisible();
});

// Not its visualiser: that draws with WebGL, which crashes WebKit on a machine without a graphics card.
test('a link to what only the classic page has opens it there', async ({ page }) => {
	await page.goto('/#/User');
	await expect(page).toHaveURL(/\/classic\/#\/User/);
	await expect(page.locator('#root')).not.toBeEmpty();
});

test('it opens there too while the new page is open in the tab', async ({ page }) => {
	await page.goto('/#/settings');
	await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
	await page.goto('/#/User');
	await expect(page).toHaveURL(/\/classic\/#\/User/);
	// Not by way of the link, which would lead here again.
	await page.goBack();
	await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible();
});

test('it asks once about unsaved changes', async ({ page }) => {
	const asked: string[] = [];
	page.on('dialog', (dialog) => {
		asked.push(dialog.type());
		void dialog.accept();
	});
	await page.goto('/#/add-device/dummy');
	const form = page.getByRole('form', { name: 'Device settings' });
	await form.getByRole('textbox', { name: 'Name' }).fill('Shelf');
	await page.evaluate(() => void (location.hash = '#/User'));
	const question = page.getByRole('dialog', { name: 'Leave without saving?' });
	await question.getByRole('button', { name: 'Leave' }).click();
	await expect(page).toHaveURL(/\/classic\/#\/User/);
	expect(asked).toEqual([]);
});

test('a link to scenes of the classic page opens them here', async ({ page }) => {
	await page.goto('/#/Scenes');
	await expect(page.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
});

test('a Spotify login ends on the classic page', async ({ page, context, baseURL }) => {
	await context.route('https://accounts.spotify.com/api/token', (route) =>
		route.fulfill({
			headers: { 'access-control-allow-origin': '*' },
			json: { access_token: 'made-up', refresh_token: 'made-up', expires_in: 3600 }
		})
	);
	await context.route('https://api.spotify.com/**', (route) => route.abort());
	// The classic page leaves this when it sends someone to Spotify.
	await context.addCookies([{ name: 'verifier', value: 'made-up', url: baseURL! }]);
	await page.goto('/callback/?code=made-up#/Integrations?');
	await expect(page).toHaveURL(/\/classic\/#\/Integrations/);
	const names = (await context.cookies()).map(({ name }) => name);
	expect(names).toContain('access_token');
	await expect(page.locator('#root')).not.toBeEmpty();
});

// It asks for its scripts at the root, which is the other server's: it would be blank.
test('in a folder of another server nothing leads to the classic page', async ({ page, ledfx }) => {
	const proxy = await startProxy(ledfx.url, '/ingress/Ab-1');
	for (const [address, heading] of [
		['#/settings', 'Settings'],
		['#/about', 'About']
	] as const) {
		await page.goto(proxy.url + address);
		await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible();
		await expect(page.locator('a[href^="classic"]')).toHaveCount(0);
	}
	await page.goto(`${proxy.url}#/User`);
	await expect(page.getByRole('heading', { name: 'There is nothing here' })).toBeVisible();
	proxy.stop();
});
