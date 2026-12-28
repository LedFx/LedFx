// What comes or goes by itself moves nothing that somebody may be about to press.
import type { APIRequestContext, Page } from '@playwright/test';
import type { components } from '../src/lib/api/generated/v2';
import { expect, read, test } from './fixtures/ledfx';
import { everyPage } from './fixtures/pages';
import { answerFound, foundEntry, noticesOf } from './fixtures/searches';

type Schemas = components['schemas'];

const NO_SOUND = 'The sound card is gone.';
const TROUBLE = {
	code: null,
	message: null,
	reason: 'It doesn’t answer.',
	since: '2026-12-28T12:00:00Z'
};
const TRACK = {
	title: 'Steady Beat',
	artist: 'Test Bed',
	album: 'Generated',
	song_id: null,
	url: null,
	position_ms: 1000,
	duration_ms: 90_000,
	is_playing: true
};

/** What LedFx says of itself once everything happens at once, by where it is read and what tells of it. */
async function everything(request: APIRequestContext) {
	const [playlist] = await read(request, '/api/v2/playlists');
	const scene = playlist.items[0].scene_id;
	return [
		[
			'system',
			'system',
			(now: Schemas['SystemInfo']) => ({ ...now, lights_off: true, restart_required: true })
		],
		[
			'audio/devices',
			'audio_device',
			(now: Schemas['AudioDevices']) => ({ ...now, state: 'failed', reason: NO_SOUND })
		],
		[
			'devices',
			'device',
			(now: object[]) => now.map((device) => ({ ...device, online: false, trouble: TROUBLE }))
		],
		[
			'integrations',
			'integration',
			(now: object[]) =>
				now.map((each) => ({ ...each, active: true, state: 'failed', trouble: TROUBLE }))
		],
		[
			'playlist-player',
			'playlist_player',
			(now: Schemas['PlaylistPlayer']) => ({
				...now,
				playlist_id: playlist.id,
				scene_id: scene,
				scene_ids: [scene],
				position: 0,
				duration_ms: 30_000,
				remaining_ms: 20_000,
				paused: true
			})
		],
		[
			'now-playing',
			'now_playing',
			(now: Schemas['NowPlaying']) => ({ ...now, source: 'mpris', track: TRACK })
		]
	] as const;
}

/** Keeps where everything is that can be pressed. */
const keepPlaces = (page: Page) =>
	page.evaluate(() => {
		const all = [...document.querySelectorAll('nav, main')].flatMap((part) => [
			...part.querySelectorAll('a, button, input, [role=button], [role=slider], [tabindex="0"]')
		]);
		const places = all
			.filter((each) => each.checkVisibility({ visibilityProperty: true }))
			.map((each) => [each, each.getBoundingClientRect()] as const);
		Object.assign(window, { places });
	});

/** What is no longer there, and by how many pixels to the right and down it moved. */
const moved = (page: Page) =>
	page.evaluate(async () => {
		for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);
		const { places } = window as unknown as { places: [HTMLElement, DOMRect][] };
		return places.flatMap(([each, was]) => {
			if (!each.checkVisibility({ visibilityProperty: true })) return [];
			const now = each.getBoundingClientRect();
			const by = [now.x - was.x, now.y - was.y].map(Math.round);
			const name = each.getAttribute('aria-label') || each.innerText || each.id;
			return by.some(Boolean) ? [`${name.trim().slice(0, 40)}: ${by}`] : [];
		});
	});

for (const width of [1280, 390, 320]) {
	test(`nothing moves by itself on a page of ${width} pixels`, async ({ page, request }) => {
		test.setTimeout(6 * test.info().timeout);
		await page.setViewportSize({ width, height: 800 });
		const pages = await everyPage(request);
		const news = await everything(request);
		let isBusy = false;
		for (const [path, , change] of news) {
			await page.route(`**/api/v2/${path}`, async (route) => {
				if (route.request().method() !== 'GET') return route.fallback();
				const response = await route.fetch();
				const json = await response.json();
				// The computer of a test has no sound, which its LedFx says at once.
				const calm = path === 'audio/devices' ? { ...json, state: 'idle', reason: null } : json;
				await route.fulfill({ json: isBusy ? change(json as never) : calm });
			});
		}
		const tell = await noticesOf(page);
		const find = await answerFound(page, {});
		/** LedFx says that all of it changed, and the page has read it. */
		const turn = async (busy: boolean) => {
			const paths = ['found-devices', ...news.map(([path]) => path)];
			const reads = paths.map((path) =>
				page.waitForResponse((response) => response.url().endsWith(`/api/v2/${path}`))
			);
			isBusy = busy;
			for (const [, resource] of news) tell(resource, null);
			find({
				items: busy ? ['Attic', 'Cellar'].map((key) => foundEntry({ key, type: 'wled' })) : []
			});
			await Promise.all(reads);
			const isSaid = page.getByText(NO_SOUND).first();
			// The page with nothing but the pixels says nothing.
			if (!page.url().includes('/full-screen/'))
				await expect(isSaid).toBeVisible({ visible: busy });
		};

		for (const address of pages.addresses) {
			await page.goto('about:blank');
			await page.goto(address);
			await expect(page.getByRole('heading', { level: 1 }).first()).toBeAttached();
			await expect(page.getByRole('main')).not.toContainText('Loading…');
			await keepPlaces(page);
			await turn(true);
			expect.soft(await moved(page), `${address}, once it comes`).toEqual([]);

			// Now it is in its place, which it keeps when it goes.
			await page.reload();
			await expect(page.getByRole('heading', { level: 1 }).first()).toBeAttached();
			await expect(page.getByRole('main')).not.toContainText('Loading…');
			await keepPlaces(page);
			await turn(false);
			expect.soft(await moved(page), `${address}, once it goes`).toEqual([]);
		}
		await pages.clear();
	});
}
