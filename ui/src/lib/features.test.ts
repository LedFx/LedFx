import { expect, test } from 'vitest';
import { featureGroups } from './features';
import { href, parseRoute, PLAIN_PAGES } from './router.svelte';
import { SECTIONS } from './sections';
import type { LedFx } from './state/ledfx.svelte';

const light = { id: 'vrt_1', config: {}, segments: [], effect: null };
const ledfx = (virtuals: object[] = [light]) =>
	({
		virtuals,
		palette: { colors: [], gradients: [] },
		scenes: [],
		playlists: [],
		savedEffects: [],
		venues: [],
		config: {},
		audio: { inputs: [] },
		soundServers: [],
		integrationTypes: [{ id: 'new', name: 'New', summary: 'Does.', canAdd: true }],
		integrations: []
	}) as unknown as LedFx;
const features = (of = ledfx()) => featureGroups(of).flatMap((group) => group.features);

test('every feature leads to a page that exists', () => {
	for (const { name, to } of features()) {
		expect(to && parseRoute(href(to)), name).toEqual(to);
	}
});

test('every page is in the menu or in Explore, so a new one is not forgotten', () => {
	const reached = [...SECTIONS.map(({ route }) => route), ...features().map(({ to }) => to!)];
	const names = new Set(reached.map(({ name }) => name));
	// Forms and details of a page that is there: of Devices, of Settings, and of About.
	const PARTS = ['add-device', 'about', 'licenses', 'report-file'];
	expect(PLAIN_PAGES.filter((name) => !names.has(name) && !PARTS.includes(name))).toEqual([]);
});

test('without a light, nothing leads to one', () => {
	const pages = features(ledfx([])).map(({ to }) => to?.name);
	expect(pages).toContain(undefined);
	expect(pages.filter((name) => name === 'light' || name === 'light-layout')).toEqual([]);
});
