import { faults } from './fixtures/faults';
import { answerHubs, area, AWAY, HUE, PRESS } from './fixtures/hubs';
import { DESK, expect, read, removeAndConfirm, test } from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { answerFound, foundEntry } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

test('an OpenRGB server that isn’t there is added, renamed and removed', async ({
	page,
	request
}) => {
	await page.goto('/#/add-device');
	await page.locator('a[href$="#/add-device/openrgb"]').click();
	await expect(page.getByText(ledfxTexts.schemas_hub_openrgb_form_help)).toBeVisible();
	await page.locator('[data-field="address"]').getByRole('textbox').fill('127.0.0.1');
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(page).toHaveURL(/#\/hubs\//);
	await page.reload(); // what comes while a page is open has its place from the next visit on
	const status = page.getByRole('status').filter({ has: page.locator('time') });
	await expect(status).toContainText(m.hub_tries_again());

	await page.locator('[data-field="name"]').getByRole('textbox').fill('Desk computer');
	await page.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'Desk computer', level: 1 })).toBeVisible();
	await page.getByRole('link', { name: m.page_devices() }).first().click();
	const group = page.getByRole('region', { name: 'Desk computer' });
	await expect(group).toContainText('127.0.0.1');
	await expect(group).toContainText(m.device_status_offline());
	await group.getByRole('link', { name: 'Desk computer' }).click();
	await removeAndConfirm(page);
	await expect(page.getByRole('heading', { name: m.page_devices(), level: 1 })).toBeVisible();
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
	await page.getByRole('button', { name: `${m.found_list_set_up()} Hue Bridge` }).click();
	await expect(page.getByRole('dialog').getByRole('status')).toHaveText(PRESS);
	hubs.press(HUE);

	await expect(page.getByRole('heading', { name: 'Kitchen bridge', level: 1 })).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();
	const areas = page.getByRole('list', { name: m.find_panel_found() }).getByRole('listitem');
	// By name, whatever order the bridge says them in.
	await expect(areas).toHaveText([new RegExp(twice), /Bedroom/, /Living room.*6/]);
	await expect(areas.nth(1)).toContainText(m.behind_hub_taken());
	await expect(areas.first().getByRole('button')).toHaveCount(0);
	await page.getByRole('button', { name: `${m.action_add()} Living room` }).click();
	await expect(areas.filter({ hasText: 'Living room' }).getByRole('link')).toBeVisible();
	expect(sent).toEqual([living.add]);
	// LedFx says that it has none for it: somebody has removed it.
	await page.getByRole('button', { name: m.find_panel_search_again() }).click();
	await expect(page.getByRole('button', { name: `${m.action_add()} Living room` })).toBeVisible();
	expect(hubs.posted).toEqual(['/api/v2/pairing']);
});

test('a bridge at a typed address: a slip, nobody pressed, once more, stopped and cancelled', async ({
	page
}) => {
	const hubs = await answerHubs(page, []);
	await page.goto('/#/add-device/hue');
	const address = page.locator('[data-field="address"]').getByRole('textbox');
	const connect = page.getByRole('button', { name: m.action_add(), exact: true });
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
	await dialog.getByRole('button', { name: m.action_try_again() }).click();
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	hubs.stop();
	await expect(dialog.getByRole('alert')).toHaveText(m.jobs_pairing_stopped());
	await dialog.getByRole('button', { name: m.action_try_again() }).click();
	await expect(dialog.getByRole('status')).toHaveText(PRESS);
	await dialog.getByRole('button', { name: m.action_cancel() }).click();
	await expect(dialog).toBeHidden();
	await expect(address).toHaveValue('192.0.2.20');
	const begun = Array.from({ length: 4 }, () => '/api/v2/pairing');
	await expect.poll(() => hubs.posted).toEqual([...begun, 'cancel']);
});

test('a bridge that forgot LedFx is paired again, from its page', async ({ page }) => {
	const hubs = await answerHubs(page, [AWAY]);
	await page.goto('/#/devices');
	const group = page.getByRole('region', { name: 'Kitchen bridge' });
	await expect(group).toContainText(m.hub_status_needs_pairing());
	// Pressed on Devices it begins at once, as on the bridge's own page.
	const again = group.getByRole('button', { name: m.hub_pair_again() });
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
	await dialog.getByRole('button', { name: m.action_cancel() }).click();
	await expect(again).toBeFocused();
	await group.getByRole('link', { name: 'Kitchen bridge' }).click();
	await expect(page.getByText('doesn’t know LedFx any more')).toBeVisible();
	await expect(page.getByRole('heading', { name: m.shared_connection() })).toBeVisible();
	await expect(page.getByRole('heading', { name: m.behind_hub_title() })).toBeHidden();
	await page.getByRole('button', { name: m.hub_pair_again() }).click();
	await expect(page.getByRole('dialog').getByRole('status')).toHaveText(PRESS);
	hubs.press(HUE);
	await expect(page.getByRole('heading', { name: m.behind_hub_title() })).toBeVisible();
	await expect(page.getByText(ledfxTexts.schemas_hub_hue_nothing_behind)).toBeVisible();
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
	await expect(group).toContainText(m.hub_status_no_address());
	await expect(group).not.toContainText('·');
	await group.getByRole('link', { name: m.hub_enter_address() }).click();
	// It can’t be paired before that.
	await expect(page.getByRole('button', { name: m.hub_pair_again() })).toBeHidden();
	await page.locator('[data-field="address"]').getByRole('textbox').fill(HUE.address);
	await page.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: m.behind_hub_title() })).toBeVisible();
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
	await expect(page.getByRole('button', { name: m.hub_pair_again() })).toBeVisible();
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
			await page.getByRole('button', { name: m.hub_pair_again() }).click();
			await expect(page.getByRole('dialog')).toContainText(PRESS);
			expect(await faults(page)).toEqual([]);
			hubs.press(HUE);
			await expect(page.getByRole('list', { name: m.find_panel_found() })).toBeVisible();
			expect(await wider(page)).toBeLessThanOrEqual(0);
			expect(await faults(page)).toEqual([]);
		});
	}
});
