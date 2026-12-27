// A Blender mixes what other lights show. Its mask, foreground and background are changed where it is.
import type { APIRequestContext, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { DESK, expect, lights, PANEL, SHELF, test } from './fixtures/ledfx';
import { isLit } from './fixtures/pixels';

const ROLES = { mask: 'rainbow', foreground: 'plasma2d', background: 'energy' };
const devices: string[] = [];
const before = new Map<string, { type: string; config: object } | null>();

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

/** A Blender on the panel, with the three lights that the page of LedFx 2 would make for it. */
async function blend(request: APIRequestContext) {
	const parts: Record<string, string> = {};
	for (const [role, effect] of Object.entries(ROLES)) {
		parts[role] = await add(request, 'dummy', { name: `Panel-${role}`, pixel_count: 64 });
		await run(request, parts[role]!, effect);
	}
	await run(request, PANEL, 'blender', parts);
	return parts as Record<keyof typeof ROLES, string>;
}

const settings = (page: Page) => page.getByRole('region', { name: 'Settings' });
const row = (page: Page, part: string) =>
	settings(page).getByRole('button', { name: new RegExp(`^${part}, from`) });
const back = (page: Page) => page.getByRole('button', { name: 'Back to Blender' });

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

test('changes what the mask shows, with the mix in sight', async ({ page, request }) => {
	const parts = await blend(request);
	const effectOf = async (id: string) =>
		(await lights(request)).find((each) => each.id === id)!.effect!;
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Panel', exact: true }).click();
	const mask = row(page, 'Mask');
	await expect(mask).toHaveAccessibleName('Mask, from “Panel-mask”: Rainbow Change');
	await expect(row(page, 'Background')).toBeVisible();
	await expect(settings(page).getByText('Fit of the mask')).toBeHidden();
	expect(await faults(page)).toEqual([]);

	await mask.click();
	await expect(page.getByRole('heading', { name: 'Mask', exact: true })).toBeFocused();
	await expect(page.getByRole('heading', { name: 'Effects for “Panel-mask”' })).toBeVisible();
	await expect(page.getByRole('heading', { name: 'Panel', level: 1 })).toBeVisible();
	await expect(page.getByLabel('Live preview of “Panel”', { exact: true })).toBeVisible();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: 'Energy', exact: true }).click();
	await expect(settings(page).getByRole('heading', { name: 'Energy', exact: true })).toBeVisible();
	expect((await effectOf(parts.mask)).type).toBe('energy');
	const brightness = settings(page).getByRole('spinbutton', { name: 'Brightness', exact: true });
	await brightness.fill('40');
	await brightness.press('Enter');
	await expect
		.poll(async () => (await effectOf(parts.mask)).config)
		.toMatchObject({ brightness: 0.4 });
	expect(await effectOf(PANEL)).toMatchObject({ type: 'blender', config: parts });

	await back(page).click();
	await expect(mask).toBeFocused();
	await expect(mask).toHaveAccessibleName('Mask, from “Panel-mask”: Energy Change');
	// Back closes the part, as it closes a dialog.
	await mask.click();
	await expect(back(page)).toBeVisible();
	await page.goBack();
	await expect(back(page)).toBeHidden();
	await expect(mask).toBeFocused();
	await expect(page).toHaveURL(new RegExp(`#/lights/${PANEL}$`));

	// Another effect on the light itself closes it too, and it doesn't open again by itself.
	await mask.click();
	await run(request, PANEL, 'rainbow');
	await expect(back(page)).toBeHidden();
	await run(request, PANEL, 'blender', parts);
	await expect(mask).toBeVisible();
	await expect(back(page)).toBeHidden();
});

test('says where else a change shows, and that a light is off', async ({ page, request }) => {
	const parts = await blend(request);
	const strip = { name: 'Window strip', ip_address: '127.0.0.1', pixel_count: 30 };
	const window = await add(request, 'udp', strip);
	await run(request, window, 'rainbow');
	await run(request, DESK, 'blender', { mask: parts.mask });
	await run(request, PANEL, 'blender', { ...parts, background: window });
	await request.patch(`/api/v2/virtuals/${parts.foreground}`, { data: { active: false } });

	await page.goto(`/#/lights/${PANEL}`);
	await expect(row(page, 'Mask')).toContainText('“Desk” uses it too');
	await expect(row(page, 'Foreground')).toContainText('Off: it stands still here');
	await expect(row(page, 'Background')).toContainText('Has LEDs of its own');
	await row(page, 'Background').click();
	await expect(settings(page)).toContainText(
		'“Window strip” has LEDs of its own. What you change here shows on them too.'
	);
	await back(page).click();
	await row(page, 'Mask').click();
	await expect(settings(page)).toContainText('“Desk” uses this light too');
	await expect(settings(page)).not.toContainText('has LEDs of its own');
	await back(page).click();
	await row(page, 'Foreground').click();
	await settings(page)
		.getByRole('switch', { name: /Panel-foreground/ })
		.click();
	await back(page).click();
	await expect(row(page, 'Foreground')).not.toContainText('Off');
});

test('without a light it says what is missing, and never offers its own', async ({
	page,
	request
}) => {
	await run(request, PANEL, 'blender');
	await page.goto(`/#/lights/${PANEL}`);
	await expect(settings(page).getByText('The light that decides what you see')).toBeVisible();
	await expect(row(page, 'Mask')).toBeHidden();
	await settings(page).getByRole('combobox', { name: 'Mask' }).click();
	await expect(page.getByRole('option', { name: 'Panel', exact: true })).toBeHidden();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await expect(row(page, 'Mask')).toBeVisible();
});

test('opens the light that was just chosen, also before LedFx has it', async ({
	page,
	request
}) => {
	await blend(request);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(row(page, 'Mask')).toContainText('Rainbow');
	const first = Promise.withResolvers<void>();
	await page.route('**/api/v2/virtuals/*/effect', async (route) => {
		await first.promise;
		await route.continue();
	});
	await settings(page).getByRole('combobox', { name: 'Mask' }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await row(page, 'Mask').click();
	expect(await page.getByRole('heading', { name: 'Effects for “Panel-mask”' }).count()).toBe(0);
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
				errors: [{ loc: ['body', 'config', 'mask'], msg: 'No such light', type: 'validation' }]
			}
		});
	});
	await settings(page).getByRole('combobox', { name: 'Mask' }).click();
	await page.getByRole('option', { name: /^Desk/ }).click();
	await row(page, 'Mask').click();
	second.resolve();
	await expect(settings(page).getByText('No such light')).toBeVisible();
	await expect(back(page)).toBeHidden();
	// The one that LedFx still has opens as before.
	await expect(row(page, 'Mask')).toHaveAccessibleName(/Shelf strip/);
	await row(page, 'Mask').click();
	await expect(page.getByRole('heading', { name: 'Effects for “Shelf strip”' })).toBeVisible();
});

test('while the previews are paused, another light has no picture of the one before', async ({
	page,
	request
}) => {
	await blend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const picture = row(page, 'Mask').getByTestId('preview');
	await expect.poll(() => isLit(picture)).toBe(true);
	await page.getByRole('button', { name: 'Pause previews' }).click();
	await expect(row(page, 'Mask')).not.toContainText('Previews are paused');
	await settings(page).getByRole('combobox', { name: 'Mask' }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await expect(row(page, 'Mask')).toContainText('Previews are paused');
	expect(await isLit(picture)).toBe(false);
});

test('every effect that shows another light has this, but a part of a part has its own page', async ({
	page,
	request
}) => {
	const parts = await blend(request);
	await run(request, DESK, 'radial', { source_virtual: PANEL });
	await page.goto(`/#/lights/${DESK}`);
	await row(page, 'Source light').click();
	await expect(page.getByRole('heading', { name: 'Source light' })).toBeFocused();
	await settings(page)
		.getByRole('link', { name: /^Mask, from/ })
		.click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${parts.mask}$`));

	// So has one that is made there.
	await run(request, PANEL, 'blender', { ...parts, mask: '' });
	for (const id of devices.splice(0, 1)) await request.delete(`/api/v2/devices/${id}`);
	await page.goto(`/#/lights/${DESK}`);
	await row(page, 'Source light').click();
	await settings(page).getByRole('button', { name: 'Make a light for it (Mask)' }).click();
	await expect(page.getByRole('heading', { name: 'Panel-mask', level: 1 })).toBeVisible();
	const made = (await lights(request)).find(({ name }) => name === 'Panel-mask')!;
	devices.push(made.device_id!);
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 390, height: 844 } });
	test('the mix, the way back and the part stay in sight', async ({ page, request }) => {
		await blend(request);
		await page.goto(`/#/lights/${PANEL}`);
		await page
			.getByRole('group', { name: 'Show' })
			.getByRole('button', { name: 'Settings' })
			.click();
		await row(page, 'Background').click();
		await page.mouse.wheel(0, 600);
		await expect(back(page)).toBeInViewport();
		await expect(page.getByLabel('Live preview of “Panel”', { exact: true })).toBeInViewport();
		expect(await faults(page)).toEqual([]);
		await back(page).click();
		await expect(row(page, 'Background')).toBeFocused();
		await expect(row(page, 'Background')).toBeInViewport({ ratio: 1 });
	});
});

test('makes a light for a part, as large as its own, and opens it', async ({ page, request }) => {
	await run(request, PANEL, 'blender');
	const known = new Set((await lights(request)).map(({ id }) => id));
	const made = async () => (await lights(request)).filter(({ id }) => !known.has(id));
	try {
		await page.goto(`/#/lights/${PANEL}`);
		const make = (part: string) =>
			settings(page).getByRole('button', { name: `Make a light for it (${part})` });
		expect(await faults(page)).toEqual([]);
		await make('Mask').click();
		await expect(page.getByRole('heading', { name: 'Mask', exact: true })).toBeFocused();
		await page.getByRole('button', { name: 'Rainbow', exact: true }).click();
		await expect(
			settings(page).getByRole('heading', { name: 'Rainbow', exact: true })
		).toBeVisible();
		await back(page).click();
		await expect(row(page, 'Mask')).toHaveAccessibleName('Mask, from “Panel-mask”: Rainbow Change');

		const [mask, ...others] = await made();
		expect(others).toEqual([]);
		const panel = (await lights(request)).find(({ id }) => id === PANEL)!;
		expect(panel.effect!.config).toMatchObject({ mask: mask!.id });
		expect(mask).toMatchObject({ blender_helper: true, pixel_count: panel.pixel_count });
		expect(mask!.config.rows).toBe(panel.config.rows);

		// One that no light shows any more is used again.
		await run(request, PANEL, 'blender');
		await expect(make('Mask')).toBeVisible();
		await make('Mask').click();
		await expect(page.getByRole('heading', { name: 'Mask', exact: true })).toBeFocused();
		expect((await made()).map(({ id }) => id)).toEqual([mask!.id]);
	} finally {
		for (const { device_id } of await made()) await request.delete(`/api/v2/devices/${device_id}`);
	}
});

test('what is chosen while a light is being made stays chosen', async ({ page, request }) => {
	await run(request, PANEL, 'blender');
	await page.goto(`/#/lights/${PANEL}`);
	const answer = Promise.withResolvers<void>();
	await page.route('**/api/v2/devices', async (route) => {
		if (route.request().method() === 'POST') await answer.promise;
		await route.continue();
	});
	const making = page.waitForRequest((sent) => sent.method() === 'POST');
	await settings(page).getByRole('button', { name: 'Make a light for it (Mask)' }).click();
	await making;
	await settings(page).getByRole('combobox', { name: 'Mask' }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await expect(row(page, 'Mask')).toHaveAccessibleName(/Shelf strip/);
	answer.resolve();
	try {
		const made = async () => (await lights(request)).find(({ name }) => name === 'Panel-mask');
		const { rows } = (await lights(request)).find(({ id }) => id === PANEL)!.config;
		await expect.poll(async () => (await made())?.config.rows).toBe(rows);
		devices.push((await made())!.device_id!);
		await expect(row(page, 'Mask')).toHaveAccessibleName(/Shelf strip/);
		await expect(back(page)).toBeHidden();
	} finally {
		await page.unrouteAll({ behavior: 'wait' });
	}
});
