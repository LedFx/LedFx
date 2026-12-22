import { expect, test } from './fixtures.ts';

test('LedFx serves this UI', async ({ page }) => {
	await page.goto('/');
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	expect((await page.request.get('/api/v2/system')).ok()).toBe(true);
});
