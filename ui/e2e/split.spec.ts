import type { Locator, Page } from '@playwright/test';
import { expect, lights as lightsOfLedfx, PANEL, ROOM, SHELF, test } from './fixtures/ledfx';
import { faults } from './fixtures/faults';
import { dragWithFinger } from './fixtures/finger';

const lightsOf = (page: Page) => () => lightsOfLedfx(page.request);
const run = (device: string, start: number, end: number, invert = false) => ({
	device_id: device,
	start,
	end,
	invert
});
const SHELF_LEDS = 'dev_7h3k9m2qpx';
const DESK_LEDS = 'dev_2c8wzt5v0n';
const PANEL_LEDS = 'dev_q4r6y1bj8d';

async function open(page: Page, id: string) {
	await page.goto(`/#/light-settings/${id}`);
	await page.getByRole('button', { name: 'Split into several lights' }).click();
	return page.getByRole('dialog');
}
const nameOf = (dialog: Locator, part: number) =>
	dialog.getByRole('textbox', { name: `Part ${part}: name` });
const sizeOf = (dialog: Locator, part: number, unit = 'LEDs') =>
	dialog.getByRole('spinbutton', { name: `Part ${part}: ${unit}` });

/** What this test made: the lights of a worker share a LedFx. */
async function remove(page: Page, names: string[]) {
	for (const { id, config } of await lightsOf(page)())
		if (names.includes(config.name)) await page.request.delete(`/api/v2/virtuals/${id}`);
}

test('a part can’t have the name of a device either', async ({ page }) => {
	// LedFx keeps a device's name for its own light, also when the light is called something else.
	await page.route('**/api/v2/devices', async (route) => {
		const devices = await (await route.fetch()).json();
		devices[0].name = 'Attic';
		await route.fulfill({ json: devices });
	});
	const dialog = await open(page, SHELF);
	await nameOf(dialog, 2).fill('attic');
	await expect(dialog).toContainText('This name is taken.');
	await expect(dialog.getByRole('button', { name: /^Make \d+ lights$/ })).toBeDisabled();
});

test('split a strip: borders by keys, pointer and number, and the lights LedFx then has', async ({
	page
}) => {
	const lights = lightsOf(page);
	const before = (await lights()).find(({ id }) => id === SHELF)!;
	const dialog = await open(page, SHELF);
	await expect(nameOf(dialog, 1)).toHaveValue('Shelf strip 1');
	await expect(nameOf(dialog, 2)).toHaveValue('Shelf strip 2');
	await expect(sizeOf(dialog, 1)).toHaveValue('60');

	const make = dialog.getByRole('button', { name: /^Make \d+ lights$/ });
	await nameOf(dialog, 2).fill('desk');
	await expect(dialog).toContainText('This name is taken.');
	await expect(make).toBeDisabled();
	await nameOf(dialog, 2).fill('Shelf strip 1');
	await expect(make).toBeDisabled();
	await nameOf(dialog, 2).fill('Shelf right');

	await dialog.getByRole('spinbutton', { name: 'How many parts' }).fill('3');
	await dialog.getByRole('spinbutton', { name: 'How many parts' }).press('Tab');
	const first = dialog.getByRole('slider', { name: 'Border between part 1 and part 2' });
	await expect(first).toHaveAttribute('aria-valuenow', '40');
	await first.press('ArrowLeft');
	await expect(sizeOf(dialog, 1)).toHaveValue('39');
	await expect(sizeOf(dialog, 2)).toHaveValue('41');
	// Not past the next border.
	await first.press('End');
	await expect(sizeOf(dialog, 1)).toHaveValue('79');
	await expect(sizeOf(dialog, 2)).toHaveValue('1');

	const second = dialog.getByRole('slider', { name: 'Border between part 2 and part 3' });
	const box = (await second.boundingBox())!;
	await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
	await page.mouse.down();
	await page.mouse.move(box.x + 500, box.y + box.height / 2, { steps: 5 });
	await page.mouse.up();
	await expect(sizeOf(dialog, 3)).toHaveValue('1');

	await sizeOf(dialog, 1).fill('30');
	await sizeOf(dialog, 1).press('Tab');
	await sizeOf(dialog, 3).fill('50');
	await sizeOf(dialog, 3).press('Tab');
	await expect(sizeOf(dialog, 2)).toHaveValue('40');
	expect(await faults(page)).toEqual([]);

	await make.click();
	await expect(dialog).toContainText('Made 3 lights');
	const names = ['Shelf strip 1', 'Shelf right', 'Shelf strip 3'];
	const after = await lights();
	const made = names.map((name) => after.find(({ config }) => config.name === name)!);
	expect(made.map(({ segments }) => segments)).toEqual([
		[run(SHELF_LEDS, 0, 29)],
		[run(SHELF_LEDS, 30, 69)],
		[run(SHELF_LEDS, 70, 119)]
	]);
	for (const light of made) {
		expect(light).toMatchObject({ effect: null, active: false });
		expect(light.config).toEqual({ ...before.config, name: light.config.name });
	}
	expect(after.find(({ id }) => id === SHELF)).toEqual(before);

	await expect(dialog.getByRole('link', { name: 'Shelf strip 1' })).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(page.getByRole('heading', { name: 'Shelf strip 1', level: 1 })).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();
	await remove(page, names);
});

test('over two devices, a gap and a reversed part', async ({ page }) => {
	const dialog = await open(page, ROOM);
	await expect(sizeOf(dialog, 1)).toHaveValue('90');
	await sizeOf(dialog, 1).fill('140');
	await sizeOf(dialog, 1).press('Tab');
	await dialog.getByRole('button', { name: 'Make 2 lights' }).click();
	await expect(dialog).toContainText('Made 2 lights');
	const made = (await lightsOf(page)()).filter(({ config }) => /^Whole room \d$/.test(config.name));
	expect(made.map(({ segments }) => segments)).toEqual([
		[run(SHELF_LEDS, 0, 119), run('gap', 0, 11), run(DESK_LEDS, 40, 47, true)],
		[run(DESK_LEDS, 0, 39, true)]
	]);
	await remove(page, ['Whole room 1', 'Whole room 2']);
});

test('a matrix is cut between rows, and each part is a matrix', async ({ page }) => {
	const dialog = await open(page, PANEL);
	await expect(sizeOf(dialog, 1, 'rows')).toHaveValue('8');
	// Up is towards the first row.
	await dialog.getByRole('slider', { name: 'Border between part 1 and part 2' }).press('ArrowUp');
	await expect(sizeOf(dialog, 1, 'rows')).toHaveValue('7');
	await expect(sizeOf(dialog, 2, 'rows')).toHaveValue('9');
	await dialog.getByRole('button', { name: 'Make 2 lights' }).click();
	await expect(dialog).toContainText('Made 2 lights');
	const made = (await lightsOf(page)()).filter(({ config }) => /^Panel \d$/.test(config.name));
	expect(made.map(({ config, segments }) => [config.rows, segments])).toEqual([
		[7, [run(PANEL_LEDS, 0, 111)]],
		[9, [run(PANEL_LEDS, 112, 255)]]
	]);
	await remove(page, ['Panel 1', 'Panel 2']);
});

test('when LedFx refuses one, those already made are removed', async ({ page }) => {
	const count = (await lightsOf(page)()).length;
	let asked = 0;
	await page.route('**/api/v2/virtuals', (route) => {
		if (route.request().method() !== 'POST' || ++asked < 2) return route.continue();
		return route.fulfill({
			status: 409,
			contentType: 'application/problem+json',
			body: JSON.stringify({ title: 'Conflict', detail: 'A virtual has that name' })
		});
	});
	const dialog = await open(page, SHELF);
	await dialog.getByRole('button', { name: 'Make 2 lights' }).click();
	await expect(dialog).toContainText('A virtual has that name');
	expect(await lightsOf(page)()).toHaveLength(count);
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

	test('a finger moves a border, and nothing sticks out', async ({ page }) => {
		for (const [id, unit] of [
			[SHELF, 'LEDs'],
			[PANEL, 'rows']
		] as const) {
			const dialog = await open(page, id);
			const thumb = dialog.getByRole('slider', { name: 'Border between part 1 and part 2' });
			const size = sizeOf(dialog, 1, unit);
			const was = Number(await size.inputValue());
			const box = (await thumb.boundingBox())!;
			const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
			// Along the slider: to the right, or for rows upwards.
			const by = unit === 'LEDs' ? { x: 60, y: 0 } : { x: 0, y: -40 };
			await dragWithFinger(page, from, { x: from.x + by.x, y: from.y + by.y });
			if (unit === 'LEDs')
				await expect.poll(async () => Number(await size.inputValue())).toBeGreaterThan(was);
			else await expect.poll(async () => Number(await size.inputValue())).toBeLessThan(was);
			const wide = await dialog.evaluate((el) => el.scrollWidth - el.clientWidth);
			expect(wide).toBeLessThanOrEqual(0);
			expect(await faults(page)).toEqual([]);
			await page.screenshot({ path: `test-results/split-${unit}-phone.png` });
			await dialog.getByRole('button', { name: 'Cancel' }).click();
			await expect(dialog).toBeHidden();
		}
	});
});
