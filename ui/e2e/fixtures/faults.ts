import AxeBuilder from '@axe-core/playwright';
import { expect, type Page } from '@playwright/test';
import { m } from '../../src/lib/paraglide/messages.js';

/** What is wrong, as "rule: element", so that a failure says what to change. */
export async function faults(page: Page): Promise<string[]> {
	await expect(page.getByText(m.shared_loading(), { exact: true })).toHaveCount(0);
	await page.waitForTimeout(300); // what LedFx still answers for it
	// Something that still fades in has too little contrast for a moment. A button that can be used
	// only now would begin to while axe looks.
	const still = await page.addStyleTag({ content: '* { transition: none !important; }' });
	await page.evaluate(() => {
		const ending = document
			.getAnimations()
			.filter((each) => each.effect?.getComputedTiming().endTime !== Infinity);
		return Promise.allSettled(ending.map((each) => each.finished));
	});
	const { violations } = await new AxeBuilder({ page })
		.setLegacyMode() // in the page itself, without another one for its frames: there are none
		.options({ resultTypes: ['violations'] }) // not what is in order, element by element
		.analyze();
	await still.evaluate((style: HTMLStyleElement) => style.remove());
	return violations.flatMap(({ id, nodes }) =>
		nodes.map(({ html, failureSummary }) => `${id}: ${html}\n${failureSummary}`)
	);
}
