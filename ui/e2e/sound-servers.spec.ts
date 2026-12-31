import { expect, test, read, removeAndConfirm } from './fixtures/ledfx';
import { answerSearches, type Search } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test('add a Snapcast server, listen to it, move it, remove it', async ({ page, request }) => {
	const server = async () => (await request.get('/api/v2/snapcast-servers')).json();
	await page.goto('/#/audio');
	await page.getByRole('link', { name: m.page_add_sound_server() }).click();
	await page.getByRole('link', { name: typeName('audio_server', 'snapcast') }).click();
	const form = page.getByRole('form', { name: m.shared_server_settings() });
	await form.locator('[data-field="name"]').getByRole('textbox').fill('Living Room');
	await form.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(form.getByRole('alert')).toBeVisible(); // an address is needed
	await form.locator('[data-field="host"]').getByRole('textbox').fill('127.0.0.1');
	await form.getByRole('button', { name: m.action_add(), exact: true }).click();

	const input = page.getByRole('radio', { name: 'Living Room' });
	await expect(input).toBeChecked();
	await page
		.getByRole('link', { name: m.audio_server_settings_of({ name: 'Living Room' }) })
		.click();
	await expect(page.getByRole('heading', { name: 'Living Room', level: 1 })).toBeVisible();
	await form.locator('[data-field="name"]').getByRole('textbox').fill('Lounge');
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	await form.locator('[data-field="port"]').getByRole('spinbutton').fill('1');
	await form.getByRole('button', { name: m.action_save() }).click();
	const input_id = expect.any(String);
	await expect.poll(server).toEqual([
		{
			id: 'living-room',
			input_id,
			name: 'Lounge',
			host: '127.0.0.1',
			port: 1,
			client_name: 'LedFx'
		}
	]);
	await expect(page.getByRole('heading', { name: 'Lounge', level: 1 })).toBeVisible();

	await removeAndConfirm(page);
	await expect(page.getByRole('heading', { name: m.page_audio(), level: 1 })).toBeVisible();
	// LedFx still names what was chosen, which nobody can choose again.
	await expect(page.getByRole('radio', { name: 'living-room' })).toBeDisabled();
	await expect(
		page.getByRole('link', { name: m.audio_server_settings_of({ name: 'Lounge' }) })
	).toBeHidden();
	expect(await server()).toEqual([]);
});

test('a Sendspin server that the search finds is added with a click', async ({ page, request }) => {
	// There is no server here. The test bed has a real one.
	const address = 'ws://127.0.0.1:1/sendspin';
	const found = { name: 'Kitchen', address: '127.0.0.1', port: 1, server_url: address };
	const searches: Record<string, Search> = {};
	await answerSearches(page, searches);
	await page.goto('/#/add-sound-server');
	const search = page.getByRole('button', { name: m.action_search() });
	await page.evaluate(() => document.fonts.ready);
	const width = (await search.boundingBox())!.width;
	await search.click();
	await expect(page.getByText(m.add_sound_server_find_nothing())).toBeVisible();
	const again = page.getByRole('button', { name: m.find_panel_search_again() });
	expect((await again.boundingBox())!.width).toBe(width); // though it says something else now

	searches.sendspin = { result: [{ ...found, server_id: null }] };
	await page.getByRole('button', { name: m.find_panel_search_again() }).click();
	await page.getByRole('button', { name: `${m.action_add()} Kitchen` }).click();
	await expect(page.getByRole('radio', { name: 'Kitchen' })).toBeChecked();

	const [server] = await (await request.get('/api/v2/sendspin-servers')).json();
	expect(server).toMatchObject({ server_url: address, client_name: 'LedFx' });
	await page.reload();
	await expect(page.getByRole('radio', { name: 'Kitchen' })).toBeChecked();

	// One that LedFx has already leads to its page.
	searches.sendspin = { result: [{ ...found, server_id: server.id }] };
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: m.action_search() }).click();
	await page.getByRole('list', { name: m.find_panel_found() }).getByRole('link').click();
	await expect(page.getByRole('heading', { name: 'Kitchen', level: 1 })).toBeVisible();
	// Nothing answers at its address, and LedFx has not tried it.
	await expect(
		page.getByRole('main').getByText(m.device_status_online(), { exact: true })
	).toHaveCount(0);
	await page.goBack();
	await page.goto('/#/audio');

	await request.delete(`/api/v2/sendspin-servers/${server.id}`);
	await expect(page.getByRole('radio', { name: /kitchen/ })).toBeDisabled();
});

test('a LedFx that can’t play FLAC says so before a Snapserver is added', async ({ page }) => {
	await page.route('**/api/v2/system', async (route) => {
		const answer = await route.fetch();
		const system = await answer.json();
		system.features.snapcast_flac = false;
		await route.fulfill({ response: answer, json: system });
	});
	await page.goto('/#/add-sound-server/snapcast');
	await expect(page.getByText(m.add_sound_server_no_flac())).toBeVisible();
});

test('a login in the address stays when something else changes', async ({ page, request }) => {
	const made = await request.post('/api/v2/sendspin-servers', {
		data: { name: 'Upstairs', server_url: 'ws://lights:open-sesame@127.0.0.1:1/sendspin' }
	});
	const { id } = await made.json();
	const stored = async () =>
		(await read(request, '/api/v2/sendspin-servers')).find(
			(server: { id: string }) => server.id === id
		);
	expect((await stored()).server_url).not.toContain('open-sesame'); // LedFx never shows it

	const sent: unknown[] = [];
	page.on('request', (asked) => asked.method() === 'PATCH' && sent.push(asked.postDataJSON()));
	await page.goto(`/#/sound-servers/sendspin:${id}`);
	const form = page.getByRole('form', { name: m.shared_server_settings() });
	await expect(form).toContainText(m.field_row_login());
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	await form.locator('[data-field="client_name"]').getByRole('textbox').fill('Lights');
	await form.getByRole('button', { name: m.action_save() }).click();
	await expect.poll(async () => (await stored()).client_name).toBe('Lights');
	expect(sent).toEqual([{ client_name: 'Lights' }]);
	expect((await stored()).secrets_set).toEqual(['server_url']);
	await request.delete(`/api/v2/sendspin-servers/${id}`);
});

test('a search for Sendspin that fails says why', async ({ page }) => {
	await answerSearches(page, { sendspin: { problem: 'No network.' } });
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: m.action_search() }).click();
	await expect(page.getByRole('alert')).toHaveText('No network.');
});
