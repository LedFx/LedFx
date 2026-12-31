// What an effect shows of others is changed where it is: the three effects that a Blender mixes, and the
// light that Radial bends.
import type { APIRequestContext, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { DESK, expect, lights, PANEL, SHELF, test } from './fixtures/ledfx';
import { isLit } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

interface Effect {
	type: string;
	config: object;
	parts?: Record<string, Effect | null>;
}
const devices: string[] = [];
const before = new Map<string, Effect | null>();

async function add(request: APIRequestContext, type: string, config: object): Promise<string> {
	const answer = await request.post('/api/v2/devices', { data: { type, config } });
	expect(answer, await answer.text()).toBeOK();
	const { id, own_virtual_id } = await answer.json();
	devices.push(id);
	return own_virtual_id;
}

async function run(request: APIRequestContext, light: string, type: string, config: object = {}) {
	const url = `/api/v2/virtuals/${light}/effect`;
	expect(await request.put(url, { data: { type, config } })).toBeOK();
}
/** Without a part, it has none: LedFx would take those that it had last on this light. */
async function blend(request: APIRequestContext, parts: Record<string, Effect> = {}, on = PANEL) {
	const answer = await request.put(`/api/v2/virtuals/${on}/effect`, {
		data: { type: 'blender', config: {}, parts }
	});
	expect(answer, await answer.text()).toBeOK();
}
const showing = (light: string) => ({
	type: 'another_light',
	config: { virtual_id: light }
});
/** Radial on the panel, with a light without LEDs to bend. */
async function bend(request: APIRequestContext) {
	const clouds = await add(request, 'dummy', { name: 'Clouds', pixel_count: 64 });
	await run(request, clouds, 'rainbow');
	await run(request, PANEL, 'radial', { source_virtual: clouds });
	return clouds;
}
const effectOf = async (request: APIRequestContext, light: string) =>
	(await lights(request)).find(({ id }) => id === light)!.effect as Effect;

const settings = (page: Page) => page.getByRole('region', { name: 'Settings' });
/** Of a part that the effect runs itself. */
const row = (page: Page, part: string) =>
	settings(page).getByRole('button', { name: new RegExp(`^${part}:`) });
/** Of what another light shows. */
const source = (page: Page) => settings(page).getByRole('button', { name: /^Source light, from/ });
const back = (page: Page) => page.getByRole('button', { name: /^Back to (Blender|Radial)$/ });

test.beforeEach(async ({ request }) => {
	for (const { id, effect } of await lights(request)) before.set(id, effect);
});
test.afterEach(async ({ request }) => {
	for (const light of [PANEL, SHELF, DESK]) {
		const effect = before.get(light);
		if (effect) await run(request, light, effect.type, effect.config);
		else await request.delete(`/api/v2/virtuals/${light}/effect`);
	}
	for (const id of devices.splice(0)) await request.delete(`/api/v2/devices/${id}`);
});

test('a Blender runs its mask itself, with the mix in sight', async ({ page, request }) => {
	await blend(request);
	const count = (await lights(request)).length;
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Panel', exact: true }).click();
	const mask = row(page, 'Mask');
	await expect(mask).toHaveAccessibleName('Mask: Choose an effect');
	await expect(settings(page).getByText('It decides what you see')).toBeVisible();
	expect(await faults(page)).toEqual([]);

	// From far down in the effects it leads back to where those for the mask begin.
	await page.evaluate(() => window.scrollTo(0, 3000));
	await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(500);
	await mask.click();
	const effects = page.getByRole('heading', { name: 'Effects for “Mask”' });
	await expect(effects).toBeFocused();
	await expect(effects).toBeInViewport();
	await expect(page.getByRole('heading', { name: 'Panel', level: 1 })).toBeVisible();
	await expect(page.getByLabel('Live preview of “Panel”', { exact: true })).toBeInViewport();
	await expect(page.getByRole('button', { name: 'Blender', exact: true })).toBeHidden();
	await expect(settings(page).getByText('Choose an effect to see its settings.')).toBeVisible();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: 'Rainbow', exact: true }).click();
	await expect(settings(page).getByRole('heading', { name: 'Rainbow', exact: true })).toBeVisible();
	const brightness = settings(page).getByRole('spinbutton', { name: 'Brightness', exact: true });
	await brightness.fill('40');
	await brightness.press('Enter');
	const partOf = async () => (await effectOf(request, PANEL)).parts!.mask;
	await expect.poll(partOf).toMatchObject({ type: 'rainbow', config: { brightness: 0.4 } });
	const picture = settings(page).getByLabel('Live preview of “Mask”', { exact: true });
	await expect.poll(() => isLit(picture)).toBe(true);
	expect(await faults(page)).toEqual([]);

	const presets = settings(page).getByRole('region', { name: 'Presets' });
	const cascade = presets.getByRole('button', { name: 'Cascade', exact: true });
	await expect(cascade).toHaveAttribute('aria-pressed', 'false');
	await cascade.click();
	await expect(cascade).toHaveAttribute('aria-pressed', 'true');
	await expect.poll(partOf).not.toMatchObject({ config: { brightness: 0.4 } });

	await back(page).click();
	await expect(mask).toBeFocused();
	await expect(mask).toHaveAccessibleName('Mask: Rainbow Change');
	expect((await lights(request)).length).toBe(count);

	// Back closes the part, as it closes a dialog.
	await mask.click();
	await expect(page.getByRole('heading', { name: 'Mask', exact: true })).toBeFocused();
	await page.goBack();
	await expect(back(page)).toBeHidden();
	await expect(mask).toBeFocused();
	await expect(page).toHaveURL(new RegExp(`#/lights/${PANEL}$`));

	// Another effect on the light itself closes it too, and it doesn't open again by itself.
	await mask.click();
	await run(request, PANEL, 'rainbow');
	await expect(back(page)).toBeHidden();
	await blend(request);
	await expect(mask).toBeVisible();
	await expect(back(page)).toBeHidden();
});

test('a part of a Blender can show another light', async ({ page, request }) => {
	await blend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const tile = page.getByRole('button', { name: 'Another light', exact: true });
	await expect(row(page, 'Mask')).toBeVisible();
	await expect(tile).toBeHidden(); // no light can run it
	await row(page, 'Mask').click();
	await page.getByRole('searchbox', { name: 'Search effects' }).fill('mirror');
	await tile.click();
	await expect(settings(page).getByText('The light whose picture you see here')).toBeVisible();
	await expect(settings(page).getByRole('region', { name: 'Presets' })).toBeHidden();
	expect(await faults(page)).toEqual([]);
	await back(page).click();
	await expect(row(page, 'Mask')).toHaveAccessibleName(
		'Mask: Another light No light chosen Change'
	);
	await row(page, 'Mask').click();

	await settings(page).getByRole('combobox', { name: 'Light' }).click();
	await expect(page.getByRole('option', { name: 'Panel', exact: true })).toBeHidden();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	const shelf = settings(page).getByRole('link', { name: /^Light, from “Shelf strip”/ });
	await expect(shelf).toBeVisible();
	await expect(settings(page).getByRole('button', { name: 'Reset Light' })).toBeHidden();
	await expect
		.poll(async () => (await effectOf(request, PANEL)).parts!.mask)
		.toMatchObject(showing(SHELF));
	await back(page).click();
	await expect(row(page, 'Mask')).toHaveAccessibleName('Mask: Another light Shelf strip Change');

	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	try {
		await expect(row(page, 'Mask')).toContainText(
			'“Shelf strip” is off, so its picture is frozen here'
		);
	} finally {
		await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
	}
	const dark = await add(request, 'dummy', { name: 'Dark strip', pixel_count: 30 });
	await blend(request, { mask: showing(dark) });
	await expect(row(page, 'Mask')).toContainText('“Dark strip” has no effect');
	await blend(request, { mask: showing(SHELF) });
	await row(page, 'Mask').click();
	await shelf.click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${SHELF}$`));
});

test('changes what the light shows that an effect takes from', async ({ page, request }) => {
	const clouds = await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(source(page)).toHaveAccessibleName('Source light, from “Clouds”: Rainbow Change');
	await source(page).click();
	await expect(page.getByRole('heading', { name: 'Source light', exact: true })).toBeFocused();
	await expect(page.getByRole('heading', { name: 'Effects for “Clouds”' })).toBeVisible();
	await expect(page.getByLabel('Live preview of “Panel”', { exact: true })).toBeVisible();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: 'Energy', exact: true }).click();
	await expect(settings(page).getByRole('heading', { name: 'Energy', exact: true })).toBeVisible();
	expect((await effectOf(request, clouds)).type).toBe('energy');
	expect(await effectOf(request, PANEL)).toMatchObject({ config: { source_virtual: clouds } });
	await back(page).click();
	await expect(source(page)).toBeFocused();
	await expect(source(page)).toHaveAccessibleName('Source light, from “Clouds”: Energy Change');
});

test('says where else a change shows, and that a light is off', async ({ page, request }) => {
	const clouds = await bend(request);
	await blend(request, { mask: showing(clouds) }, DESK);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(source(page)).toContainText('“Desk” uses it too');
	await source(page).click();
	await expect(settings(page)).toContainText('“Desk” uses this light too');
	await expect(settings(page)).not.toContainText('has LEDs of its own');
	await back(page).click();

	await request.patch(`/api/v2/virtuals/${clouds}`, { data: { active: false } });
	await expect(source(page)).toContainText('Off, so its picture is frozen here');
	await source(page).click();
	await settings(page)
		.getByRole('switch', { name: /Clouds/ })
		.click();
	await back(page).click();
	await expect(source(page)).not.toContainText('Off');

	const strip = { name: 'Window strip', ip_address: '127.0.0.1', pixel_count: 30 };
	const window = await add(request, 'udp', strip);
	await run(request, window, 'rainbow');
	await run(request, PANEL, 'radial', { source_virtual: window });
	await expect(source(page)).toContainText('Has LEDs of its own');
	await source(page).click();
	await expect(settings(page)).toContainText(
		'“Window strip” has LEDs of its own. What you change here shows on them too.'
	);
});

test('opens the light that was just chosen, also before LedFx has it', async ({
	page,
	request
}) => {
	await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(source(page)).toContainText('Rainbow');
	const first = Promise.withResolvers<void>();
	await page.route('**/api/v2/virtuals/*/effect', async (route) => {
		await first.promise;
		await route.continue();
	});
	const choice = settings(page).getByRole('combobox', { name: 'Source light' });
	await choice.click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await source(page).click();
	expect(await page.getByRole('heading', { name: 'Effects for “Clouds”' }).count()).toBe(0);
	first.resolve();
	await expect(page.getByRole('heading', { name: 'Effects for “Shelf strip”' })).toBeVisible();
	await back(page).click();

	// One that LedFx refuses isn't opened, and neither is the one before in its place.
	const second = Promise.withResolvers<void>();
	await page.route('**/api/v2/virtuals/*/effect', async (route) => {
		await second.promise;
		await route.fulfill({
			status: 422,
			json: {
				title: 'Validation failed',
				status: 422,
				detail: '1 invalid value(s)',
				errors: [
					{ loc: ['body', 'config', 'source_virtual'], msg: 'No such light', type: 'validation' }
				]
			}
		});
	});
	await choice.click();
	await page.getByRole('option', { name: /^Desk/ }).click();
	await source(page).click();
	second.resolve();
	await expect(settings(page).getByText('No such light')).toBeVisible();
	await expect(back(page)).toBeHidden();
	// The one that LedFx still has opens as before.
	await expect(source(page)).toHaveAccessibleName(/Shelf strip/);
	await source(page).click();
	await expect(page.getByRole('heading', { name: 'Effects for “Shelf strip”' })).toBeVisible();
});

test('while the previews are paused, another light has no picture of the one before', async ({
	page,
	request
}) => {
	await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const picture = source(page).getByTestId('preview');
	await expect.poll(() => isLit(picture)).toBe(true);
	await page.getByRole('button', { name: 'Pause previews' }).click();
	await expect(source(page)).not.toContainText('Previews are paused');
	await settings(page).getByRole('combobox', { name: 'Source light' }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await expect(source(page)).toContainText('Previews are paused');
	expect(await isLit(picture)).toBe(false);
});

test('a change of a part that comes too late is refused', async ({ page, request }) => {
	await blend(request, { mask: { type: 'rainbow', config: {} } });
	await page.goto(`/#/lights/${PANEL}`);
	await row(page, 'Mask').click();
	const change = Promise.withResolvers<void>();
	await page.route('**/effect/parts/mask', async (route) => {
		await change.promise;
		await route.continue();
	});
	const sent = page.waitForRequest('**/effect/parts/mask');
	const brightness = settings(page).getByRole('spinbutton', { name: 'Brightness', exact: true });
	await brightness.fill('40');
	await brightness.press('Enter');
	await sent;
	await run(request, PANEL, 'energy');
	await expect(back(page)).toBeHidden();
	const answer = page.waitForResponse('**/effect/parts/mask');
	change.resolve();
	expect((await answer).ok()).toBe(false);
	const said = m.effect_settings_not_made({ light: 'Panel', effect: 'Energy' });
	await expect(page.getByText(said)).toBeVisible();
	expect(await effectOf(request, PANEL)).toMatchObject({
		type: 'energy',
		config: { brightness: 1 }
	});
});

test('a part of a part is changed on the page of its light', async ({ page, request }) => {
	await blend(request);
	await run(request, DESK, 'radial', { source_virtual: PANEL });
	await page.goto(`/#/lights/${DESK}`);
	await source(page).click();
	await settings(page).getByRole('link', { name: 'Mask: Choose an effect' }).click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${PANEL}$`));
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 390, height: 844 } });
	const showSettings = (page: Page) =>
		page.getByRole('group', { name: 'Show' }).getByRole('button', { name: 'Settings' }).click();

	test('the mix, the way back and the part stay in sight', async ({ page, request }) => {
		await blend(request, { background: { type: 'plasma2d', config: {} } });
		await page.goto(`/#/lights/${PANEL}`);
		await showSettings(page);
		await row(page, 'Background').click();
		await page.mouse.wheel(0, 600);
		await expect(back(page)).toBeInViewport();
		await expect(page.getByLabel('Live preview of “Panel”', { exact: true })).toBeInViewport();
		expect(await faults(page)).toEqual([]);
		await back(page).click();
		await expect(row(page, 'Background')).toBeFocused();
		await expect(row(page, 'Background')).toBeInViewport({ ratio: 1 });
	});

	test('Back from a part leaves its row in sight', async ({ page, request }) => {
		await blend(request, { background: { type: 'plasma2d', config: {} } });
		await page.goto('/#/');
		await page.getByRole('link', { name: 'Panel', exact: true }).click();
		await showSettings(page);
		await row(page, 'Background').click();
		await expect(back(page)).toBeVisible();
		await page.mouse.wheel(0, 600);
		await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(300);
		await page.goBack();
		await expect(row(page, 'Background')).toBeFocused();
		// The browser puts its own scroll position back a moment later.
		await page.waitForTimeout(500);
		const at = (await row(page, 'Background').boundingBox())!;
		const bar = (await page.getByRole('navigation').boundingBox())!;
		const preview = page.getByLabel('Live preview of “Panel”', { exact: true });
		const picture = (await preview.boundingBox())!;
		expect(at.y).toBeGreaterThan(picture.y + picture.height);
		expect(at.y + at.height).toBeLessThan(bar.y);
	});

	test('a part without an effect shows the effects first', async ({ page, request }) => {
		await blend(request);
		await page.goto(`/#/lights/${PANEL}`);
		await showSettings(page);
		await row(page, 'Foreground').click();
		await expect(page.getByRole('heading', { name: 'Effects for “Foreground”' })).toBeFocused();
		await page.getByRole('button', { name: 'Rainbow', exact: true }).click();
		await expect(
			settings(page).getByRole('heading', { name: 'Rainbow', exact: true })
		).toBeVisible();
		expect(await faults(page)).toEqual([]);
		await back(page).click();
		await expect(row(page, 'Foreground')).toBeFocused();
	});
});
