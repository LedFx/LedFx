import type { Page } from '@playwright/test';

/**
 * Keeps every place that something to press or read has, in each frame. Buttons no longer go down by
 * a pixel while they are pressed: nothing else moves with them, so that doesn't count.
 */
export const watchPlaces = (page: Page) =>
	page.evaluate(() => {
		const style = document.createElement('style');
		style.textContent = '[data-slot=button]:active { translate: none !important }';
		document.head.append(style);
		const seen: string[] = [];
		Object.assign(window, { seen });
		const look = () => {
			const all = document.querySelectorAll('a, button, input, h1, h2, h3, dl, [role=status]');
			const places = [...all].flatMap((each) => {
				// A message lies over the page, and what a line says has the room of the line.
				if (each.closest('[data-sonner-toaster]') || each.parentElement?.closest('[role=status]'))
					return [];
				const { x, y, width, height } = each.getBoundingClientRect();
				return [[each.tagName, x, y, width, height].join(' ')];
			});
			const now = places.join('\n');
			if (now !== seen.at(-1)) seen.push(now);
			requestAnimationFrame(look);
		};
		look();
	});
/** The layouts since then: one, if nothing has moved. */
export const placesSeen = (page: Page) =>
	page.evaluate(async () => {
		for (let i = 0; i < 3; i++) await new Promise(requestAnimationFrame);
		return (window as unknown as { seen: string[] }).seen;
	});
