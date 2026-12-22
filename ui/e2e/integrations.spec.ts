import { BUTTON, FLASH, SLIDER, startBroker, startQlc } from '../scripts/services.ts';
import { pasted } from './fixtures/clipboard';
import { answerSearches } from './fixtures/searches';
import { expect, read, SHELF, test, removeAndConfirm } from './fixtures/ledfx';
import { addScene, removeScene, startScene } from './fixtures/scenes';

test('connect to Home Assistant, with a password that stays with LedFx', async ({
	page,
	request
}) => {
	const broker = await startBroker('open sesame');
	const password = async () => {
		const { integrations } = await (await request.get('/api/integrations')).json();
		return (Object.values(integrations)[0] as { config: { password: string } }).config.password;
	};
	await page.goto('/#/settings');
	await page.getByRole('link', { name: 'Add an integration' }).click();
	await expect(page.getByRole('link', { name: /Spotify/ })).toBeHidden(); // nothing to do here yet
	await page.getByRole('link', { name: /Home Assistant/ }).click();

	// What it is good for, and what it needs, before any setting.
	await expect(page.getByRole('region', { name: 'What you get' })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Add MQTT to Home Assistant' })).toHaveAttribute(
		'href',
		/config_flow_start.*domain=mqtt/
	);

	const form = page.getByRole('form', { name: 'Integration settings' });
	const field = form.getByLabel('Password', { exact: true });
	// Made elsewhere, while the page is open.
	const elsewhere = { type: 'qlc', config: { name: 'Stage', ip_address: '127.0.0.1', port: 1 } };
	await page.getByRole('link', { name: 'Settings' }).first().click();
	await expect(page.getByText('None yet.')).toBeVisible();
	await request.post('/api/v2/integrations', { data: elsewhere });
	const stage = page.getByRole('link', { name: 'Stage' });
	await stage.click();
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
	await page.goto('/#/add-integration/mqtt_hass');

	const fill = async (name: RegExp, value: string) => {
		const input = form.getByRole('textbox', { name }).or(form.getByRole('spinbutton', { name }));
		await input.fill(value);
		await input.press('Tab');
	};
	await fill(/^Address of the broker/, '127.0.0.1');
	await form.getByRole('button', { name: 'Advanced' }).click();
	await fill(/^Port/, String(broker.port));
	await fill(/^User name/, 'ledfx');
	await field.fill('wrong');
	await form.getByRole('button', { name: 'Connect', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Home Assistant', level: 1 })).toBeVisible();
	// The broker refuses it, and LedFx tries again.
	const help = page.getByRole('status', { name: 'No connection to 127.0.0.1' });
	await expect(help).toContainText('did not accept the user name or password, since', {
		timeout: 15_000
	});
	await expect(help).toContainText('LedFx goes on trying.');

	// The stored one is never shown, and a change to something else keeps it.
	await expect(field).toHaveValue('');
	await expect(field).toHaveAttribute('placeholder', 'Stored');
	await form.getByRole('button', { name: 'Advanced' }).click();
	await fill(/^Name/, 'My home');
	await form.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'My home', level: 1 })).toBeVisible();
	expect(await password()).toBe('wrong');

	await field.fill('open sesame');
	await form.getByRole('button', { name: 'Save' }).click();
	await expect
		.poll(() => broker.topics.some((topic) => topic.startsWith('homeassistant/')))
		.toBe(true);
	await expect(page.getByText('Connected', { exact: true })).toBeVisible();
	await expect(help).toBeHidden();
	await expect(page.getByRole('region', { name: 'In Home Assistant' })).toContainText(
		'It has a device called LedFx now'
	);
	await expect(field).toHaveValue('');
	expect(await password()).toBe('open sesame');

	await form.getByRole('button', { name: 'Remove the stored “Password”' }).click();
	await expect(field).toHaveAttribute('placeholder', 'Goes when you save');
	await form.getByRole('button', { name: 'Discard' }).click();
	await expect(field).toHaveAttribute('placeholder', 'Stored');

	await page.getByRole('link', { name: 'Settings' }).first().click();
	const row = page.getByRole('listitem').filter({ hasText: 'My home' });
	await expect(row).toContainText('Connected');
	await row.getByRole('switch', { name: 'My home' }).click();
	await expect(row).toContainText('Off');
	await row.getByRole('link', { name: 'My home' }).click();
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
	broker.stop();
});

test('MQTT: the name of a scene, to copy, starts it', async ({ page, request }) => {
	const broker = await startBroker('open sesame');
	const id = await addScene(request, 'Evening', SHELF, 'rainbow');
	await page.goto('/#/add-integration/mqtt');
	await page.getByRole('button', { name: 'Advanced' }).click();
	const port = page.getByRole('spinbutton', { name: /^Port/ });
	await port.fill(String(broker.port));
	await page.getByRole('textbox', { name: 'User name' }).fill('ledfx');
	await page.getByLabel('Password', { exact: true }).fill('open sesame');
	await page.getByRole('button', { name: 'Connect', exact: true }).click();
	await expect(page.getByText('Connected', { exact: true })).toBeVisible();

	const messages = page.getByRole('region', { name: 'Start a scene' });
	await expect(messages).toContainText('ledfx/SCENE');
	await messages.getByRole('button', { name: 'Copy the name Evening' }).click();
	await expect(page.getByText('Copied')).toBeVisible();
	expect(await pasted(page)).toBe('Evening');
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
	await removeScene(request, id);
	broker.stop();
});

test('a scene sets buttons and sliders in QLC+', async ({ page, request }) => {
	test.slow(); // In Safari's engine it takes half a minute.
	const qlc = await startQlc([
		{ id: 3, typeId: BUTTON, caption: 'Strobe', actionType: FLASH },
		{ id: 5, typeId: BUTTON, caption: 'Night', actionType: 0 },
		{ id: 7, typeId: SLIDER, caption: 'Master' }
	]);
	const id = await addScene(request, 'Evening', SHELF, 'rainbow');
	const start = () => startScene(request, id);

	await page.goto('/#/add-integration/qlc');
	await page.getByRole('button', { name: 'Advanced' }).click();
	const port = page.getByRole('spinbutton', { name: /^Port/ });
	await port.fill(String(qlc.port));
	await page.getByRole('button', { name: 'Connect', exact: true }).click();
	await expect(page.getByText('Connected', { exact: true })).toBeVisible({ timeout: 15_000 });

	const links = page.getByRole('region', { name: 'What starts what' }).getByRole('listitem');
	const add = page.getByRole('button', { name: 'Add', exact: true });
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: 'Save' });
	// What LedFx offers, also a scene that was made while the page was open.
	const night = await addScene(request, 'Night', SHELF, 'rainbow');
	await add.click();
	await dialog.getByLabel('When').click();
	for (const name of ['Scene Night starts', 'A light loses its effect', 'Effect Rainbow starts']) {
		await expect(page.getByRole('option', { name, exact: true })).toBeVisible();
	}
	await page.getByRole('option', { name: 'Scene Evening starts' }).click();
	await expect(save).toBeDisabled();
	await dialog.getByRole('checkbox', { name: 'Strobe' }).click();
	await dialog.getByRole('checkbox', { name: 'Master' }).click();
	// Only one that flashes can be let go.
	await dialog.getByRole('checkbox', { name: 'Night' }).click();
	await expect(dialog.getByRole('combobox', { name: /^Night/ })).toBeHidden();
	await dialog.getByRole('checkbox', { name: 'Night' }).click();
	const master = dialog.getByRole('spinbutton', { name: /^Master/ });
	await master.fill('128');
	await master.press('Tab');
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(links).toContainText('Strobe pressed, Master 128');
	await start();
	await expect.poll(() => qlc.received).toEqual(['3|255', '7|128']);

	await page.getByRole('button', { name: 'Change “Scene Evening starts”' }).click();
	await dialog.getByRole('combobox', { name: /^Strobe/ }).click();
	await page.getByRole('option', { name: 'Let go' }).click();
	await save.click();
	await expect(links).toContainText('Strobe let go, Master 128');

	// Off, it sends nothing. A switch shows the change at once, so wait for LedFx to have it.
	const listening = async () => {
		const [qlcId] = (await read(request, '/api/v2/integrations')).map(
			({ id }: { id: string }) => id
		);
		return (await read(request, `/api/v2/integrations/${qlcId}/listeners`))[0]?.active;
	};
	await page.getByRole('switch', { name: 'Scene Evening starts' }).click();
	await expect.poll(listening).toBe(false);
	await start();
	await page.getByRole('switch', { name: 'Scene Evening starts' }).click();
	await expect.poll(listening).toBe(true);
	await start();
	await expect.poll(() => qlc.received.slice(2)).toEqual(['3|0', '7|128']);

	await page.getByRole('button', { name: 'Remove “Scene Evening starts”' }).click();
	await expect(page.getByText('Nothing yet.')).toBeVisible();

	// An effect that starts.
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const before = await read(request, effect);
	await add.click();
	await dialog.getByLabel('When').click();
	// By typing, as in a long list the arrow for scrolling can lie over it.
	await page.keyboard.type('Effect Energy');
	await page.keyboard.press('Enter');
	await dialog.getByRole('checkbox', { name: 'Strobe' }).click();
	await save.click();
	await expect(links).toContainText('Effect Energy starts');
	const sent = qlc.received.length;
	await request.put(effect, { data: { type: 'energy' } });
	await expect.poll(() => qlc.received.slice(sent)).toEqual(['3|255']);
	await request.put(effect, { data: { type: before.type, config: before.config } });
	await page.getByRole('button', { name: 'Remove “Effect Energy starts”' }).click();
	await expect(page.getByText('Nothing yet.')).toBeVisible();
	await removeScene(request, night);
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
	await removeScene(request, id);
	qlc.stop();
});

test('a broker that the search finds is filled in, and not saved', async ({ page, request }) => {
	const asked = await answerSearches(page, {
		mqtt: {
			result: [
				{ found: 'broker', name: 'Mosquitto', address: '192.0.2.20', port: 8883 },
				{ found: 'home_assistant', name: 'Home', address: '192.0.2.30', url: null }
			]
		}
	});
	await page.goto('/#/add-integration/mqtt_hass');
	const form = page.getByRole('form', { name: 'Integration settings' });
	await expect(form).toBeVisible();
	expect(asked).toEqual({}); // nothing searches by itself
	await page.getByRole('button', { name: 'Search' }).click();
	const found = page.getByRole('list', { name: 'Found' }).getByRole('listitem');
	await expect(found.filter({ hasText: 'Home Assistant at' })).toContainText(
		'often one at this address, port 1883'
	);

	const address = form.getByRole('textbox', { name: /^Address of the broker/ });
	const port = form.getByRole('spinbutton', { name: /^Port/ });
	await page.getByRole('button', { name: 'Use Mosquitto' }).click();
	await expect(address).toHaveValue('192.0.2.20');
	await form.getByRole('button', { name: 'Advanced' }).click();
	await expect(port).toHaveValue('8883');
	await page.getByRole('button', { name: 'Use Home', exact: true }).click();
	await expect(address).toHaveValue('192.0.2.30');
	await expect(port).toHaveValue('1883');
	expect(await read(request, '/api/v2/integrations')).toEqual([]);
});

test('a search for a broker that finds none doesn’t say there is none', async ({ page }) => {
	await answerSearches(page, {});
	await page.goto('/#/add-integration/mqtt');
	await page.getByRole('button', { name: 'Search' }).click();
	await expect(page.getByText('many brokers don’t announce themselves')).toBeVisible();
});

test('one that LedFx can’t load can only be removed', async ({ page }) => {
	// As after an update that no longer has its type.
	let stored = [{ id: 'itg_old', name: 'Old one', type: 'gone', available: false }];
	await page.route('**/api/v2/integrations{,/*}', async (route) => {
		if (route.request().method() === 'DELETE') {
			stored = [];
			return route.fulfill({ status: 204 });
		}
		await route.fulfill({ json: stored });
	});
	await page.goto('/#/settings');
	const row = page.getByRole('listitem').filter({ hasText: 'Old one' });
	await expect(row).toContainText('Not usable');
	await expect(row.getByRole('switch')).toBeHidden();
	await row.getByRole('link', { name: 'Old one' }).click();
	await expect(page.getByText('doesn’t have the integration type “gone”')).toBeVisible();
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
});
