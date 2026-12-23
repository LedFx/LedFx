import { DESK, expect, PANEL, SHELF, test, removeAndConfirm } from './fixtures/ledfx';
import { isGreen } from './fixtures/pixels';

test('make a set of pads, colour its lights, change its pads, size and lights, and remove it', async ({
	page,
	request
}) => {
	const stored = async () => (await request.get('/api/v2/pad-sets')).json();

	await page.goto('/#/scenes');
	await page.getByRole('link', { name: 'Colour pads' }).click();
	await expect(page.getByRole('heading', { name: 'Colour pads', level: 1 })).toBeVisible();
	await page.getByRole('button', { name: 'New set of pads' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Stage');
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Stage', level: 1 })).toBeVisible();

	// Smaller: the pads that fit stay.
	const [before] = await stored();
	const settings = page.getByRole('form', { name: 'Name and size of the set' });
	for (const name of ['Rows of pads', 'Pads in a row']) {
		const field = settings.getByRole('spinbutton', { name });
		await field.fill('2');
		await field.press('Tab');
	}
	await settings.getByRole('button', { name: 'Save' }).click();
	const pads = page.getByRole('group', { name: 'Pads' });
	await expect(pads.getByRole('button')).toHaveCount(4);
	const { pads: old } = before.color_pads;
	expect((await stored())[0].color_pads).toMatchObject({
		rows: 2,
		columns: 2,
		pads: [0, 1, 4, 5].map((i) => old[i])
	});

	// A new name leaves the pads as they are.
	const patched = page.waitForRequest((each) => each.method() === 'PATCH');
	await settings.getByRole('textbox', { name: 'Name' }).fill('Main stage');
	await settings.getByRole('button', { name: 'Save' }).click();
	expect((await patched).postDataJSON()).toEqual({ name: 'Main stage' });
	await expect(page.getByRole('heading', { name: 'Main stage', level: 1 })).toBeVisible();
	await settings.getByRole('textbox', { name: 'Name' }).fill('Stage');
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Stage', level: 1 })).toBeVisible();

	// A pad of our own colour, and one with a gradient.
	await page.getByRole('button', { name: 'Change', exact: true }).click();
	await pads.getByRole('button', { name: 'Pad 2' }).click();
	const editor = page.getByRole('region', { name: 'Pad 2' });
	await editor.getByRole('button', { name: 'Colour', exact: true }).click();
	await page.getByLabel('Any colour').fill('#00ff00');
	await expect.poll(async () => (await stored())[0].color_pads.pads[1].color).toBe('#00ff00');
	await page.keyboard.press('Escape');
	await pads.getByRole('button', { name: 'Pad 3' }).click();
	const third = page.getByRole('region', { name: 'Pad 3' });
	await third.getByRole('button', { name: 'Gradient', exact: true }).click();
	await third.getByRole('button', { name: /^Gradient / }).click();
	await page.getByRole('button', { name: 'Rainbow', exact: true }).click();
	await expect
		.poll(async () => (await stored())[0].color_pads.pads[2])
		.toMatchObject({ gradient: expect.stringContaining('linear-gradient') });
	expect((await stored())[0].color_pads.pads[1].color).toBe('#00ff00');

	// The effect goes on in the colour of the pad, until it gets its own back.
	const preview = page.getByLabel('Live preview of Shelf strip');
	await expect.poll(() => isGreen(preview)).toBe(false);
	await page.getByRole('button', { name: 'Use', exact: true }).click();
	await pads.getByRole('button', { name: 'Pad 2' }).click();
	await expect.poll(() => isGreen(preview)).toBe(true);
	const pad = pads.getByRole('button', { name: 'Pad 2' });
	await expect(pad).toHaveAttribute('aria-pressed', 'true');
	const back = page.getByRole('button', { name: 'Back to their own colours' });
	await back.click();
	await expect.poll(() => isGreen(preview)).toBe(false);
	await expect(pad).toHaveAttribute('aria-pressed', 'false');
	await expect(back).toBeDisabled();

	// Pressed elsewhere.
	const override = `/api/v2/pad-sets/${before.id}/override`;
	await request.put(override, { data: { pad_index: 1 } });
	await expect(pad).toHaveAttribute('aria-pressed', 'true');
	await request.delete(override);
	await expect(pad).toHaveAttribute('aria-pressed', 'false');

	// A pad needs something to colour.
	const dark = page.getByText('None of these lights is on');
	await expect(dark).toBeHidden();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	await expect(dark).toBeVisible();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
	await expect(dark).toBeHidden();

	// A light that is in another venue moves.
	const bar = await (await request.post('/api/v2/pad-sets', { data: { name: 'Bar' } })).json();
	await request.patch(`/api/v2/pad-sets/${bar.id}`, { data: { virtual_ids: [DESK] } });
	await page.getByRole('button', { name: 'Choose lights…' }).click();
	await dialog.getByRole('checkbox', { name: /Desk.*Bar/ }).click();
	await dialog.getByRole('checkbox', { name: 'Panel' }).click();
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: 'Save' }).click();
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
	await expect(page.getByRole('heading', { name: 'Colour pads', level: 1 })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Bar' })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Stage' })).toBeHidden();
	await page.getByRole('button', { name: 'More for Bar' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByText('No colour pads yet')).toBeVisible();
});
