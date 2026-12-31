import { DESK, expect, PANEL, SHELF, test, removeAndConfirm, choose } from './fixtures/ledfx';
import { isGreen } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';
import { quoted, typeName } from './fixtures/names';

test('make a set of pads, color its lights, change its pads, size and lights, and remove it', async ({
	page,
	request
}) => {
	const stored = async () => (await request.get('/api/v2/pad-sets')).json();

	await page.goto('/#/scenes');
	await page.getByRole('link', { name: m.page_venues() }).click();
	await expect(page.getByRole('heading', { name: m.page_venues(), level: 1 })).toBeVisible();
	await page.getByRole('button', { name: m.shared_new_venue() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Stage');
	await expect(dialog).toContainText(m.new_venue_none());
	const offered = await dialog.locator('fieldset label span.truncate').allTextContents();
	expect(offered).toEqual(offered.toSorted((a, b) => a.localeCompare(b)));
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'Stage', level: 1 })).toBeVisible();

	// Smaller: the pads that fit stay.
	const [before] = await stored();
	const settings = page.getByRole('form', { name: m.venue_page_form() });
	for (const name of [m.venue_page_rows(), m.venue_page_columns()]) {
		const field = settings.getByRole('spinbutton', { name });
		await field.fill('2');
		await field.press('Tab');
	}
	await settings.getByRole('button', { name: m.action_save() }).click();
	const pads = page.getByRole('group', { name: m.shared_pads() });
	await expect(pads.getByRole('button')).toHaveCount(4);
	const { pads: old } = before.grid;
	expect((await stored())[0].grid).toMatchObject({
		rows: 2,
		columns: 2,
		pads: [0, 1, 4, 5].map((i) => old[i])
	});

	// A new name leaves the pads as they are.
	const patched = page.waitForRequest((each) => each.method() === 'PATCH');
	await settings.getByRole('textbox', { name: m.shared_name() }).fill('Main stage');
	await settings.getByRole('button', { name: m.action_save() }).click();
	expect((await patched).postDataJSON()).toEqual({ name: 'Main stage' });
	await expect(page.getByRole('heading', { name: 'Main stage', level: 1 })).toBeVisible();
	await settings.getByRole('textbox', { name: m.shared_name() }).fill('Stage');
	await settings.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'Stage', level: 1 })).toBeVisible();

	// A pad of our own color, and one with a gradient.
	await page.getByRole('button', { name: m.action_change(), exact: true }).click();
	await pads.getByRole('button', { name: m.shared_pad({ number: 2 }) }).click();
	const editor = page.getByRole('region', { name: m.shared_pad({ number: 2 }) });
	await editor.getByRole('button').filter({ hasText: '#' }).click();
	await page.getByLabel(m.color_control_any()).fill('#00ff00');
	await expect.poll(async () => (await stored())[0].grid.pads[1].color).toBe('#00ff00');
	await page.keyboard.press('Escape');
	await pads.getByRole('button', { name: m.shared_pad({ number: 3 }) }).click();
	const third = page.getByRole('region', { name: m.shared_pad({ number: 3 }) });
	await third.getByRole('button', { name: m.venue_pads_kind_gradient(), exact: true }).click();
	await third.locator('button[aria-labelledby]').click();
	await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
	await expect
		.poll(async () => (await stored())[0].grid.pads[2])
		.toMatchObject({ gradient: expect.stringContaining('linear-gradient') });
	expect((await stored())[0].grid.pads[1].color).toBe('#00ff00');

	// The effect goes on in the color of the pad, until it gets its own back.
	const preview = page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }));
	await expect.poll(() => isGreen(preview)).toBe(false);
	await page.getByRole('button', { name: m.venue_pads_use(), exact: true }).click();
	await pads.getByRole('button', { name: m.shared_pad({ number: 2 }) }).click();
	await expect.poll(() => isGreen(preview)).toBe(true);
	const pad = pads.getByRole('button', { name: m.shared_pad({ number: 2 }) });
	await expect(pad).toHaveAttribute('aria-pressed', 'true');
	const hint = page.getByText(m.venue_pads_release());
	await expect(hint).toBeVisible();
	await pad.click();
	await expect.poll(() => isGreen(preview)).toBe(false);
	await expect(pad).toHaveAttribute('aria-pressed', 'false');
	await expect(hint).toBeHidden();

	// Pressed elsewhere.
	const activePad = `/api/v2/pad-sets/${before.id}/active-pad`;
	await request.put(activePad, { data: { pad_index: 1 } });
	await expect(pad).toHaveAttribute('aria-pressed', 'true');
	await request.delete(activePad);
	await expect(pad).toHaveAttribute('aria-pressed', 'false');

	// One that is switched off stays dark, and the page says which.
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	const off = page.getByText(m.venue_pads_switched_off({ count: 1, names: quoted('Shelf strip') }));
	await expect(off).toBeHidden();
	await pad.click();
	await expect(off).toBeVisible();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
	await expect(off).toBeHidden();
	await expect.poll(() => isGreen(preview)).toBe(true);
	await pad.click();

	// A light that is in another venue moves.
	const bar = await (await request.post('/api/v2/pad-sets', { data: { name: 'Bar' } })).json();
	await request.patch(`/api/v2/pad-sets/${bar.id}`, { data: { virtual_ids: [DESK] } });
	await page.getByRole('button', { name: m.venue_page_choose() }).click();
	await dialog.getByRole('checkbox', { name: /Desk.*Bar/ }).click();
	await dialog.getByRole('checkbox', { name: 'Panel' }).click();
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(dialog).toBeHidden();
	const lightsOf = async () =>
		Object.fromEntries(
			(await stored()).map(({ name, virtual_ids }: { name: string; virtual_ids: string[] }) => [
				name,
				virtual_ids.toSorted()
			])
		);
	expect(await lightsOf()).toEqual({ Bar: [], Stage: [DESK, PANEL].toSorted() });
	expect(JSON.stringify(await lightsOf())).not.toContain(SHELF);

	await removeAndConfirm(page);
	await expect(page.getByRole('heading', { name: m.page_venues(), level: 1 })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Bar' })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Stage' })).toBeHidden();
	await choose(page, 'Bar', m.action_rename_more());
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Pub');
	await dialog.getByRole('textbox', { name: m.shared_name() }).press('Enter');
	await choose(page, 'Pub', m.action_remove_more());
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(page.getByText(m.venues_page_none())).toBeVisible();
});

test('a pad or a size that is saved leaves a pad that somebody else has just changed', async ({
	page,
	request
}) => {
	const { id } = await (await request.post('/api/v2/pad-sets', { data: { name: 'Bar' } })).json();
	const at = `/api/v2/pad-sets/${id}`;
	const colorOf = async (pad: number) =>
		(await (await request.get(at)).json()).grid.pads[pad].color;
	// Theirs arrives while the page's change is on its way, so the page can't know of it.
	let theirs = '';
	await page.route(`**${at}`, async (route) => {
		const data = { changed_pads: [{ pad_index: 0, color: theirs }] };
		if (theirs) expect((await request.patch(at, { data })).ok()).toBe(true);
		theirs = '';
		await route.continue();
	});

	await page.goto(`/#/pads/${id}`);
	await page.getByRole('button', { name: m.action_change(), exact: true }).click();
	await page
		.getByRole('group', { name: m.shared_pads() })
		.getByRole('button', { name: m.shared_pad({ number: 2 }) })
		.click();
	const editor = page.getByRole('region', { name: m.shared_pad({ number: 2 }) });
	await editor.getByRole('button').filter({ hasText: '#' }).click();
	theirs = '#010203';
	await page.getByLabel(m.color_control_any()).fill('#00ff00');
	await expect.poll(() => colorOf(1)).toBe('#00ff00');
	expect(await colorOf(0)).toBe('#010203');
	await page.keyboard.press('Escape');

	const settings = page.getByRole('form', { name: m.venue_page_form() });
	const rows = settings.getByRole('spinbutton', { name: m.venue_page_rows() });
	await rows.fill('2');
	await rows.press('Tab');
	theirs = '#040506';
	await settings.getByRole('button', { name: m.action_save() }).click();
	await expect.poll(async () => (await (await request.get(at)).json()).grid.rows).toBe(2);
	expect(await colorOf(0)).toBe('#040506');
	expect(await colorOf(1)).toBe('#00ff00');
	await request.delete(at);
});

test('a pad that waits to be saved is not mistaken for another when the rows get shorter', async ({
	page,
	request
}) => {
	const { id } = await (await request.post('/api/v2/pad-sets', { data: { name: 'Bar' } })).json();
	const at = `/api/v2/pad-sets/${id}`;
	const grid = async () => (await (await request.get(at)).json()).grid;
	let goOn = () => {};
	const held = new Promise<void>((resolve) => (goOn = resolve));
	let sent = 0;
	await page.route(`**${at}`, async (route) => {
		if (++sent === 1) await held;
		await route.continue();
	});

	await page.goto(`/#/pads/${id}`);
	await page.getByRole('button', { name: m.action_change(), exact: true }).click();
	const pads = page.getByRole('group', { name: m.shared_pads() }).getByRole('button');
	await expect(pads).toHaveCount(16);
	for (const [pad, color] of [
		[1, '#010203'],
		[5, '#040506']
	] as const) {
		await pads.nth(pad - 1).click();
		const editor = page.getByRole('region', { name: m.shared_pad({ number: pad }), exact: true });
		await editor.getByRole('button').filter({ hasText: '#' }).click();
		await page.getByLabel(m.color_control_any()).fill(color);
		await page.keyboard.press('Escape');
	}
	// Pad 5 waits for pad 1. In rows of two it is the first pad of the third row, and not of the second.
	await request.patch(at, { data: { grid: { columns: 2 } } });
	await expect(pads).toHaveCount(8);
	const before = await grid();
	goOn();
	await expect.poll(async () => (await grid()).pads[0].color).toBe('#010203');
	await page.waitForTimeout(300); // for what must not come
	expect((await grid()).pads.slice(1)).toEqual(before.pads.slice(1));
	await request.delete(at);
});

test('a pad lights a light that has no effect too', async ({ page, request }) => {
	const venue = await (await request.post('/api/v2/pad-sets', { data: { name: 'Bar' } })).json();
	const green = { rows: 1, columns: 1, pads: [{ color: '#00ff00' }] };
	await request.patch(`/api/v2/pad-sets/${venue.id}`, {
		data: { virtual_ids: [DESK], grid: green }
	});
	await page.goto(`/#/pads/${venue.id}`);
	const preview = page.getByLabel(m.light_preview_label({ name: 'Desk' }));
	const pad = page.getByRole('group', { name: m.shared_pads() }).getByRole('button');
	await pad.click();
	await expect(pad).toHaveAttribute('aria-pressed', 'true');
	await expect(preview).toBeVisible();
	await expect.poll(() => isGreen(preview)).toBe(true);

	// An effect that somebody tries out there goes first.
	const definition = { version: 1, nodes: [], output: null };
	const draft = await request.post('/api/v2/effect-drafts', {
		data: { virtual_id: DESK, definition }
	});
	const tried = page.getByText(m.venue_pads_draft({ count: 1, names: quoted('Desk') }));
	await expect(tried).toBeVisible();
	await request.delete(`/api/v2/effect-drafts/${(await draft.json()).id}`);
	await expect(tried).toBeHidden();
	await pad.click();
	await expect(preview).toBeHidden();
	await request.delete(`/api/v2/pad-sets/${venue.id}`);
});
