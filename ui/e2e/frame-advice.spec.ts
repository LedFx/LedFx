import type { Locator } from '@playwright/test';
import { expect, SHELF, test } from './fixtures/ledfx';
import { faults } from './fixtures/faults';
import { measure } from './fixtures/frame-rate';
import { m } from '../src/lib/paraglide/messages.js';

/** The page that "What to do" opens. */
async function leadsTo(advice: Locator) {
	const context = advice.page().context();
	await context.route(/docs\.ledfx\.app/, (route) => route.fulfill({ body: 'The docs' }));
	const opened = context.waitForEvent('page');
	await advice.getByRole('button', { name: m.frame_rate_what_to_do() }).click();
	const docs = await opened;
	await docs.waitForURL(/docs\.ledfx\.app/);
	return docs.url();
}

// A dummy light has no Wi-Fi: the measurements here are made up.
test('says why a light is slow, once the numbers have said so for a while', async ({ page }) => {
	await measure(page, () => ({
		devices: [
			{
				device_id: 'dev_7h3k9m2qpx',
				name: null,
				firmware_version: null,
				pixel_count: null,
				sent_fps: 61,
				fps: 60,
				signal_percent: 40,
				rssi_dbm: -80,
				wifi_sleeps: false
			}
		]
	}));
	await page.goto(`/#/lights/${SHELF}`);
	const rate = page.getByLabel(m.frame_rate_label(), { exact: true });
	const advice = page.getByRole('listitem').filter({ hasText: m.frame_rate_advice_wifi() });
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(advice).toBeHidden();
	await expect(rate).toBeHidden();
	await expect(advice).toBeVisible({ timeout: 25_000 });
	await expect(rate).toBeHidden();
	expect(await faults(page)).toEqual([]);
	expect(await leadsTo(advice)).toMatch(
		/docs\.ledfx\.app\/en\/(stable|latest)\/troubleshoot\/network\.html/
	);
});

test('says that it isn’t the light’s own effect when LedFx is busy with something else', async ({
	page
}) => {
	await measure(page, () => ({ fps: 27, render_ms_average: 0.2, late_ms_average: 20 }));
	await page.goto(`/#/lights/${SHELF}`);
	const advice = page.getByRole('listitem').filter({ hasText: m.frame_rate_what_to_do() });
	await expect(advice).toContainText(m.frame_rate_advice_others(), {
		timeout: 10_000
	});
	await expect(advice).not.toContainText(m.frame_rate_advice_effect());
	expect(await leadsTo(advice)).toMatch(/network\.html#busy-with-others$/);
});

test('the advice has a place on the next visit, unless somebody closed it', async ({ page }) => {
	await measure(page, () => ({ fps: 22, render_ms_average: 40 }));
	const text = m.frame_rate_advice_effect();
	const message = page.getByRole('listitem').filter({ hasText: text });
	const place = page.getByRole('main').getByText(text);
	const title = (name: string) => page.getByRole('heading', { name, level: 1 });
	const comeBack = async () => {
		await page.getByRole('link', { name: m.page_scenes() }).first().click();
		await expect(title(m.page_scenes())).toBeVisible();
		await expect(message).toBeHidden();
		await page.goBack();
		await expect(title('Shelf strip')).toBeVisible();
	};
	await page.goto(`/#/lights/${SHELF}`);
	await expect(message).toBeVisible({ timeout: 10_000 });
	await expect(place).toBeHidden();
	await comeBack();
	await expect(place).toBeVisible({ timeout: 1000 });
	await expect(message).toBeHidden();
	await expect(
		page.getByRole('main').getByRole('link', { name: m.frame_rate_what_to_do() })
	).toHaveAttribute('href', /network\.html#underpowered-host$/);

	await page.reload();
	await message.getByRole('button', { name: m.action_close() }).click({ timeout: 10_000 });
	await expect(title('Shelf strip')).toBeFocused();
	await comeBack();
	await expect(place).toBeHidden();
	await expect(message).toBeHidden();
});

test('while all is well the numbers show only for whoever asked for them', async ({ page }) => {
	await measure(page, () => ({}));
	await page.goto(`/#/lights/${SHELF}`);
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await settings.getByRole('button', { name: m.schema_form_advanced() }).click();
	const asked = settings.locator('[data-field="diag"]').getByRole('switch');
	const rate = page.getByLabel(m.frame_rate_label(), { exact: true });
	await asked.click();
	await expect(rate).toContainText(m.frame_rate_per_second({ fps: 61 }));
	await asked.click();
	await expect(rate).toBeHidden();
});

test('never says that the light shows more than LedFx sends', async ({ page }) => {
	const wled = {
		device_id: 'dev_7h3k9m2qpx',
		name: null,
		firmware_version: null,
		pixel_count: null,
		signal_percent: 80,
		rssi_dbm: -50,
		wifi_sleeps: false
	};
	let measured = { fps: 30, devices: [{ ...wled, sent_fps: 29 as number | null, fps: 40 }] };
	await measure(page, () => ({ target_fps: 30, ...measured }));
	await page.goto(`/#/lights/${SHELF}`);
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await settings.getByRole('button', { name: m.schema_form_advanced() }).click();
	const asked = settings.locator('[data-field="diag"]').getByRole('switch');
	const rate = page.getByLabel(m.frame_rate_label(), { exact: true });
	const shows = rate.locator('div', { hasText: m.frame_rate_shows() });
	await asked.click();
	await expect(shows).toContainText(m.frame_rate_per_second({ fps: 29 }));
	// Not counted yet: then it is at most what LedFx draws.
	measured = { fps: 28, devices: [{ ...wled, sent_fps: null, fps: 40 }] };
	await expect(shows).toContainText(m.frame_rate_per_second({ fps: 28 }));
	// Fewer is what the number is for.
	measured = { fps: 30, devices: [{ ...wled, sent_fps: 30, fps: 25 }] };
	await expect(shows).toContainText(m.frame_rate_per_second({ fps: 25 }));
	await asked.click();
	await expect(rate).toBeHidden();
});

test('says that the Wi-Fi of a light sleeps, when it falls behind', async ({ page }) => {
	await measure(page, () => ({
		devices: [
			{
				device_id: 'dev_7h3k9m2qpx',
				name: null,
				firmware_version: null,
				pixel_count: null,
				sent_fps: 61,
				fps: 38,
				signal_percent: 80,
				rssi_dbm: -50,
				wifi_sleeps: true
			}
		]
	}));
	await page.goto(`/#/lights/${SHELF}`);
	const advice = page.getByRole('listitem').filter({ hasText: m.frame_rate_what_to_do() });
	await expect(advice).toContainText(m.frame_rate_advice_sleep(), { timeout: 25_000 });
	expect(await leadsTo(advice)).toMatch(/network\.html#general-network-health$/);
});
