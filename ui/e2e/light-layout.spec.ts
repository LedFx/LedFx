import type { Page } from '@playwright/test';
import { expect, type Light, lightNamed, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

/** The button of a device: it says how wide and high its LEDs are. */
const at = (name: string, across: number, down?: number) =>
	new RegExp(`${name}: ${across}\\b${down === undefined ? '' : `\\D+${down}\\b`}`);

const lengths = (segments: Light['segments']) =>
	segments.map(({ device_id, start, end }) => [
		device_id === 'gap' ? 'gap' : 'LEDs',
		end - start + 1
	]);

async function makePicture(page: Page, name: string, devices: string[]) {
	await page.goto('/#/');
	await page.getByRole('button', { name: m.shared_new_light() }).click();
	const dialog = page.getByRole('dialog', { name: m.shared_new_light() });
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill(name);
	for (const device of devices) await dialog.getByRole('checkbox', { name: device }).check();
	await dialog.getByRole('button', { name: m.new_light_picture() }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: m.shared_led_places(), level: 1 })).toBeVisible();
}

test('place a panel and a strip, find the wiring on the LEDs, and cut a corner off', async ({
	page,
	request
}) => {
	await makePicture(page, 'Wall', ['Panel', 'Desk']);
	const form = page.getByRole('form', { name: m.shared_led_places() });
	const save = form.getByRole('button', { name: m.action_save() });
	await expect(
		page.getByText(m.light_layout_summary_gaps({ across: 48, down: 17, lit: 304, gaps: 512 }))
	).toBeVisible();
	expect((await lightNamed(request, 'Wall')).config.rows).toBe(17);

	// The strip is folded into three rows, and the panel below it makes room.
	const strip = form.getByRole('button', { name: at('Desk', 48) });
	await strip.click();
	// No side is longer than all its LEDs in a row.
	await form.getByRole('spinbutton', { name: m.layout_block_down() }).fill('1010');
	await form.getByRole('spinbutton', { name: m.layout_block_down() }).press('Tab');
	await expect(form.getByRole('spinbutton', { name: m.layout_block_down() })).toHaveValue('48');
	await expect(save).toBeInViewport({ ratio: 1 }); // though the picture is long
	// Undo and redo, by the buttons and the keys, as in the effect editor.
	const undo = page.getByRole('button', { name: m.action_undo() });
	const redo = page.getByRole('button', { name: m.action_redo() });
	await expect(redo).toBeDisabled();
	await undo.click();
	await redo.click();
	await expect(redo).toBeDisabled();
	await page.keyboard.press('Control+z');
	await expect(redo).toBeEnabled();
	await page.keyboard.press('Control+Shift+Z');
	await expect(redo).toBeDisabled();
	await undo.click();
	await strip.click();
	await form.getByRole('spinbutton', { name: m.layout_block_across() }).fill('16');
	await form.getByRole('spinbutton', { name: m.layout_block_across() }).press('Tab');
	await expect(form.getByRole('spinbutton', { name: m.layout_block_down() })).toHaveValue('3');
	await expect(
		page.getByText(m.light_layout_summary({ across: 16, down: 19, lit: 304 }))
	).toBeVisible();

	// Three answers to what shines.
	await form.getByRole('button', { name: at('Panel', 16) }).click();
	const lit = (start: number, end: number) =>
		page.waitForResponse((response) => {
			if (!response.url().endsWith('/test-pattern')) return false;
			// Alone: the rest of the light is dark.
			const [part, ...others] = response.request().postDataJSON()?.parts ?? [];
			const isIt = part?.start === start && part.end === end && others.length === 0;
			return isIt && response.status() === 200;
		});
	const first = lit(0, 0);
	await form.getByRole('button', { name: m.layout_block_find() }).click();
	await first;
	const line = lit(0, 15);
	await form.getByRole('button', { name: m.find_wiring_at_bottom_left() }).click();
	await line;
	const next = lit(16, 16);
	await form.getByRole('button', { name: m.find_wiring_up_or_down() }).click();
	await next;
	const ended = page.waitForResponse(
		(response) =>
			response.url().endsWith('/test-pattern') && response.request().method() === 'DELETE'
	);
	await form.getByRole('button', { name: m.find_wiring_other_end() }).click();
	expect((await ended).status()).toBe(204);
	for (const answer of [
		m.corner_bottom_left(),
		m.wiring_choice_columns(),
		m.wiring_choice_zigzag()
	]) {
		await expect(form.getByRole('button', { name: answer })).toHaveAttribute(
			'aria-pressed',
			'true'
		);
	}
	// It never had an effect, and still has none.
	expect((await lightNamed(request, 'Wall')).active).toBe(false);
	expect((await lightNamed(request, 'Wall')).effect).toBeNull();
	// The panel's own light didn't have to make way.
	expect((await lightNamed(request, 'Panel')).active).toBe(true);

	await form.getByRole('button', { name: m.light_layout_none() }).click();
	const corner = form.getByRole('button', { name: at('Panel', 16) });
	await corner.click({ position: { x: 3, y: 3 } });
	await expect(
		page.getByText(m.light_layout_summary({ across: 16, down: 19, lit: 304 }))
	).toBeHidden();
	await save.click();
	await expect(save).toBeDisabled();
	const { segments, config } = await lightNamed(request, 'Wall');
	expect(config).toMatchObject({ rows: 19, mapping: 'span' });
	expect(segments[0]).toMatchObject({ start: 0, end: 47 }); // the desk
	expect(segments[1]).toMatchObject({ device_id: 'gap', start: 0, end: 0 });
	// The wire skips the corner: 15 LEDs up, and the next is the top of the second column.
	expect(segments[2]).toMatchObject({ start: 15, end: 15 });

	// LedFx has only the segments, and the picture is there again.
	await page.reload();
	await page.getByRole('button', { name: at('Panel', 16, 16) }).click();
	await expect(page.getByRole('button', { name: m.wiring_choice_columns() })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await request.delete(`/api/v2/virtuals/${(await lightNamed(request, 'Wall')).id}`);
});

test('a strip around a window has a hole in the middle', async ({ page, request }) => {
	await makePicture(page, 'Window frame', ['Shelf strip']);
	const form = page.getByRole('form', { name: m.shared_led_places() });
	const around = form.getByRole('button', { name: m.layout_block_around() });
	const dialog = page.getByRole('dialog', { name: m.around_dialog_title() });

	// The keys of undo do nothing to what is behind a dialog.
	const undo = page.getByRole('button', { name: m.action_undo() });
	await form.getByRole('button', { name: m.layout_block_turn() }).click();
	await expect(undo).toBeEnabled();
	await around.click();
	await dialog.getByRole('button', { name: m.action_cancel() }).press('Control+z');
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(undo).toBeEnabled();
	await undo.click();
	await expect(undo).toBeDisabled();

	await around.click();
	// A slip of the finger: no side has more LEDs than there are.
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).fill('4545454545');
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).press('Tab');
	await expect(dialog.getByRole('spinbutton', { name: m.around_dialog_left() })).toHaveValue('120');
	for (const [side, count] of [
		[m.around_dialog_top(), '30'],
		[m.around_dialog_right(), '15'],
		[m.around_dialog_bottom(), '30'],
		[m.around_dialog_left(), '45']
	]) {
		await dialog.getByRole('spinbutton', { name: side }).fill(count!);
		await dialog.getByRole('spinbutton', { name: side }).press('Tab');
	}
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).fill('46');
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).press('Tab');
	await expect(dialog.getByRole('status')).toHaveText(
		m.around_dialog_too_many({ count: 120, used: 121 })
	);
	await expect(dialog.getByRole('button', { name: m.around_dialog_place() })).toBeDisabled();
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).press('Enter');
	await expect(dialog).toBeVisible();
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).fill('15');
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).press('Tab');
	await expect(dialog.getByRole('button', { name: m.around_dialog_place() })).toBeEnabled();
	await dialog.getByRole('spinbutton', { name: m.around_dialog_left() }).press('Enter');
	await expect(dialog).toBeHidden();
	const title = page.getByRole('heading', { level: 1 });
	await expect(title).toBeFocused(); // the button that opened it is gone
	await expect(
		page.getByText(m.light_layout_summary_gaps({ across: 32, down: 17, lit: 90, gaps: 454 }))
	).toBeVisible();
	await form.getByRole('button', { name: m.action_save() }).click();
	await expect(form.getByRole('button', { name: m.action_save() })).toBeDisabled();

	const { segments, id } = await lightNamed(request, 'Window frame');
	// From the bottom left, up, and then along the top.
	expect(lengths(segments).slice(0, 4)).toEqual([
		['gap', 1],
		['LEDs', 30],
		['gap', 1],
		['LEDs', 1]
	]);
	expect(segments[1]).toMatchObject({ start: 15, end: 44, invert: false });
	expect(segments[3]).toMatchObject({ start: 14, end: 14 });
	await request.delete(`/api/v2/virtuals/${id}`);
});

test('two in one place can’t be saved, and undo puts it right', async ({ page, request }) => {
	await makePicture(page, 'Two strips', ['Shelf strip', 'Desk']);
	const form = page.getByRole('form', { name: m.shared_led_places() });
	const save = form.getByRole('button', { name: m.action_save() });
	// What is taken away takes its button with it.
	await form.getByRole('button', { name: at('Desk', 48) }).click();
	await form.getByRole('button', { name: m.action_remove_name({ name: 'Desk' }) }).click();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await page.getByRole('button', { name: m.action_undo() }).click();
	await form.getByRole('button', { name: at('Desk', 48) }).press('ArrowDown');
	const collision = form.getByText(
		m.light_layout_collisions({
			pairs: m.light_layout_pair({ first: 'Desk', second: 'Shelf strip' })
		})
	);
	await expect(collision).toBeVisible();
	await expect(save).toBeDisabled();
	await page.getByRole('button', { name: m.action_undo() }).click();
	await expect(collision).toBeHidden();
	await form.getByRole('button', { name: at('Desk', 48) }).press('ArrowRight');
	await save.click();
	await expect(save).toBeDisabled();
	const { segments, id } = await lightNamed(request, 'Two strips');
	expect(lengths(segments)).toEqual([
		['gap', 1],
		['LEDs', 48],
		['gap', 71],
		['LEDs', 120]
	]);
	await request.delete(`/api/v2/virtuals/${id}`);
});

test('each device on its own shows the whole effect', async ({ page, request }) => {
	await page.goto('/#/');
	await page.getByRole('button', { name: m.shared_new_light() }).click();
	const dialog = page.getByRole('dialog', { name: m.shared_new_light() });
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Twins');
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).check();
	await dialog.getByRole('checkbox', { name: 'Desk' }).check();
	await dialog.getByRole('button', { name: m.new_light_each() }).click();
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'Twins', level: 1 })).toBeVisible();
	const { config, id } = await lightNamed(request, 'Twins');
	expect(config.mapping).toBe('copy');
	await request.delete(`/api/v2/virtuals/${id}`);
});

test('the arrow keys only look, and leaving the wiring gives the LEDs back', async ({
	page,
	request
}) => {
	await makePicture(page, 'Two of them', ['Shelf strip', 'Desk']);
	const form = page.getByRole('form', { name: m.shared_led_places() });
	const save = form.getByRole('button', { name: m.action_save() });
	const shelf = form.getByRole('button', { name: at('Shelf strip', 120) });
	const desk = form.getByRole('button', { name: at('Desk', 48) });
	await form.getByRole('button', { name: m.light_layout_dark() }).click();
	await shelf.press('ArrowRight');
	await expect(form.getByRole('status').first()).toContainText(/\b2\b.*Shelf strip/);
	await desk.press('ArrowRight');
	await expect(save).toBeDisabled();
	await desk.press('Enter');
	await expect(shelf).toBeVisible(); // neither took the place of the other
	await expect(desk).toBeVisible();
	await expect(save).toBeEnabled();

	const pattern = (method: string) =>
		page.waitForRequest((each) => each.url().endsWith('/test-pattern') && each.method() === method);
	const shows = pattern('PUT');
	await form.getByRole('button', { name: m.layout_block_find() }).click();
	await shows;
	const ends = pattern('DELETE');
	await shelf.click();
	await ends;
	await request.delete(`/api/v2/virtuals/${(await lightNamed(request, 'Two of them')).id}`);
});
