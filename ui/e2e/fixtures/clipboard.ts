import type { Page } from '@playwright/test';

/** What was copied, pasted as a person would: only Chromium lets a test read it. */
export async function pasted(page: Page): Promise<string> {
	await page.evaluate(() => {
		const area = document.createElement('textarea');
		area.id = 'paste-here';
		document.body.append(area);
		area.focus();
	});
	const area = page.locator('#paste-here');
	await area.press('ControlOrMeta+v');
	const text = await area.inputValue();
	await area.evaluate((element) => element.remove());
	return text;
}
