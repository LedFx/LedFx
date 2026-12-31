import type { Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import {
	DESK,
	expect,
	lightNamed,
	removeAndConfirm,
	ROOM,
	test,
	read,
	choose
} from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { answerFound, answerSearches, foundEntry } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';

test('add a device, see its light, rename it, remove it', async ({ page, request }) => {
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Add a device' }).click();
	await page.getByRole('searchbox', { name: 'Search device types' }).fill('dummy');
	await page.getByRole('link', { name: 'Dummy' }).click();

	await page.getByRole('textbox', { name: 'Name' }).fill('Window');
	await page.getByRole('spinbutton', { name: 'Number of LEDs' }).fill('30');
	await page.getByRole('button', { name: 'Add', exact: true }).click();

	// Its light opens.
	await expect(page.getByRole('heading', { name: 'Window', level: 1 })).toBeVisible();
	await expect(page).toHaveURL(/#\/lights\//);
	await expect(page.getByText('30 LEDs on Window')).toBeVisible();
	// Back skips the form that is done with.
	await page.goBack();
	await expect(page.getByRole('heading', { name: 'Add a device' })).toBeVisible();

	await page.getByRole('navigation').getByRole('link', { name: 'Devices' }).click();
	await page.getByRole('link', { name: 'Window', exact: true }).first().click();
	const save = page.getByRole('button', { name: 'Save' });
	await expect(save).toBeDisabled();
	await page.getByRole('textbox', { name: 'Name' }).fill('Big window');
	await save.click();
	await expect(page.getByRole('heading', { name: 'Big window', level: 1 })).toBeVisible();
	const devices = async () =>
		Object.values((await read(request, '/api/devices')).devices) as {
			config: { name: string; pixel_count: number };
		}[];
	expect(
		(await devices()).find(({ config }) => config.name === 'Big window')?.config.pixel_count
	).toBe(30);

	await choose(page, 'Big window', 'Remove…');
	const dialog = page.getByRole('dialog', { name: 'Remove “Big window”?' });
	await expect(dialog.getByRole('listitem')).toHaveText(/is removed with it/);
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('heading', { level: 2 })).toHaveText([
		'Desk',
		'Panel',
		'Shelf strip'
	]);
	expect(await devices()).toHaveLength(3);
});

test('says which light keeps going without the device', async ({ page }) => {
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Desk', exact: true }).first().click();
	await choose(page, 'Desk', 'Remove…');
	const lights = page.getByRole('dialog').getByRole('listitem');
	await expect(lights).toHaveText([
		'Its own light is removed with it.',
		'“Whole room” stays, without the LEDs of this device.'
	]);
	await page.getByRole('button', { name: 'Cancel' }).click();
	await expect(page.getByRole('dialog')).toBeHidden();
});

test('a new device that LedFx refuses says why, at the setting or at the button', async ({
	page
}) => {
	await page.goto('/#/add-device/ddp');
	await page.getByRole('textbox', { name: 'Name' }).fill('Nowhere');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(page.locator('[data-field=ip_address]').getByRole('alert')).toBeVisible();
	const count = page.getByRole('spinbutton', { name: 'Number of LEDs' });
	await expect(count).toHaveValue('');
	await expect(page.locator('[data-field=pixel_count]').getByRole('alert')).toBeVisible();

	await count.fill('30');
	await page.getByRole('textbox', { name: 'Address' }).fill('no-such-host.invalid');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(page.getByRole('form').getByRole('alert')).toContainText('no-such-host.invalid');
	// What was typed is still there.
	await expect(page.getByRole('textbox', { name: 'Name' })).toHaveValue('Nowhere');
});

test('one press adds or saves after a number was refused', async ({ page, request }) => {
	await page.goto('/#/add-device/dummy');
	const leds = page.getByRole('spinbutton', { name: 'Number of LEDs' });
	const add = page.getByRole('button', { name: 'Add', exact: true });
	const reason = page.getByText('Enter a number from 1 to 1,000,000.');
	await page.getByRole('textbox', { name: 'Name' }).fill('Ledge');
	await leds.fill('0');
	await add.click();
	await expect(reason).toBeVisible();
	await leds.fill('-1');
	await leds.press('Enter');
	await expect(reason).toBeVisible();
	await leds.fill('60');
	await expect(reason).toBeHidden();
	await add.click(); // it stays under the pointer
	await expect(page.getByRole('heading', { name: 'Ledge', level: 1 })).toBeVisible();

	const { device_id } = await lightNamed(request, 'Ledge');
	await page.goto(`/#/devices/${device_id}`);
	await leds.fill('0');
	await leds.press('Tab');
	await expect(reason).toBeVisible();
	await leds.fill('45');
	await page.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();
	expect((await lightNamed(request, 'Ledge')).led_count).toBe(45);
	await request.delete(`/api/v2/devices/${device_id}`);
});

test('a number that a device can’t take is refused at once, and one it has already stops nothing', async ({
	page,
	request
}) => {
	// API v1 takes a center that is further away than the page and API v2 do.
	const config = { name: 'Stage', ip_address: '127.0.0.1', center_offset: 2_000_000 };
	const data = { type: 'e131', config: { ...config, pixel_count: 10 } };
	const { device } = await (await request.post('/api/devices', { data })).json();
	const stored = async () => (await read(request, `/api/v2/devices/${device.id}`)).config;
	await page.goto(`/#/devices/${device.id}`);
	const settings = page.getByRole('form', { name: 'Device settings' });
	const save = settings.getByRole('button', { name: 'Save' });
	await settings.getByRole('button', { name: 'Advanced' }).click();

	const channels = settings.getByRole('spinbutton', { name: 'Channels in a universe' });
	await channels.fill('5111');
	await channels.press('Tab');
	await expect(settings.locator('[data-field=universe_size]').getByRole('alert')).toHaveText(
		'Enter a number from 1 to 512.'
	);
	await expect(save).toBeDisabled();

	await expect(settings.locator('[data-field=center_offset]').getByRole('spinbutton')).toHaveValue(
		'2000000'
	);
	await channels.fill('512');
	await channels.press('Tab');
	await expect(settings.getByRole('alert')).toHaveCount(0);
	await save.click();
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();
	expect(await stored()).toMatchObject({ universe_size: 512, center_offset: 2_000_000 });
	await request.delete(`/api/v2/devices/${device.id}`);
});

test('an address is marked as needed only while the way of sending needs one', async ({ page }) => {
	await page.goto('/#/add-device/e131');
	const address = page.getByRole('textbox', { name: 'Address' });
	await expect(address).toHaveAttribute('aria-required', 'true');
	await page.getByRole('combobox', { name: 'Send to' }).click();
	await page.getByRole('option', { name: 'multicast' }).click();
	await expect(address).not.toHaveAttribute('aria-required');
});

test('a refusal goes when its setting is no longer needed', async ({ page }) => {
	await page.goto('/#/add-device/e131');
	await page.getByRole('textbox', { name: 'Name' }).fill('Stage');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	const reason = page.locator('[data-field=ip_address]').getByRole('alert');
	await expect(reason).toBeVisible();
	await page.getByRole('combobox', { name: 'Send to' }).click();
	await page.getByRole('option', { name: 'multicast' }).click();
	await expect(reason).toBeHidden();
});

test.describe('what LedFx finds by itself', () => {
	const shelf = foundEntry({
		key: 'wled-1',
		type: 'wled',
		name: 'Shelf WLED',
		address: '192.0.2.10',
		add: { name: 'Shelf WLED', ip_address: '192.0.2.10' }
	});
	const bulb = foundEntry({
		key: 'lifx-1',
		type: 'lifx',
		name: 'Bulb',
		address: '192.0.2.11',
		add: { name: 'Bulb', ip_address: '192.0.2.11' }
	});
	const pad = foundEntry({
		key: 'launchpad-1',
		type: 'launchpad',
		name: 'Launchpad X',
		add: { name: 'Launchpad X', pixel_count: 81, rows: 9 }
	});
	const bridge = foundEntry({
		key: 'hue-1',
		type: 'hue',
		kind: 'hub',
		name: 'Hue Bridge',
		address: '192.0.2.12',
		next_step: 'pair',
		add: { address: '192.0.2.12', port: 443 }
	});
	const server = foundEntry({
		key: 'openrgb-1',
		type: 'openrgb',
		kind: 'hub',
		name: 'OpenRGB',
		address: '127.0.0.1',
		next_step: 'choose',
		add: { address: '127.0.0.1', port: 6742 },
		device_count: 3
	});

	/** Takes what is added. A name in refused is refused. */
	async function takeDevices(page: Page, device: { id: string }, refused?: string) {
		const sent: { type: string; config: { name: string } }[] = [];
		await page.route('**/api/v2/devices', async (route) => {
			if (route.request().method() !== 'POST') return route.fallback();
			const body = route.request().postDataJSON();
			if (body.config.name === refused) {
				const problem = { status: 503, title: 'Unavailable', detail: 'It didn’t answer.' };
				return route.fulfill({ status: 503, json: problem });
			}
			sent.push(body);
			await route.fulfill({ status: 201, json: { ...device, own_virtual_id: DESK } });
		});
		return sent;
	}
	const list = (page: Page) => page.getByRole('list', { name: 'Found', exact: true });

	test('is offered on the devices page, and leads to its light once added', async ({
		page,
		request
	}) => {
		const devices: { id: string; name: string; own_virtual_id: string }[] = await read(
			request,
			'/api/v2/devices'
		);
		const device = devices.find(({ own_virtual_id }) => own_virtual_id === DESK)!;
		const change = await answerFound(page, {});
		const sent = await takeDevices(page, device);
		await page.goto('/#/devices');
		await expect(page.getByRole('link', { name: 'Desk', exact: true }).first()).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Found on your network' })).toBeHidden();

		change({ items: [bulb, pad] }); // while the page is open: a message, which moves nothing
		await page.getByRole('button', { name: 'Show', exact: true }).click();
		await expect(list(page).getByRole('listitem')).toHaveText([/Bulb.*LIFX/, /Launchpad X/]);
		await page.getByRole('switch', { name: 'Also make a light for each group of pads' }).click();
		await page.getByRole('button', { name: 'Add Launchpad X' }).click();
		change({ items: [bulb] }); // LedFx has it now
		await expect(page.getByRole('link', { name: 'Added. Open Launchpad X' })).toHaveAttribute(
			'href',
			`#/lights/${DESK}`
		);
		expect(sent).toEqual([{ type: 'launchpad', config: { ...pad.add, create_segments: true } }]);

		// What was added a moment ago gets another address.
		const moved = { address: '192.0.2.99', next_step: 'change_address' as const, add: null };
		change({ items: [bulb, { ...pad, ...moved, device_id: device.id }] });
		await expect(list(page).getByRole('listitem')).toHaveCount(2);
		await expect(list(page)).toContainText('Has a new address: 192.0.2.99');
		await page.getByRole('button', { name: `Ignore ${device.name}` }).click();
		await expect(list(page).getByRole('listitem')).toHaveCount(1);
	});

	test('all can be added at once, and one that is refused says why', async ({ page, request }) => {
		const [device] = await read(request, '/api/v2/devices');
		await answerFound(page, { items: [bulb, pad, shelf, bridge] });
		const sent = await takeDevices(page, device, 'Launchpad X');
		await page.goto('/#/add-device');
		await page.getByRole('button', { name: 'Add 3 devices' }).click();
		await expect(page.getByRole('link', { name: /^Added/ })).toHaveCount(2);
		const refused = list(page).getByRole('listitem').filter({ hasText: 'Launchpad X' });
		await expect(refused.getByRole('alert')).toContainText('It didn’t answer.');
		expect(sent.map(({ config }) => config.name)).toEqual(['Bulb', 'Shelf WLED']);
		await expect(page.getByRole('button', { name: /^Add \d/ })).toBeHidden();
	});

	test('what is ignored is offered no more, until somebody wants it back', async ({ page }) => {
		await answerFound(page, { items: [bulb, shelf] });
		await page.goto('/#/add-device');
		await page.getByRole('button', { name: 'Ignore Bulb' }).click();
		await expect(list(page).getByRole('listitem')).toHaveCount(1);
		await page.getByRole('button', { name: 'Undo' }).click();
		await expect(list(page).getByRole('listitem')).toHaveCount(2);

		await page.getByRole('button', { name: 'Ignore Shelf WLED' }).click();
		await page.getByRole('button', { name: 'Show 1 ignored' }).click();
		await page.getByRole('button', { name: 'Stop ignoring Shelf WLED' }).click();
		await expect(list(page).getByRole('listitem')).toHaveCount(2);
		await expect(page.getByText('ignored', { exact: false })).toBeHidden();
	});

	test('a light at a new address is moved there', async ({ page, request }) => {
		const [device] = await read(request, '/api/v2/devices');
		const moved = { ...shelf, next_step: 'change_address' as const, add: null };
		const change = await answerFound(page, { items: [{ ...moved, device_id: device.id }] });
		const sent: unknown[] = [];
		await page.route(`**/api/v2/devices/${device.id}`, async (route) => {
			sent.push(route.request().postDataJSON());
			change({ items: [] });
			await route.fulfill({ json: device });
		});
		await page.goto('/#/devices');
		const row = list(page).getByRole('listitem');
		await expect(row).toContainText(device.name); // as LedFx calls it
		await expect(row).toContainText('Has a new address: 192.0.2.10');
		await row.getByRole('button', { name: 'Use this address' }).click();
		await expect(row).toBeHidden();
		expect(sent).toEqual([{ config: { ip_address: '192.0.2.10' } }]);
		await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	});

	test('a server is added, and its page lists what is behind it', async ({ page }) => {
		await answerFound(page, { items: [bridge, server] });
		await page.goto('/#/add-device');
		await expect(list(page)).toContainText('127.0.0.1 · 3 devices');
		await page.getByRole('button', { name: 'Choose OpenRGB' }).click();
		// None is there in the network of the tests, and LedFx adds it all the same.
		await expect(page.getByText('LedFx tries again every minute.')).toBeVisible();
		await removeAndConfirm(page);
	});

	test('a search tells what failed, and what to look at', async ({ page }) => {
		const reason = 'LedFx is on no network.';
		await answerFound(page, { reason });
		let done = false;
		const asked = await answerSearches(page, {
			wled: { done: () => done },
			lifx: { problem: 'The port is in use.' }
		});
		await page.goto('/#/add-device');
		await expect(page.getByText(reason)).toBeVisible();
		await expect(page.getByText('Nothing new was found.')).toBeVisible();
		await expect(page.getByText('OpenRGB: Start the SDK server')).toBeVisible();
		expect(asked).toEqual({}); // the page starts no search
		await page.getByRole('button', { name: 'Search' }).click();
		await expect(page.getByRole('button', { name: 'Searching…' })).toBeDisabled();
		await expect(page.getByRole('status').getByText('LIFX: The port is in use.')).toBeVisible();
		done = true;
		await expect(page.getByRole('button', { name: 'Search again' })).toBeEnabled();
		expect(Object.keys(asked).sort()).toEqual(['launchpad', 'lifx', 'wled']);
	});

	test('says when LedFx doesn’t look by itself', async ({ page }) => {
		await page.goto('/#/add-device'); // the LedFx of the tests runs offline
		await expect(page.getByText(/only looks for .* when you search/)).toBeVisible();
		await answerFound(page, { state: 'off' });
		await page.reload();
		await expect(page.getByText('“Look for devices” is switched off')).toBeVisible();
		await page.getByRole('link', { name: 'settings', exact: true }).click();
		await expect(page.getByRole('switch', { name: 'Look for devices' })).toBeVisible();
	});

	test.describe('on a phone', () => {
		test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

		for (const colorScheme of ['dark', 'light'] as const) {
			test(`fits and can be read, ${colorScheme}`, async ({ page }) => {
				await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
				const long = { ...shelf, name: 'A WLED with a very long name '.repeat(3) };
				const gone = { ...bulb, ignored: true, address: null, add: null };
				await answerFound(page, { items: [long, pad, bridge, server, gone] });
				await page.goto('/#/add-device');
				await page.getByRole('button', { name: 'Show 1 ignored' }).click();
				await expect(page.getByRole('button', { name: 'Add Launchpad X' })).toBeVisible();
				expect(await wider(page)).toBeLessThanOrEqual(0);
				expect(await faults(page)).toEqual([]);
			});
		}
	});
});

test('a type that LedFx newly says it can search for needs nothing here', async ({ page }) => {
	// As a later LedFx would say it, of a type that this one can't search for.
	await page.route('**/api/v2/schemas', async (route) => {
		const answer = await route.fetch();
		const all: { kind: string; type: string }[] = await answer.json();
		const json = all.map((each) =>
			each.kind === 'device' && each.type === 'nanoleaf'
				? { ...each, discoverable: true, found_by_itself: true }
				: each
		);
		await route.fulfill({ response: answer, json });
	});
	const asked = await answerSearches(page, {});
	await page.goto('/#/add-device');
	await expect(page.getByText(/LedFx only looks for .*Nanoleaf/)).toBeVisible();
	await page.getByRole('button', { name: 'Search' }).click();
	await expect.poll(() => Object.keys(asked)).toContain('nanoleaf');
});

test('a search for a type that finds none leads back to them all', async ({ page }) => {
	await page.goto('/#/add-device');
	const search = page.getByRole('searchbox', { name: 'Search device types' });
	await search.fill('toaster');
	await expect(page.getByText('No type matches “toaster”.')).toBeVisible();
	await page.getByRole('button', { name: 'Show all' }).click();
	await expect(search).toHaveValue('');
	await expect(search).toBeFocused();
	await expect(page.getByRole('link', { name: /^WLED/ })).toBeVisible();
});

test('an unknown type or device is not found', async ({ page }) => {
	await page.goto('/#/add-device/toaster');
	await expect(page.getByRole('heading', { name: 'Not found' })).toBeVisible();
	await page.goto(`/#/devices/${DESK}`); // a light's id
	await expect(page.getByRole('heading', { name: 'Not found' })).toBeVisible();
	await page.goto(`/#/lights/${ROOM}`);
	await expect(page.getByRole('heading', { name: 'Whole room' })).toBeVisible();
});

test('a device that didn’t answer says what to check, though nothing has failed yet', async ({
	page,
	request
}) => {
	const contacts = ['no_answer', 'unknown'];
	await page.route('**/api/v2/devices', async (route) => {
		const answer = await route.fetch();
		const devices: { online: boolean }[] = await answer.json();
		const json = devices.map((each, at) => ({ ...each, contact: contacts[at] ?? 'answered' }));
		await route.fulfill({ response: answer, json });
	});
	const [silent, unknown] = await read(request, '/api/v2/devices');
	const whatToCheck = page.getByText(m.device_silent_about());
	await page.goto(`/#/devices/${silent.id}`);
	await expect(whatToCheck).toBeVisible();
	await page.goto(`/#/devices/${unknown.id}`);
	await expect(page.getByRole('heading', { name: unknown.name, level: 1 })).toBeVisible();
	await expect(whatToCheck).toBeHidden();
});

test('a device that is offline says why, and since when', async ({ page }) => {
	const since = new Date(Date.now() - 60_000).toISOString();
	const reason = 'No answer from 192.0.2.7.';
	await page.route('**/api/v2/devices', async (route) => {
		const answer = await route.fetch();
		const [first, ...rest] = await answer.json();
		const away = { ...first, online: false, trouble: { code: null, reason, since } };
		await route.fulfill({ response: answer, json: [away, ...rest] });
	});
	await page.goto('/#/devices');
	const row = page.getByRole('listitem').filter({ hasText: 'Offline' }).first();
	await row.getByRole('link').first().click();
	await expect(page.getByRole('status').filter({ hasText: 'No answer' })).toContainText(
		'No answer from 192.0.2.7. Since'
	);
});
