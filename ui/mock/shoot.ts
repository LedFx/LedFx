// Takes the pictures in pictures/, of the page with a throwaway LedFx that has only dummy devices.
import { chromium, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { json, ledfxPython, startLedfx } from '../scripts/ledfx.ts';

interface Named {
	id: string;
	name: string;
}
interface Device extends Named {
	pixel_count: number;
}

interface Shot {
	name: string;
	device: string;
	/** What the bar below the picture says after "Mockup, made-up lights". */
	about: string;
	theme?: 'dark' | 'light';
	phone?: boolean;
	/** The page doesn't change for this device. */
	asToday?: boolean;
	/** Only for this picture. A light that starts turns off the others on its LEDs. */
	on?: string;
	off?: string[];
}
const ON_THE_STRIP = ['Sofa', 'TV', 'Bookshelf'];
const SHOTS: Shot[] = [
	{ name: 'strip-dark', device: 'Living room strip', about: 'a strip with three lights' },
	{
		name: 'strip-light',
		device: 'Living room strip',
		about: 'a strip with three lights',
		theme: 'light'
	},
	{ name: 'matrix', device: 'Window matrix', about: 'a matrix of 16 × 16 with two lights' },
	{ name: 'overlap', device: 'Hallway strip', about: 'two lights use the same LEDs' },
	{
		name: 'own-light-on',
		device: 'Living room strip',
		about: 'the light of the whole strip is on',
		on: 'Living room strip',
		off: ON_THE_STRIP
	},
	{
		name: 'all-off',
		device: 'Living room strip',
		about: 'all three lights are off',
		off: ON_THE_STRIP
	},
	{
		name: 'six-lights-phone',
		device: 'Attic strip',
		about: 'six lights, on a phone',
		phone: true
	},
	{
		name: 'today-one-light',
		device: 'Desk strip',
		about: 'one light on the device',
		asToday: true
	},
	{
		name: 'today-whole-room-light',
		device: 'Ceiling strip',
		about: '“Whole room” uses all LEDs of this device and of another one',
		asToday: true
	}
];
const FRAMES = 36;
const FRAME_MS = 100;

const here = import.meta.dirname;
const pictures = join(here, 'pictures');
mkdirSync(pictures, { recursive: true });
const frames = mkdtempSync(join(tmpdir(), 'ledfx-mock-'));
const ledfx = await startLedfx({ config: join(here, 'config.json') });
const browser = await chromium.launch();

const get = async <T>(path: string) => json<T>(await fetch(`${ledfx.url}/api/v2${path}`));
async function patch(path: string, body: object) {
	const response = await fetch(`${ledfx.url}/api/v2${path}`, {
		method: 'PATCH',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	});
	if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`);
}

const devices = await get<Device[]>('/devices');
const lights = await get<Named[]>('/virtuals');
const idOf = (from: Named[], name: string) => {
	const found = from.find((each) => each.name === name);
	if (!found) throw new Error(`config.json has no "${name}".`);
	return found.id;
};
const turn = (name: string, active: boolean) =>
	patch(`/virtuals/${idOf(lights, name)}`, { active });

/** The page is told that the dummies are WLEDs, so that it looks as it does for most people. */
interface DeviceSchema {
	type: string;
	schema: { properties: Record<string, { default?: unknown }> };
}
const wled = (await get<DeviceSchema[]>('/schemas/device')).find(({ type }) => type === 'wled')!;
const defaults = Object.fromEntries(
	Object.entries(wled.schema.properties)
		.filter(([, field]) => 'default' in field)
		.map(([name, field]) => [name, field.default])
);
const asWled = (device: Device, index: number) => {
	const address = `192.0.2.${21 + index}`;
	const { name, pixel_count } = device;
	const config = { ...defaults, name, pixel_count, ip_address: address };
	return { ...device, type: 'wled', contact: 'answers', address, config };
};

async function open({ device, theme = 'dark', phone = false }: Shot) {
	const page = await browser.newPage({
		viewport: phone ? { width: 390, height: 844 } : { width: 1280, height: 860 },
		deviceScaleFactor: phone ? 2 : 1.5,
		colorScheme: theme
	});
	page.on('pageerror', (error) => console.error('The page failed:', error));
	await page.route(/\/api\/v2\/devices$/, async (route) => {
		const response = await route.fetch();
		const real: Device[] = await response.json();
		await route.fulfill({ response, json: real.map(asWled) });
	});
	// There is no sound input here, and the page would say so on top.
	await page.route(/\/audio\/devices$/, async (route) => {
		const response = await route.fetch();
		const audio: object = await response.json();
		await route.fulfill({ response, json: { ...audio, state: 'idle', reason: null } });
	});
	await page.goto(`${ledfx.url}/#/devices/${idOf(devices, device)}`);
	await page.getByRole('heading', { level: 1, name: device }).waitFor();
	// The version of a checkout is long, and says nothing here.
	await page.addStyleTag({
		content: "a[href$='#/about'].tabular-nums { visibility: hidden }"
	});
	await page.waitForTimeout(1500);
	return page;
}

const GEIST = readFileSync(
	join(here, '../node_modules/@fontsource-variable/geist/files/geist-latin-wght-normal.woff2')
).toString('base64');
const FONT = `@font-face { font-family: Geist; src: url(data:font/woff2;base64,${GEIST}) }`;

/** A page that only shows what is put together here: the drawing, and the bars below the pictures. */
async function openPaper(width: number, scale: number) {
	return browser.newPage({ viewport: { width, height: 100 }, deviceScaleFactor: scale });
}
/** With a bar below it that says what it is, also where the picture is shown alone. */
async function withBar(paper: Page, picture: Buffer, text: string) {
	await paper.setContent(`<style>${FONT}
		body { margin: 0; background: #f0f0f0; color: #1e1e1e; font: 13px Geist }
		img { display: block; width: 100% }
		p { margin: 0; padding: 7px 12px }
	</style><img src="data:image/png;base64,${picture.toString('base64')}"><p>${text}</p>`);
	await paper.evaluate(() => document.fonts.ready);
	return paper.screenshot({ fullPage: true });
}

async function draw() {
	const paper = await openPaper(774, 2);
	await paper.setContent(
		`<style>${FONT} body { margin: 0 } svg { display: block; font: 15px Geist }</style>` +
			readFileSync(join(here, 'one-device-three-lights.svg'), 'utf8')
	);
	await paper.evaluate(() => document.fonts.ready);
	await paper.screenshot({ path: join(pictures, 'one-device-three-lights.png'), fullPage: true });
	await paper.close();
}

async function take(shot: Shot) {
	for (const name of shot.off ?? []) await turn(name, false);
	if (shot.on) await turn(shot.on, true);
	const page = await open(shot);
	const paper = await openPaper(shot.phone ? 390 : 1280, shot.phone ? 2 : 1.5);
	const what = shot.asToday ? 'The page as it is today, made-up lights' : 'Mockup, made-up lights';
	const picture = await withBar(paper, await page.screenshot(), `${what} · ${shot.about}`);
	writeFileSync(join(pictures, `${shot.name}.png`), picture);
	await paper.close();
	await page.close();
	if (shot.on) await turn(shot.on, false);
	for (const name of shot.off ?? []) await turn(name, true);
}

async function film() {
	const page = await open(SHOTS[0]!);
	const heading = page.getByRole('heading', { name: 'Which light uses which LEDs' });
	const box = (await heading.locator('xpath=ancestor::section[1]').boundingBox())!;
	const clip = { x: box.x - 10, y: box.y - 10, width: box.width + 20, height: box.height + 20 };
	const taken: Buffer[] = [];
	const start = performance.now();
	for (let i = 0; i < FRAMES; i++) {
		await page.waitForTimeout(Math.max(0, start + i * FRAME_MS - performance.now()));
		taken.push(await page.screenshot({ clip }));
	}
	await page.close();
	const paper = await openPaper(Math.round(clip.width), 1.5);
	for (const [i, picture] of taken.entries()) {
		const frame = await withBar(paper, picture, 'Mockup, made-up lights');
		writeFileSync(join(frames, `${String(i).padStart(3, '0')}.png`), frame);
	}
	await paper.close();
	const target = join(pictures, 'strip-moving.webp');
	execFileSync(ledfxPython(), [join(here, 'film.py'), frames, target, String(FRAME_MS)]);
}

try {
	await patch('/system/migration-report', { acknowledged: true });
	await draw();
	for (const shot of SHOTS) await take(shot);
	await film();
} finally {
	await browser.close();
	await ledfx.stop();
	rmSync(frames, { recursive: true, force: true });
}
