import { startNanoleaf } from '../scripts/services.ts';
import { expect, read, test } from './fixtures/ledfx';
import { answerFound, foundEntry } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

const ADDRESS = '127.0.0.21';

test('a Nanoleaf that LedFx found lets it in, and leads to its light', async ({
	page,
	request
}) => {
	test.slow(); // nobody presses the button at first
	const nanoleaf = await startNanoleaf(ADDRESS);
	const { name, port } = nanoleaf;
	const entry = foundEntry({
		key: 'nanoleaf-1',
		type: 'nanoleaf',
		name,
		address: ADDRESS,
		next_step: 'pair',
		add: { name, ip_address: ADDRESS, port }
	});
	await answerFound(page, { items: [entry] });
	await page.goto('/#/devices');
	await page.getByRole('button', { name: `${m.found_list_set_up()} ${name}` }).click();
	const dialog = page.getByRole('dialog', { name: m.pair_title() });
	// What to do is in LedFx's own words, and about this light.
	await expect(dialog.getByRole('status')).toHaveText(ledfxTexts.nanoleaf_button_needed);
	nanoleaf.holdButton();

	await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
	await expect(page).toHaveURL(/#\/lights\//);
	await expect(dialog).toBeHidden();
	const devices: { id: string; type: string; config: object }[] = await read(
		request,
		'/api/v2/devices'
	);
	const added = devices.filter(({ type }) => type === 'nanoleaf');
	expect(added).toMatchObject([{ config: { name, ip_address: ADDRESS, port } }]);
	await request.delete(`/api/v2/devices/${added[0]!.id}`);
	nanoleaf.stop();
});
