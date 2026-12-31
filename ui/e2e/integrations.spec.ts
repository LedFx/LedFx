import { BUTTON, FLASH, SLIDER, startBroker, startQlc } from '../scripts/services.ts';
import { pasted } from './fixtures/clipboard';
import { play } from './fixtures/now-playing';
import { answerSearches } from './fixtures/searches';
import { expect, read, SHELF, test, removeAndConfirm, choose } from './fixtures/ledfx';
import { addScene, removeScene, startScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, typeName } from './fixtures/names';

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
	await page.getByRole('link', { name: m.page_add_integration() }).click();
	await expect(page.getByRole('link', { name: typeName('integration', 'spotify') })).toBeVisible();
	await page.getByRole('link', { name: typeName('integration', 'mqtt_hass') }).click();

	// What it is good for, and what it needs, before any setting.
	await expect(page.getByRole('region', { name: m.integration_guide_gives() })).toBeVisible();
	await expect(
		page.getByRole('link', { name: m.integration_guides_hass_mqtt_link() })
	).toHaveAttribute('href', /config_flow_start.*domain=mqtt/);

	const form = page.getByRole('form', { name: m.shared_integration_settings() });
	const field = form.getByLabel(ledfxTexts.schemas_password_title, { exact: true });
	// Made elsewhere, while the page is open.
	const elsewhere = { type: 'qlc', config: { name: 'Stage', ip_address: '127.0.0.1', port: 1 } };
	await page.getByRole('link', { name: m.page_settings() }).first().click();
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
	await request.post('/api/v2/integrations', { data: elsewhere });
	const stage = page.getByRole('link', { name: 'Stage' });
	await stage.click();
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
	await page.goto('/#/add-integration/mqtt_hass');

	const fill = async (key: string, value: string) => {
		const field = form.locator(`[data-field="${key}"]`);
		const input = field.getByRole('textbox').or(field.getByRole('spinbutton'));
		await input.fill(value);
		await input.press('Tab');
	};
	await fill('ip_address', '127.0.0.1');
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	await fill('port', String(broker.port));
	await fill('username', 'ledfx');
	await field.fill('wrong');
	await form.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(
		page.getByRole('heading', { name: typeName('integration', 'mqtt_hass'), level: 1 })
	).toBeVisible();
	// The broker refuses it, and LedFx tries again. A message says why, and shows more, unless it was
	// refused before the page was there.
	const refused = ledfxTexts.mqtt_login_not_accepted.replace('{address}', '127.0.0.1');
	const why = page.getByRole('listitem').filter({ hasText: refused });
	const show = why.getByRole('button', { name: m.action_show(), exact: true });
	const help = page.getByRole('status', {
		name: m.integration_connection_none({ address: '127.0.0.1' })
	});
	await expect(show.or(help)).toBeVisible({ timeout: 15_000 });
	if (await show.isVisible()) await show.click();
	await expect(help).toContainText(refused, { timeout: 15_000 });
	await expect(help.locator('time')).toBeVisible();
	await expect(page.getByText(m.integration_status_failed(), { exact: true })).toBeVisible();

	// The stored one is never shown, and a change to something else keeps it.
	await expect(field).toHaveValue('');
	await expect(field).toHaveAttribute('placeholder', m.secret_control_stored());
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	await fill('name', 'My home');
	await form.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'My home', level: 1 })).toBeVisible();
	expect(await password()).toBe('wrong');

	await field.fill('open sesame');
	await form.getByRole('button', { name: m.action_save() }).click();
	await expect
		.poll(() => broker.topics.some((topic) => topic.startsWith('homeassistant/')))
		.toBe(true);
	await expect(page.getByText(m.integration_status_connected(), { exact: true })).toBeVisible();
	await expect(help).toBeHidden();
	await expect(field).toHaveValue('');
	expect(await password()).toBe('open sesame');

	await form
		.getByRole('button', {
			name: m.secret_control_remove({ label: ledfxTexts.schemas_password_title })
		})
		.click();
	await expect(field).toHaveAttribute('placeholder', m.secret_control_goes());
	await form.getByRole('button', { name: m.save_form_discard() }).click();
	await expect(field).toHaveAttribute('placeholder', m.secret_control_stored());

	await page.getByRole('link', { name: m.page_settings() }).first().click();
	const row = page.getByRole('listitem').filter({ hasText: 'My home' });
	await expect(row).toContainText(m.integration_status_connected());
	await row.getByRole('switch', { name: 'My home' }).click();
	await expect(row).toContainText(m.shared_off());
	await row.getByRole('link', { name: 'My home' }).click();
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
	broker.stop();
});

test('MQTT: the name of a scene, to copy, starts it', async ({ page, request }) => {
	const broker = await startBroker('open sesame');
	const id = await addScene(request, 'Evening', SHELF, 'rainbow');
	await page.goto('/#/add-integration/mqtt');
	await page.getByRole('button', { name: m.schema_form_advanced() }).click();
	const port = page.locator('[data-field="port"]').getByRole('spinbutton');
	await port.fill(String(broker.port));
	await page.locator('[data-field="username"]').getByRole('textbox').fill('ledfx');
	await page.getByLabel(ledfxTexts.schemas_password_title, { exact: true }).fill('open sesame');
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(page.getByText(m.integration_status_connected(), { exact: true })).toBeVisible();

	const messages = page.getByRole('region', { name: m.integration_guides_mqtt_use() });
	await expect(messages).toContainText('ledfx/SCENE');
	await messages
		.getByRole('button', { name: m.mqtt_messages_copy_scene({ name: 'Evening' }) })
		.click();
	await expect(page.getByText(m.copy_button_done(), { exact: true })).toBeVisible();
	expect(await pasted(page)).toBe('Evening');
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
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
	await page.getByRole('button', { name: m.schema_form_advanced() }).click();
	const port = page.locator('[data-field="port"]').getByRole('spinbutton');
	await port.fill(String(qlc.port));
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(page.getByText(m.integration_status_connected(), { exact: true })).toBeVisible({
		timeout: 15_000
	});

	const links = page
		.getByRole('region', { name: m.integration_guides_qlc_use() })
		.getByRole('listitem');
	const add = page.getByRole('button', { name: m.action_add(), exact: true });
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: m.action_save() });
	// What LedFx offers, also a scene that was made while the page was open.
	const night = await addScene(request, 'Night', SHELF, 'rainbow');
	await add.click();
	await dialog.getByLabel(m.qlc_link_dialog_when()).click();
	for (const name of [
		m.happenings_scene_starts({ name: 'Night' }),
		m.happenings_effect_cleared(),
		m.happenings_effect_starts({ name: typeName('effect', 'rainbow') })
	]) {
		await expect(page.getByRole('option', { name, exact: true })).toBeVisible();
	}
	await page.getByRole('option', { name: m.happenings_scene_starts({ name: 'Evening' }) }).click();
	await expect(save).toBeDisabled();
	await dialog.getByRole('checkbox', { name: 'Strobe' }).click();
	await dialog.getByRole('checkbox', { name: 'Master' }).click();
	// Only one that flashes can be let go.
	await dialog.getByRole('checkbox', { name: 'Night' }).click();
	await expect(
		dialog.getByRole('combobox', { name: m.qlc_link_dialog_button({ name: 'Night' }) })
	).toBeHidden();
	await dialog.getByRole('checkbox', { name: 'Night' }).click();
	const master = dialog.getByRole('spinbutton', { name: 'Master' });
	await master.fill('128');
	await master.press('Tab');
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(links).toContainText(m.qlc_links_pressed({ name: 'Strobe' }));
	await expect(links).toContainText(m.qlc_links_value({ name: 'Master', value: 128 }));
	await start();
	await expect.poll(() => qlc.received).toEqual(['3|255', '7|128']);

	await choose(page, m.happenings_scene_starts({ name: 'Evening' }), m.action_change_more());
	await dialog
		.getByRole('combobox', { name: m.qlc_link_dialog_button({ name: 'Strobe' }) })
		.click();
	await page.getByRole('option', { name: m.qlc_link_dialog_let_go() }).click();
	await save.click();
	await expect(links).toContainText(m.qlc_links_let_go({ name: 'Strobe' }));

	// Off, it sends nothing. A switch shows the change at once, so wait for LedFx to have it.
	const listening = async () => {
		const [qlcId] = (await read(request, '/api/v2/integrations')).map(
			({ id }: { id: string }) => id
		);
		return (await read(request, `/api/v2/integrations/${qlcId}/listeners`))[0]?.active;
	};
	await page.getByRole('switch', { name: m.happenings_scene_starts({ name: 'Evening' }) }).click();
	await expect.poll(listening).toBe(false);
	await start();
	await page.getByRole('switch', { name: m.happenings_scene_starts({ name: 'Evening' }) }).click();
	await expect.poll(listening).toBe(true);
	await start();
	await expect.poll(() => qlc.received.slice(2)).toEqual(['3|0', '7|128']);

	await choose(page, m.happenings_scene_starts({ name: 'Evening' }), m.action_remove_more());
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(
		page.getByText(m.remove_done({ name: m.happenings_scene_starts({ name: 'Evening' }) }))
	).toBeVisible();
	await expect(page.getByText(m.qlc_links_empty())).toBeVisible();

	// An effect that starts.
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const before = await read(request, effect);
	await add.click();
	await dialog.getByLabel(m.qlc_link_dialog_when()).click();
	// By typing, as in a long list the arrow for scrolling can lie over it.
	await page.keyboard.type(m.happenings_effect_starts({ name: typeName('effect', 'energy') }));
	await page.keyboard.press('Enter');
	await dialog.getByRole('checkbox', { name: 'Strobe' }).click();
	await save.click();
	await expect(links).toContainText(
		m.happenings_effect_starts({ name: typeName('effect', 'energy') })
	);
	const sent = qlc.received.length;
	await request.put(effect, { data: { type: 'energy' } });
	await expect.poll(() => qlc.received.slice(sent)).toEqual(['3|255']);
	await request.put(effect, { data: { type: before.type, config: before.config } });
	await choose(
		page,
		m.happenings_effect_starts({ name: typeName('effect', 'energy') }),
		m.action_remove_more()
	);
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(page.getByText(m.qlc_links_empty())).toBeVisible();
	await removeScene(request, night);
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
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
	const form = page.getByRole('form', { name: m.shared_integration_settings() });
	await expect(form).toBeVisible();
	expect(asked).toEqual({}); // nothing searches by itself
	await page.getByRole('button', { name: m.action_search() }).click();
	const found = page.getByRole('list', { name: m.find_panel_found() }).getByRole('listitem');
	await expect(found.filter({ hasText: '192.0.2.30' })).toContainText('1883');

	const address = form.locator('[data-field="ip_address"]').getByRole('textbox');
	const port = form.locator('[data-field="port"]').getByRole('spinbutton');
	await page.getByRole('button', { name: `${m.address_search_use()} Mosquitto` }).click();
	await expect(address).toHaveValue('192.0.2.20');
	await form.getByRole('button', { name: m.schema_form_advanced() }).click();
	await expect(port).toHaveValue('8883');
	await page.getByRole('button', { name: `${m.address_search_use()} Home`, exact: true }).click();
	await expect(address).toHaveValue('192.0.2.30');
	await expect(port).toHaveValue('1883');
	expect(await read(request, '/api/v2/integrations')).toEqual([]);
});

test('Music Assistant: found, let in with a token, and a speaker chosen', async ({
	page,
	request
}) => {
	await answerSearches(page, {
		'music-assistant': {
			result: [
				{ found: 'music_assistant', name: 'Music Assistant', address: '192.0.2.40', port: 8095 }
			]
		}
	});
	await page.goto('/#/add-integration/music_assistant');
	const form = page.getByRole('form', { name: m.shared_integration_settings() });
	await expect(form.getByText(ledfxTexts.schemas_speaker_title)).toBeHidden(); // it is chosen once LedFx is connected
	await page.getByRole('button', { name: m.action_search() }).click();
	await page.getByRole('button', { name: `${m.address_search_use()} Music Assistant` }).click();
	await expect(form.locator('[data-field="ip_address"]').getByRole('textbox')).toHaveValue(
		'192.0.2.40'
	);

	// Nothing answers there, so what a server would say is made up.
	const { id } = await (
		await request.post('/api/v2/integrations', {
			data: { type: 'music_assistant', config: { token: 'made-up' }, active: false }
		})
	).json();
	let status = 'connecting';
	await page.route(/\/api\/v2\/integrations$/, async (route) => {
		const response = await route.fetch();
		const all = (await response.json()) as object[];
		await route.fulfill({ json: all.map((each) => ({ ...each, active: true, status })) });
	});
	let speakers = [
		{ id: 'p2', name: 'Kitchen', online: true, is_playing: true },
		{ id: 'p1', name: 'Bedroom', online: false, is_playing: false }
	];
	await page.route('**/api/v2/integrations/*/speakers', (route) =>
		route.fulfill({ json: speakers })
	);
	await play(page, () => ({ source: 'music_assistant', actions: ['pause'] }));
	const stored = async () =>
		(await read(request, `/api/v2/integrations/${id}`)).config.speaker as string;

	await page.goto('about:blank'); // what was filled in isn't sent
	await page.goto(`/#/integrations/${id}`);
	const choice = page.getByRole('region', { name: m.integration_guides_music_assistant_use() });
	await expect(choice).toContainText(m.speaker_choice_later());
	await expect(choice.getByRole('radio')).toHaveCount(0);

	status = 'connected';
	await page.reload();
	await expect(choice).toContainText('Steady Beat');
	await expect(choice.getByRole('button', { name: m.track_pause() })).toBeVisible();
	const rows = choice.getByRole('listitem');
	await expect(rows).toContainText([m.speaker_choice_any(), 'Bedroom', 'Kitchen']);
	await expect(rows.nth(1)).toContainText(m.shared_not_there());
	await expect(rows.nth(2)).toContainText(m.speaker_choice_plays());
	await expect(rows.first()).not.toContainText(m.speaker_choice_plays());
	await expect(choice.getByRole('radio', { name: m.speaker_choice_any() })).toBeChecked();
	await choice.getByRole('radio', { name: /Kitchen/ }).check();
	await expect.poll(stored).toBe('p2');
	await expect(choice.getByRole('link', { name: m.what_plays_on_lights() })).toBeVisible();

	// By keyboard, the focus stays and the last one counts.
	await choice.getByRole('radio', { name: m.speaker_choice_any() }).focus();
	await choice.getByRole('radio', { name: /Kitchen/ }).focus();
	await page.keyboard.press('ArrowUp');
	await page.keyboard.press('ArrowUp');
	await expect.poll(stored).toBe('');
	await expect(choice.getByRole('radio', { name: m.speaker_choice_any() })).toBeFocused();
	// Not once more up: in Safari the first one leads to no other.
	await page.keyboard.press('ArrowDown');
	await page.keyboard.press('ArrowDown');
	await expect.poll(stored).toBe('p2');

	// LedFx doesn't tell when a speaker starts, stops or goes.
	speakers = [
		{ id: 'p2', name: 'Kitchen', online: true, is_playing: false },
		{ id: 'p1', name: 'Bedroom', online: true, is_playing: true }
	];
	await expect(rows.nth(1)).toHaveText(`Bedroom ${m.speaker_choice_plays()}`, { timeout: 10_000 });
	await expect(rows.nth(2)).toHaveText(/^\s*Kitchen\s*$/);

	// The chosen one is in sight, however many there are.
	const others = Array.from({ length: 60 }, (_, at) => ({
		id: `o${at}`,
		name: `Attic ${at}`,
		online: true,
		is_playing: false
	}));
	speakers.push(...others);
	await page.reload();
	await choice.getByRole('list').evaluate((list) => list.scrollIntoView({ block: 'end' }));
	await expect(choice.getByRole('radio', { name: /Kitchen/ })).toBeInViewport();
	speakers = speakers.slice(0, 2);

	// One that is gone stays chosen, without its id.
	speakers = speakers.slice(1);
	const gone = choice.getByRole('radio', { name: m.speaker_choice_gone() });
	await expect(gone).toBeChecked({ timeout: 10_000 });
	await expect(choice).not.toContainText('p2');
	await choice.getByRole('radio', { name: m.speaker_choice_any() }).check();
	await expect.poll(stored).toBe('');
	await expect(gone).toBeHidden();
	speakers = [];
	await expect(choice.getByRole('listitem')).toHaveCount(1, { timeout: 10_000 }); // whichever plays

	// Without a connection nobody knows how they are.
	speakers = [{ id: 'p1', name: 'Bedroom', online: true, is_playing: true }];
	await expect(rows.nth(1)).toHaveText(`Bedroom ${m.speaker_choice_plays()}`, { timeout: 10_000 });
	status = 'connecting';
	await request.patch(`/api/v2/integrations/${id}`, { data: { config: { name: 'Home' } } });
	await expect(rows.nth(1)).toHaveText(/^\s*Bedroom\s*$/);

	// Another server has other speakers.
	await request.patch(`/api/v2/integrations/${id}`, {
		data: { config: { ip_address: '192.0.2.41', token: 'made-up' } }
	});
	await expect(choice).toContainText(m.speaker_choice_later());
	await expect(choice.getByRole('radio')).toHaveCount(0);

	await request.delete(`/api/v2/integrations/${id}`);
});

test('a search for a broker that finds none doesn’t say there is none', async ({ page }) => {
	await answerSearches(page, {});
	await page.goto('/#/add-integration/mqtt');
	await page.getByRole('button', { name: m.action_search() }).click();
	await expect(page.getByText(m.broker_search_nothing())).toBeVisible();
});

test('a list of links doesn’t say that there are none before LedFx has', async ({
	page,
	request
}) => {
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'spotify', config: { name: 'Spotify' }, active: false }
	});
	const { id } = await made.json();
	let answer = () => {};
	const held = new Promise<void>((done) => (answer = done));
	await page.route('**/api/v2/song-moments', async (route) => {
		await held;
		await route.fulfill({ status: 500, json: { detail: 'It is broken.' } });
	});
	await page.goto(`/#/integrations/${id}`);
	const moments = page.getByRole('region', { name: m.song_moments_list() });
	await expect(moments.getByText(m.shared_loading())).toBeAttached();
	await expect(moments).not.toContainText(m.song_moments_empty());
	answer();
	await expect(moments.getByRole('alert')).toBeVisible();
	await expect(moments.getByText(m.shared_loading())).toHaveCount(0);
	await expect(moments).not.toContainText(m.song_moments_empty());
	await request.delete(`/api/v2/integrations/${id}`);
});

test('what there is already is said where a type is chosen', async ({ page, request }) => {
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'spotify', config: { name: 'Spotify' }, active: false }
	});
	const { id } = await made.json();
	await page.goto('/#/add-integration');
	await expect(page.getByRole('heading', { name: m.shared_choose_type() })).toBeVisible();
	await expect(page.getByRole('link', { name: typeName('integration', 'spotify') })).toContainText(
		m.add_integration_page_have({ count: 1 })
	);
	await request.delete(`/api/v2/integrations/${id}`);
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
	await expect(row).toContainText(m.shared_not_usable());
	await expect(row.getByRole('switch')).toBeHidden();
	await row.getByRole('link', { name: 'Old one' }).click();
	await expect(page.getByText(m.not_usable_integration_type({ type: 'gone' }))).toBeVisible();
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
});

test('Spotify: scenes start at moments of songs', async ({ page, request }) => {
	const [calm, party] = [
		await addScene(request, 'Calm', SHELF, 'rainbow'),
		await addScene(request, 'Party', SHELF, 'gradient')
	];
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'spotify', config: { name: 'Spotify' }, active: false }
	});
	const { id } = await made.json();
	const list = '/api/v2/song-moments';
	const stored = async () =>
		(await read(request, list)) as {
			id: string;
			scene_id: string;
			song_id: string | null;
			position_ms: number;
		}[];
	// As the page of LedFx 2 makes it.
	const old = {
		scene_id: calm,
		song_id: 'x',
		song_name: 'Another - Band',
		song_position: 3_725_000
	};
	const another = m.song_moments_at({ time: '1:02:05', song: 'Another - Band' });
	const byOldPage = await request.post(`/api/integrations/spotify/${id}`, { data: old });
	expect(byOldPage).toBeOK();

	await page.goto(`/#/integrations/${id}`);
	const moments = page.getByRole('region', { name: m.song_moments_list() });
	const here = moments.getByRole('button', { name: m.song_moments_add() });
	await expect(moments).toContainText(another);
	await expect(moments).toContainText(m.song_moments_starts({ scene: 'Calm' }));
	await expect(here).toBeDisabled();
	await expect(moments).toContainText(m.song_moments_no_song());

	const track = {
		song_id: '2JRo0gjbX4GrCqBYdRohoo',
		url: 'https://open.spotify.com/track/2JRo0gjbX4GrCqBYdRohoo',
		position_ms: 65_000,
		duration_ms: 225_000,
		is_playing: true
	};
	let now: Parameters<typeof play>[1] = () => ({ track, actions: ['pause'] });
	await play(page, () => now());
	await page.reload();
	await expect(moments).toContainText('1:07 / 3:45');
	await here.click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText(/1:0[78] .*Steady Beat - Test Bed/);
	await expect(dialog.getByRole('button', { name: m.action_save() })).toBeDisabled();
	await expect(moments).toContainText('1:10 / 3:45', { timeout: 10_000 }); // choosing takes a while
	await dialog.getByRole('combobox', { name: m.song_moments_scene() }).click();
	await page.getByRole('option', { name: 'Calm' }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(dialog).toBeHidden();
	await expect(moments.getByRole('heading', { name: 'Steady Beat' })).toBeVisible();
	expect(await stored()).toHaveLength(2);
	const added = (await stored()).find(({ song_id }) => song_id === track.song_id)!;
	expect(added).toMatchObject({
		scene_id: calm,
		title: 'Steady Beat',
		artist: 'Test Bed',
		duration_ms: 225_000
	});
	expect(added.position_ms).toBeGreaterThanOrEqual(67_000);
	expect(added.position_ms).toBeLessThan(69_000); // as the button was pressed

	await moments.getByRole('button', { name: /1:0[78] .*Steady Beat/ }).click();
	await page.getByRole('menuitem', { name: m.action_change_more() }).click();
	await dialog.getByRole('combobox', { name: m.song_moments_scene() }).click();
	await page.getByRole('option', { name: 'Party' }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(moments).toContainText(m.song_moments_starts({ scene: 'Party' }));
	await choose(page, another, m.action_remove_more(), moments);
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(moments).not.toContainText('Another');
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	expect(await stored()).toMatchObject([{ scene_id: party }]);

	await choose(page, typeName('integration', 'spotify'), m.action_remove_more());
	await dialog.getByRole('button', { name: m.action_cancel() }).click();
	await expect(dialog).toBeHidden();

	// The song goes, and the button that had the focus with it.
	const pause = moments.getByRole('button', { name: m.track_pause() });
	await pause.focus();
	now = () => ({ track: null });
	// LedFx tells of any change, and the page reads it again.
	const showCover = (enabled: boolean) =>
		request.patch('/api/v2/now-playing', { data: { config: { album_art: { enabled } } } });
	await showCover(true);
	await expect(pause).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await showCover(false);

	expect(await request.delete(`/api/v2/integrations/${id}`)).toBeOK();
	expect(await stored()).toHaveLength(1);
	for (const scene of [calm, party]) await removeScene(request, scene);
	expect(await stored()).toHaveLength(0); // a scene takes its moments with it
});

test('scenes start at moments of songs, with any player', async ({ page, request }) => {
	const calm = await addScene(request, 'Calm', SHELF, 'rainbow');
	const list = '/api/v2/song-moments';
	const station = { position_ms: 65_000, is_playing: true };
	let track: object = station;
	await play(page, () => ({ track }));
	await page.goto('/#/now-playing');
	const moments = page.getByRole('region', { name: m.song_moments_list() });
	const here = moments.getByRole('button', { name: m.song_moments_add() });
	await expect(moments).toContainText(m.song_moments_no_place());
	await expect(here).toBeDisabled();

	track = { ...station, duration_ms: 225_000 };
	await page.reload();
	await expect(moments).toContainText(/1:0\d \/ 3:45/); // beside the button, as the track is far above
	await here.click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: m.song_moments_scene() }).click();
	await page.getByRole('option', { name: 'Calm' }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(moments).toContainText(m.song_moments_starts({ scene: 'Calm' }));
	await expect(page.getByText('Steady Beat', { exact: true })).toHaveCount(1); // not twice
	const [added] = await read(request, list);
	expect(added).toMatchObject({ scene_id: calm, song_id: null, duration_ms: 225_000 });

	// Somebody else removes it.
	expect(await request.delete(`${list}/${added.id}`)).toBeOK();
	await expect(moments).toContainText(m.song_moments_empty());
	await removeScene(request, calm);
});
