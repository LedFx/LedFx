import type { Page } from '@playwright/test';
import { expect, test, read, removeAndConfirm } from './fixtures/ledfx';
import { answerSearches, type Search } from './fixtures/searches';

/** No server is there. What says so comes at the top, and moves what a click is meant for. */
const isMissed = (page: Page, address: string) =>
	expect(page.getByRole('status').filter({ hasText: `${address} can't be reached` })).toBeVisible();

test('add a Snapcast server, listen to it, move it, remove it', async ({ page, request }) => {
	const server = async () => (await request.get('/api/v2/snapcast-servers')).json();
	await page.goto('/#/audio');
	await page.getByRole('link', { name: 'Add a sound server' }).click();
	await page.getByRole('link', { name: /^Snapcast/ }).click();
	const form = page.getByRole('form', { name: 'Server settings' });
	await form.getByRole('textbox', { name: 'Name', exact: true }).fill('Living Room');
	await form.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(form.getByRole('alert')).toBeVisible(); // an address is needed
	await form.getByRole('textbox', { name: 'Address' }).fill('127.0.0.1');
	await form.getByRole('button', { name: 'Add', exact: true }).click();

	const input = page.getByRole('radio', { name: 'Living Room' });
	await expect(input).toBeChecked();
	await isMissed(page, '127.0.0.1:1704');
	await page.getByRole('link', { name: 'Settings of “Living Room”' }).click();
	await expect(page.getByRole('heading', { name: 'Living Room', level: 1 })).toBeVisible();
	await form.getByRole('textbox', { name: 'Name', exact: true }).fill('Lounge');
	await form.getByRole('button', { name: 'Advanced' }).click();
	await form.getByRole('spinbutton', { name: 'Port' }).fill('1');
	await form.getByRole('button', { name: 'Save' }).click();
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
	await isMissed(page, '127.0.0.1:1');

	await removeAndConfirm(page);
	await expect(page.getByRole('heading', { name: 'Audio', level: 1 })).toBeVisible();
	// LedFx still names what was chosen, which nobody can choose again.
	await expect(page.getByRole('radio', { name: 'living-room' })).toBeDisabled();
	await expect(page.getByRole('link', { name: 'Settings of “Lounge”' })).toBeHidden();
	expect(await server()).toEqual([]);
});

test('a Sendspin server that the search finds is added with a click', async ({ page, request }) => {
	// There is no server here. The test bed has a real one.
	const address = 'ws://127.0.0.1:1/sendspin';
	const found = { name: 'Kitchen', address: '127.0.0.1', port: 1, server_url: address };
	const searches: Record<string, Search> = {};
	await answerSearches(page, searches);
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: 'Search' }).click();
	await expect(page.getByText('Nothing was found.')).toBeVisible();

	searches.sendspin = { result: [{ ...found, server_id: null }] };
	await page.getByRole('button', { name: 'Search again' }).click();
	await page.getByRole('button', { name: 'Add Kitchen' }).click();
	await expect(page.getByRole('radio', { name: 'Kitchen' })).toBeChecked();
	await isMissed(page, address);

	const [server] = await (await request.get('/api/v2/sendspin-servers')).json();
	expect(server).toMatchObject({ server_url: address, client_name: 'LedFx' });
	await page.reload();
	await expect(page.getByRole('radio', { name: 'Kitchen' })).toBeChecked();

	// One that LedFx has already leads to its page.
	searches.sendspin = { result: [{ ...found, server_id: server.id }] };
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: 'Search' }).click();
	await page.getByRole('link', { name: 'Added. Open Kitchen' }).click();
	await expect(page.getByRole('heading', { name: 'Kitchen', level: 1 })).toBeVisible();
	// Nothing answers at its address, and LedFx has not tried it.
	await expect(page.getByRole('main').getByText('Online', { exact: true })).toHaveCount(0);
	await page.goBack();
	await page.goto('/#/audio');

	await request.delete(`/api/v2/sendspin-servers/${server.id}`);
	await expect(page.getByRole('radio', { name: /kitchen/ })).toBeDisabled();
});

test('a LedFx that can’t play FLAC says what to set on the Snapserver', async ({ page }) => {
	await page.route('**/api/v2/system', async (route) => {
		const answer = await route.fetch();
		const system = await answer.json();
		system.features.snapcast_flac = false;
		await route.fulfill({ response: answer, json: system });
	});
	await page.goto('/#/add-sound-server/snapcast');
	await expect(page.getByText('This LedFx can’t play FLAC')).toBeVisible();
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
	const form = page.getByRole('form', { name: 'Server settings' });
	await expect(form).toContainText('LedFx keeps a login with it');
	await form.getByRole('button', { name: 'Advanced' }).click();
	await form.getByRole('textbox', { name: "LedFx's name there" }).fill('Lights');
	await form.getByRole('button', { name: 'Save' }).click();
	await expect.poll(async () => (await stored()).client_name).toBe('Lights');
	expect(sent).toEqual([{ client_name: 'Lights' }]);
	expect((await stored()).secrets_set).toEqual(['server_url']);
	await request.delete(`/api/v2/sendspin-servers/${id}`);
});

test('a search for Sendspin that fails says why', async ({ page }) => {
	await answerSearches(page, { sendspin: { problem: 'No network.' } });
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: 'Search' }).click();
	await expect(page.getByRole('alert')).toHaveText('No network.');
});
