// Not a test: "npm run screenshots" writes the pictures of the guides (docs/) with it.
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { APIRequestContext, Page } from '@playwright/test';
import { chooseInput, playBeat } from '../scripts/sound.ts';
import { FIXTURE_CONFIG, startLedfx } from '../scripts/ledfx.ts';
import { DESK, PANEL, ROOM, SHELF, test } from './fixtures/ledfx';
import { NO_VERSION } from './fixtures/pictures';
import { m } from '../src/lib/paraglide/messages.js';

test.skip(!process.env.SCREENSHOTS, 'only with SCREENSHOTS=1');
// Set here, it gives this file a LedFx of its own: the other pictures make scenes of the same names.
test.use({ config: FIXTURE_CONFIG });

const PICTURES = join(import.meta.dirname, '../../docs/_static/guide');

const shoot = async (page: Page, name: string, address: string, height = 750, width = 1200) => {
	await page.setViewportSize({ width, height });
	await page.goto(address);
	await snap(page, name);
};
const snap = async (page: Page, name: string) => {
	await page.waitForTimeout(1500); // a few frames of the previews
	const path = join(PICTURES, `${name}.jpg`);
	await page.screenshot({ path, type: 'jpeg', quality: 80, ...NO_VERSION });
};
const make = async (request: APIRequestContext, path: string, data: object) =>
	(await request.post(path, { data })).json();

test('picture of the first steps', async ({ page }) => {
	const fresh = await startLedfx({
		config: join(import.meta.dirname, 'fixtures/empty-config.json')
	});
	try {
		await shoot(page, 'first-steps', `${fresh.url}/#/`, 500);
	} finally {
		await fresh.stop();
	}
});

test('pictures of the guides', async ({ page, request, ledfx }) => {
	test.setTimeout(60_000);
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await page.waitForTimeout(300);
	await chooseInput(ledfx.url, 'Kitchen radio');
	// With LEDs, a light's page doesn't say that it is only on the screen. This one sends nothing.
	const real = { name: 'Hall', ip_address: '127.0.0.1', pixel_count: 30 };
	await make(request, '/api/v2/devices', { type: 'ddp', config: real });
	await shoot(page, 'light', `/#/lights/${PANEL}`);
	await shoot(page, 'layout', `/#/light-layout/${PANEL}`);

	const scene = async (name: string, virtual_id: string, type: string, gradient: string) => {
		const virtuals = [{ virtual_id, action: 'activate', effect: { type, config: { gradient } } }];
		return (await make(request, '/api/v2/scenes', { name, virtuals })).id;
	};
	const scenes = [
		await scene('Evening', SHELF, 'gradient', 'Sunset'),
		await scene('Film night', DESK, 'fade', 'Ocean'),
		await scene('Party', PANEL, 'equalizer2d', 'Dancefloor')
	];
	const items = scenes.map((scene_id) => ({ scene_id }));
	await make(request, '/api/v2/playlists', { name: 'Friday', items, default_duration_ms: 30_000 });
	await shoot(page, 'scenes', '/#/scenes', 540);

	const recipes = await (await request.get('/api/v2/effect-recipes')).json();
	const recipe = recipes.find(({ id }: { id: string }) => id === 'kick-sparks');
	const mine = await make(request, '/api/v2/effects', {
		name: 'Kick sparks',
		definition: recipe.definition
	});
	const run = (type: string) => request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type } });
	await run(mine.id);
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: m.own_effect_layers() }).click();
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await snap(page, 'layers');
	await run('rainbow');

	const { id } = await make(request, '/api/v2/pad-sets', { name: 'Living room' });
	await request.patch(`/api/v2/pad-sets/${id}`, { data: { virtual_ids: [SHELF, PANEL] } });
	await shoot(page, 'pads', `/#/pads/${id}`);

	const grid = {
		rows: 1,
		columns: 4,
		pads: ['red', 'orange', 'blue', 'purple'].map((color) => ({ color }))
	};
	await request.patch(`/api/v2/pad-sets/${id}`, { data: { grid } });
	await request.post(`/api/v2/scenes/${scenes[0]}/activate`);
	await shoot(page, 'live', '/#/live', 844, 390); // a phone
	beat.stop();
});

test('moving picture of the lights, for the README', async ({ page, playwright }) => {
	test.setTimeout(120_000);
	// Of its own: the pictures above change the lights.
	const ledfx = await startLedfx({ config: FIXTURE_CONFIG });
	const work = mkdtempSync(join(tmpdir(), 'ledfx-film-'));
	const request = await playwright.request.newContext({ baseURL: ledfx.url });
	let beat: Awaited<ReturnType<typeof playBeat>> | undefined;
	try {
		beat = await playBeat(ledfx.url, 'Kitchen radio');
		await page.waitForTimeout(300);
		await chooseInput(ledfx.url, 'Kitchen radio');
		const run = (id: string, type: string, config: object) =>
			request.put(`/api/v2/virtuals/${id}/effect`, { data: { type, config } });
		const add = async (name: string) => {
			const config = { name, pixel_count: 512 };
			const device = await make(request, '/api/v2/devices', { type: 'dummy', config });
			const id = device.own_virtual_id;
			await request.patch(`/api/v2/virtuals/${id}`, { data: { config: { rows: 16 } } });
			return id;
		};
		await run(await add('Bookcase'), 'soap2d', { gradient: 'Dancefloor' });
		await run(await add('Curtain'), 'concentric', { gradient: 'Rainbow' });
		await run(DESK, 'crawler', { gradient: 'Rainbow' });
		await run(PANEL, 'plasma2d', { gradient: 'Rainbow' });
		await run(SHELF, 'lava_lamp', {});
		await request.delete(`/api/v2/virtuals/${ROOM}`); // it would be off: it uses LEDs of others
		await page.setViewportSize({ width: 1200, height: 1000 });
		await page.goto(`${ledfx.url}/#/`);
		await page.getByRole('button', { name: m.first_steps_close() }).click();
		await page.waitForTimeout(3000);

		const FPS = 10;
		const clip = { x: 0, y: 0, width: 1200, height: 612 };
		const started = performance.now();
		for (let i = 0; i < 6 * FPS; i++) {
			await page.waitForTimeout(Math.max(0, started + (i * 1000) / FPS - performance.now()));
			writeFileSync(join(work, `${100 + i}.png`), await page.screenshot({ clip, ...NO_VERSION }));
		}
		const frames = ['-framerate', `${FPS}`, '-start_number', '100', '-i', join(work, '%d.png')];
		const webp = ['-loop', '0', '-quality', '70', join(PICTURES, 'lights.webp')];
		execFileSync('ffmpeg', ['-y', ...frames, ...webp], { stdio: 'ignore' });
	} finally {
		beat?.stop();
		await request.dispose();
		await ledfx.stop();
		rmSync(work, { recursive: true });
	}
});

test('pictures of the effects, for their pages', async ({ page, playwright }) => {
	test.setTimeout(240_000);
	const EFFECTS = join(import.meta.dirname, '../../docs/_static/effects');
	const ledfx = await startLedfx({ config: FIXTURE_CONFIG });
	const work = mkdtempSync(join(tmpdir(), 'ledfx-effects-'));
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	const request = await playwright.request.newContext({ baseURL: ledfx.url });
	const ffmpeg = (...args: string[]) =>
		execFileSync('ffmpeg', ['-y', ...args], { stdio: 'ignore' });
	try {
		await page.waitForTimeout(300);
		await chooseInput(ledfx.url, 'Kitchen radio');
		const add = async (name: string, pixel_count: number, rows: number) => {
			const device = await make(request, '/api/v2/devices', {
				type: 'dummy',
				config: { name, pixel_count }
			});
			const id: string = device.own_virtual_id;
			await request.patch(`/api/v2/virtuals/${id}`, { data: { config: { rows } } });
			return id;
		};
		const matrix = await add('Film', 1024, 32);
		const strip = await add('Film strip', 60, 1);
		await page.setViewportSize({ width: 1200, height: 1000 });

		/** The part of the page with the LEDs of a light that runs the effect. */
		const run = async (light: string, type: string, settings: object, preset?: string) => {
			const answer = preset
				? await request.post(`/api/v2/virtuals/${light}/apply-preset`, {
						data: { type, preset_id: preset }
					})
				: await request.put(`/api/v2/virtuals/${light}/effect`, {
						data: { type, config: settings }
					});
			if (!answer.ok()) throw new Error(`${type}: ${await answer.text()}`);
			await page.goto(`${ledfx.url}/#/lights/${light}`);
			const canvas = page.getByTestId('preview').first();
			await canvas.waitFor();
			await page.waitForTimeout(2500);
			const box = (await canvas.boundingBox())!;
			if (light === strip) return box;
			return { ...box, x: box.x + (box.width - box.height) / 2, width: box.height };
		};
		const film = async (
			file: string,
			light: string,
			type: string,
			settings = {},
			preset?: string
		) => {
			const clip = await run(light, type, settings, preset);
			const started = performance.now();
			for (let i = 0; i < 40; i++) {
				await page.waitForTimeout(Math.max(0, started + i * 100 - performance.now()));
				writeFileSync(join(work, `${100 + i}.png`), await page.screenshot({ clip }));
			}
			const frames = ['-framerate', '10', '-start_number', '100', '-i', join(work, '%d.png')];
			ffmpeg(...frames, '-loop', '0', '-quality', '60', join(EFFECTS, file));
		};
		await film('matrix/concentric/fire.webp', matrix, 'concentric', {}, 'fire-explosion');
		await film('matrix/digitalrain/default.webp', matrix, 'digitalrain2d');
		await film('matrix/flame/fire.webp', matrix, 'flame2d', {}, 'fire');
		await film('matrix/smoke/default.webp', matrix, 'smoke2d');
		await film('matrix/soap/default.webp', matrix, 'soap2d');
		await film('matrix/waterfall/rgb.webp', matrix, 'waterfall2d', {}, 'rgb');
		await film('simple/spotlight/default.webp', strip, 'spotlight');

		const number = await run(matrix, 'number', { value_source: 'BPM', decimal_digits: 0 });
		const jpeg = { type: 'jpeg', quality: 80 } as const;
		await page.screenshot({ path: join(EFFECTS, 'matrix/number/bpm.jpg'), clip: number, ...jpeg });

		// Radial's shapes, of a strip that shows a still rainbow.
		await run(strip, 'gradient', {});
		const shapes = [
			{ edges: 0 },
			{ edges: 1 },
			{ edges: 2 },
			{ edges: 3 },
			{ edges: 5 },
			{ edges: 5, polygon: false },
			{ edges: 5, star: -0.11 },
			{ edges: 5, star: 0.28 },
			{ twist: 1 },
			{ twist: 3 }
		];
		for (const [i, shape] of shapes.entries()) {
			const clip = await run(matrix, 'radial', { source_virtual: strip, ...shape });
			writeFileSync(join(work, `shape${i}.png`), await page.screenshot({ clip }));
		}
		const tiles = 'scale=200:-1,tile=5x2:padding=6:color=white';
		ffmpeg(
			'-i',
			join(work, 'shape%d.png'),
			'-vf',
			tiles,
			join(EFFECTS, 'matrix/radial/shapes.jpg')
		);
	} finally {
		beat.stop();
		await request.dispose();
		await ledfx.stop();
		rmSync(work, { recursive: true });
	}
});
