import type { Page } from '@playwright/test';

const TRACK = {
	title: 'Steady Beat',
	artist: 'Test Bed',
	album: 'Generated',
	track_id: null,
	song_id: null,
	url: null,
	position_ms: null,
	duration_ms: null,
	is_playing: null
};

/** Makes up a track, as no player is here. The test bed has a real one. */
export async function play(
	page: Page,
	answer: () => { source?: string; track?: object | null; artwork?: object; actions?: string[] }
) {
	await page.route('**/api/v2/now-playing', async (route) => {
		if (route.request().method() !== 'GET') return route.fallback();
		// A page that moves on meanwhile no longer wants the answer.
		const response = await route.fetch().catch(() => undefined);
		const json = await response?.json().catch(() => undefined);
		if (!json) return;
		const { track, ...rest } = answer();
		const made = { ...json, ...rest, track: track === null ? null : { ...TRACK, ...track } };
		await route.fulfill({ json: made }).catch(() => {});
	});
}
