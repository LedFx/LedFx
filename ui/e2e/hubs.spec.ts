import { faults } from './fixtures/faults';
import { answerHubs, area, AWAY, HUE, PRESS } from './fixtures/hubs';
import { DESK, expect, read, removeAndConfirm, test } from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { answerFound, foundEntry } from './fixtures/searches';

test('an OpenRGB server that isn’t there is added, renamed and removed', async ({
	page,
	request
}) => {
	await page.goto('/#/add-device');
	await page.getByRole('link', { name: /^OpenRGB/ }).click();
	await expect(page.getByText('Turn on the SDK server in OpenRGB first.')).toBeVisible();
	await page.getByRole('textbox', { name: 'Address' }).fill('127.0.0.1');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await page.reload(); // what comes while a page is open has its place from the next visit on
	const status = page.getByRole('status').filter({ hasText: 'since' });
	await expect(status).toContainText('LedFx tries again every minute.');

	await page.getByRole('textbox', { name: 'Name' }).fill('Desk computer');
	await page.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Desk computer', level: 1 })).toBeVisible();
	await page.getByRole('link', { name: 'Devices' }).first().click();
	const group = page.getByRole('region', { name: 'Desk computer' });
	await expect(group).toContainText('OpenRGB server · 127.0.0.1');
	await expect(group).toContainText('Offline');
	await group.getByRole('link', { name: 'Desk computer' }).click();
	await removeAndConfirm(page);
	await expect(page.getByRole('heading', { name: 'Devices', level: 1 })).toBeVisible();
	await expect(group).toBeHidden();
	expect(await read(request, '/api/v2/hubs')).toEqual([]);
});

test('a bridge that LedFx found is paired by its button, and its areas are chosen', async ({
	page,
	request
}) => {
	const [device] = await read(request, '/api/v2/devices');
	const bridge = foundEntry({
		key: 'hue-1',
		type: 'hue',
		kind: 'hub',
		name: 'Hue Bridge',
		address: HUE.address,
		next_step: 'pair',
		add: { address: HUE.address, port: 443 }
	});
	await answerFound(page, { items: [bridge] });
	const living = area('Living room');
	const twice = 'Another area has this name already.';
	const hubs = await answerHubs(
		page,
		[],
		[
			living,
			area('Bedroom', { used_by_another_app: true }),
			area('bedroom', { add: null, cannot_add: twice })
		]
	);
	const sent: unknown[] = [];
	await page.route('**/api/v2/devices', async (route) => {
		if (route.request().method() !== 'POST') return route.fallback();
		sent.push(route.request().postDataJSON());
		await route.fulfill({ status: 201, json: { ...device, own_virtual_id: DESK } });
	});
	await page.goto('/#/devices');
	await page.getByRole('button', { name: 'Set up Hue Bridge' }).click();
	await expect(page.getByRole('dialog').getByRole('status')).toHaveText(PRESS);
	hubs.press(HUE);

	await expect(page.getByRole('heading', { name: 'Kitchen bridge', level: 1 })).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();
	const areas = page.getByRole('list', { name: 'Found' }).getByRole('listitem');
	// By name, whatever order the bridge says them in.
	await expect(areas).toHaveText([
		new RegExp(twice),
		/Bedroom.*Another app uses it now/,
		/Living room.*6 lights/
	]);
	await expect(areas.first().getByRole('button')).toHaveCount(0);
	await page.getByRole('button', { name: 'Add Living room' }).click();
	await expect(page.getByRole('link', { name: 'Added. Open Living room' })).toBeVisible();
	expect(sent).toEqual([living.add]);
	// LedFx says that it has none for it: somebody has removed it.
	await page.getByRole('button', { name: 'Search again' }).click();
	await expect(page.getByRole('button', { name: 'Add Living room' })).toBeVisible();
	expect(hubs.posted).toEqual(['/api/v2/pairing']);
});

test('a bridge at a typed address: a slip, nobody pressed, once more, stopped and cancelled', async ({
	page
}) => {
	const hubs = await answerHubs(page, []);
	await page.goto('/#/add-device/hue');
	const address = page.getByRole('textbox', { name: 'Address' });
	const connect = page.getByRole('button', { name: 'Add', exact: true });
	const dialog = page.getByRole('dialog');
	hubs.refuse('This is no address.');
	await address.fill('192.0.2.');
	await connect.click();
	await expect(page.getByRole('alert')).toHaveText('This is no address.');
	await expect(dialog).toBeHidden();
	await expect(address).toHaveValue('192.0.2.');

	hubs.refuse();
	await address.fill('192.0.2.20');
	await connect.click();
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	hubs.fail('Nobody pressed the button.');
	await expect(dialog.getByRole('alert')).toHaveText('Nobody pressed the button.');
	await dialog.getByRole('button', { name: 'Try again' }).click();
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	hubs.stop();
	await expect(dialog.getByRole('alert')).toContainText('on another page');
	await dialog.getByRole('button', { name: 'Try again' }).click();
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(dialog).toBeHidden();
	await expect(address).toHaveValue('192.0.2.20');
	const begun = Array.from({ length: 4 }, () => '/api/v2/pairing');
	await expect.poll(() => hubs.posted).toEqual([...begun, 'cancel']);
});

test('a bridge that forgot LedFx is paired again, from its page', async ({ page }) => {
	const hubs = await answerHubs(page, [AWAY]);
	await page.goto('/#/devices');
	const group = page.getByRole('region', { name: 'Kitchen bridge' });
	await expect(group).toContainText('Needs pairing');
	// Pressed on Devices it begins at once, as on the bridge's own page.
	const again = group.getByRole('button', { name: 'Pair again' });
	// A second press before LedFx has begun is no second pairing.
	let begin = () => {};
	const pressedTwice = new Promise<void>((resolve) => (begin = resolve));
	await page.route('**/api/v2/hubs/*/pairing', async (route) => {
		await pressedTwice;
		await route.fallback();
	});
	await again.click();
	await again.click();
	begin();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(again).toBeFocused();
	await group.getByRole('link', { name: 'Kitchen bridge' }).click();
	await expect(page.getByText('doesn’t know LedFx any more')).toBeVisible();
	await expect(page.getByRole('heading', { name: 'Connection' })).toBeVisible();
	await expect(page.getByRole('heading', { name: 'What is behind it' })).toBeHidden();
	await page.getByRole('button', { name: 'Pair again' }).click();
	await expect(page.getByRole('dialog').getByRole('status')).toHaveText(PRESS);
	hubs.press(HUE);
	await expect(page.getByRole('heading', { name: 'What is behind it' })).toBeVisible();
	await expect(page.getByText('This bridge has no entertainment area.')).toBeVisible();
	const path = '/api/v2/hubs/hub_hue/pairing';
	expect(hubs.posted).toEqual([path, 'cancel', path]);
});

test('a bridge from an old config without an address asks for it', async ({ page }) => {
	const hubs = await answerHubs(page, [{ ...AWAY, address: '' }]);
	await page.route(`**/api/v2/hubs/${HUE.id}`, async (route) => {
		expect(route.request().postDataJSON()).toEqual({ address: HUE.address });
		await route.fulfill({ json: HUE });
		hubs.change([HUE]);
	});
	await page.goto('/#/devices');
	const group = page.getByRole('region', { name: 'Kitchen bridge' });
	await expect(group).toContainText('Needs its address');
	await expect(group).not.toContainText('·');
	await group.getByRole('link', { name: 'Enter its address' }).click();
	await expect(page.getByText('LedFx doesn’t know its address any more.')).toBeVisible();
	// It can’t be paired before that.
	await expect(page.getByRole('button', { name: 'Pair again' })).toBeHidden();
	await page.getByRole('textbox', { name: 'Address' }).fill(HUE.address);
	await page.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByText('LedFx doesn’t know its address any more.')).toBeHidden();
	await expect(page.getByRole('heading', { name: 'What is behind it' })).toBeVisible();
});

test('a device behind a bridge in trouble leads to the bridge', async ({ page }) => {
	await page.route('**/api/v2/devices', async (route) => {
		const answer = await route.fetch();
		const [first, ...rest] = await answer.json();
		const trouble = { ...AWAY.trouble, code: 'hub', reason: 'Kitchen bridge is in trouble.' };
		const json = [{ ...first, hub_id: HUE.id, online: false, trouble }, ...rest];
		await route.fulfill({ response: answer, json });
	});
	await answerHubs(page, [AWAY]);
	await page.goto('/#/devices');
	const group = page.getByRole('region', { name: 'Kitchen bridge' });
	await group.getByRole('listitem').first().getByRole('link').first().click();
	await expect(page.getByText('Kitchen bridge is in trouble')).toBeVisible();
	await page.getByRole('link', { name: 'Kitchen bridge' }).click();
	await expect(page.getByRole('button', { name: 'Pair again' })).toBeVisible();
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

	for (const colorScheme of ['dark', 'light'] as const) {
		test(`fits and can be read, ${colorScheme}`, async ({ page }) => {
			await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
			const long = { ...AWAY, name: 'A bridge with a very long name '.repeat(3) };
			const hubs = await answerHubs(page, [long], [area('An area with a long name '.repeat(3))]);
			for (const path of ['devices', 'hubs/hub_hue', 'add-device/hue']) {
				await page.goto(`/#/${path}`);
				await expect(page.getByText(long.name.trim()).first()).toBeVisible();
				expect(await wider(page)).toBeLessThanOrEqual(0);
				expect(await faults(page)).toEqual([]);
			}
			await page.goto('/#/hubs/hub_hue');
			await page.getByRole('button', { name: 'Pair again' }).click();
			await expect(page.getByRole('dialog')).toContainText(PRESS);
			expect(await faults(page)).toEqual([]);
			hubs.press(HUE);
			await expect(page.getByRole('list', { name: 'Found' })).toBeVisible();
			expect(await wider(page)).toBeLessThanOrEqual(0);
			expect(await faults(page)).toEqual([]);
		});
	}
});
