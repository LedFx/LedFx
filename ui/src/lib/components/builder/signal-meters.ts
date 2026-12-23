import type { Heard } from '$lib/api/live';

const FADE_MS = 300;

/**
 * Shows what is heard on the meters in an element, each with the id of its signal in data-meter.
 * Straight on the page, as it comes many times a second.
 */
export const metersIn =
	(root: HTMLElement) =>
	({ levels, hits }: Heard): void => {
		for (const meter of root.querySelectorAll<HTMLElement>('[data-meter]')) {
			const signal = meter.dataset.meter!;
			const level = levels[signal];
			if (level !== undefined) meter.style.scale = `${level} 1`;
			else if (hits.has(signal)) meter.animate({ scale: ['1 1', '0 1'] }, FADE_MS);
		}
	};
