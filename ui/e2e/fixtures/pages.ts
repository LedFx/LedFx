import type { APIRequestContext, Page } from '@playwright/test';
import { DESK, PANEL, read, ROOM, SHELF } from './ledfx';
import { addScene, removeScene } from './scenes';

/**
 * Makes one of everything that has a page, called so that `named` changes its name, and gives the
 * address of every page. clear() takes it all away again.
 */
export async function everyPage(request: APIRequestContext, named = (name: string) => name) {
	const make = async (path: string, data: object) => (await request.post(path, { data })).json();
	const scene = await addScene(request, named('Evening'), SHELF, 'rainbow');
	const playlist = await make('/api/v2/playlists', {
		name: named('Friday'),
		items: [{ scene_id: scene }],
		default_duration_ms: 30_000
	});
	const venue = await make('/api/v2/pad-sets', { name: named('Stage') });
	const [device] = await read(request, '/api/v2/devices');
	// A light on a part of it, for what its page then shows.
	const part = await make('/api/v2/virtuals', {
		config: { name: named('Left end') },
		segments: [{ device_id: device.id, start: 0, end: 9, invert: false }]
	});
	const [recipe] = await read(request, '/api/v2/effect-recipes');
	const effect = await make('/api/v2/effects', {
		name: named('Mine'),
		definition: recipe.definition
	});

	const integration = await make('/api/v2/integrations', {
		type: 'dmx_input',
		config: { name: named('Desk of the stage') },
		active: false
	});

	const osc = await make('/api/v2/integrations', {
		type: 'osc_control',
		config: { name: named('Phone at the bar') },
		active: false
	});
	const button = await make('/api/v2/control-mappings', {
		control: { type: 'osc', message: '/1/push1' },
		action: { type: 'start_scene', scene_id: scene }
	});

	const addresses = [
		'',
		'colors',
		`lights/${PANEL}`,
		`lights/${DESK}`,
		`light-settings/${ROOM}`,
		`light-layout/${ROOM}`,
		`full-screen/${PANEL}`,
		'own-effects',
		`effect-editor/${SHELF}`,
		`effect-editor/${SHELF}/${effect.id}`,
		'scenes',
		`playlists/${playlist.id}`,
		'pads',
		`pads/${venue.id}`,
		'live',
		'audio',
		'now-playing',
		'add-sound-server',
		'add-sound-server/snapcast',
		'devices',
		`devices/${device.id}`,
		`device-full-screen/${device.id}`,
		'add-device',
		'add-device/e131',
		'add-device/openrgb',
		'add-integration',
		'add-integration/mqtt',
		'add-integration/qlc',
		'explore',
		'settings',
		`integrations/${integration.id}`,
		`integrations/${osc.id}`,
		'log',
		'about',
		'licenses',
		'report-file',
		'nowhere'
	].map((address) => `/#/${address}`);

	return {
		addresses,
		clear: async () => {
			await request.delete(`/api/v2/playlists/${playlist.id}`);
			await removeScene(request, scene);
			await request.delete(`/api/v2/pad-sets/${venue.id}`);
			await request.delete(`/api/v2/virtuals/${part.id}`);
			await request.delete(`/api/v2/effects/${effect.id}`);
			await request.delete(`/api/v2/integrations/${integration.id}`);
			await request.delete(`/api/v2/integrations/${osc.id}`);
			await request.delete(`/api/v2/control-mappings/${button.id}`);
		}
	};
}

/** By how many pixels the page is wider than the screen. */
export const wider = (page: Page) =>
	page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
