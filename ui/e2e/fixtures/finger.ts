import { test, type Page } from '@playwright/test';

interface Point {
	x: number;
	y: number;
}

/** Drags with a finger. Only Chromium lets a test do that, so the test is skipped elsewhere. */
export async function dragWithFinger(page: Page, from: Point, to: Point): Promise<void> {
	const browser = page.context().browser()?.browserType().name();
	test.skip(browser !== 'chromium', 'only Chromium can imitate a finger that drags');
	const session = await page.context().newCDPSession(page);
	const send = (type: 'touchStart' | 'touchMove' | 'touchEnd', touchPoints: Point[]) =>
		session.send('Input.dispatchTouchEvent', { type, touchPoints });
	const STEPS = 8;
	await send('touchStart', [from]);
	for (let step = 1; step <= STEPS; step++) {
		const part = step / STEPS;
		await send('touchMove', [
			{ x: from.x + (to.x - from.x) * part, y: from.y + (to.y - from.y) * part }
		]);
	}
	await send('touchEnd', []);
}
