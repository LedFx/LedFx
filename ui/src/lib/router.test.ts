import { expect, test } from 'vitest';
import type {
	DeviceId,
	HubId,
	IntegrationId,
	PlaylistId,
	VenueId,
	VirtualId
} from '$lib/api/types';
import { href, parseRoute, type Route } from './router.svelte';

test.each<Route>([
	{ name: 'lights' },
	{ name: 'scenes' },
	{ name: 'colors' },
	{ name: 'venues' },
	{ name: 'venue', id: 'ven_1' as VenueId },
	{ name: 'audio' },
	{ name: 'explore' },
	{ name: 'settings' },
	{ name: 'log' },
	{ name: 'devices' },
	{ name: 'device', id: 'add' as DeviceId },
	{ name: 'device-full-screen', id: 'dev_7h3k9m2qpx' as DeviceId },
	{ name: 'hub', id: 'hub_1' as HubId },
	{ name: 'own-effects' },
	{ name: 'own-effects', id: 'vrt_1' as never },
	{ name: 'effect-editor', id: 'vrt_1' as VirtualId },
	{ name: 'effect-editor', id: 'vrt_1' as VirtualId, effect: 'eff_1' },
	{ name: 'add-device' },
	{ name: 'integration', id: 'int_1' as IntegrationId },
	{ name: 'add-integration', type: 'qlc' },
	{ name: 'playlist', id: 'pls_1' as PlaylistId },
	{ name: 'add-device', type: 'e131' },
	{ name: 'light', id: 'vrt_8k3q2m9xwz' as VirtualId },
	{ name: 'light-settings', id: 'vrt_8k3q2m9xwz' as VirtualId },
	{ name: 'full-screen', id: 'vrt_8k3q2m9xwz' as VirtualId },
	// Ids of today's LedFx, some of them made by old releases.
	{ name: 'light', id: 'dj bird/50% ü' as VirtualId }
])('a link to $name leads back to it', (route) => {
	expect(parseRoute(href(route as never))).toEqual(route);
});

test.each([
	['#/playlists', 'scenes'],
	['#/integrations', 'settings'],
	['#/home', 'lights'],
	['#/Settings?devices', 'settings'],
	['#/graph/wled-shelf', 'lights'],
	['#/visualiser?fullscreen', 'lights'],
	['#/YZflow', 'lights'],
	['#/reactflow', 'lights'],
	['#/User', 'lights'],
	['#/connect/github/redirect', 'settings'],
	['#/callback', 'lights'],
	['#/Scenes/', 'scenes'],
	['#/settings/', 'settings'],
	['#/visualiser/', 'lights']
])("the address %s of LedFx 2's page leads to %s in any spelling", (hash, name) => {
	expect(parseRoute(hash)).toEqual({ name });
});

test.each(['', '#', '#/'])('"%s" is the start page', (hash) => {
	expect(parseRoute(hash)).toEqual({ name: 'lights' });
});

test.each<[string, Route]>([
	['#/Home', { name: 'lights' }],
	['#/Devices', { name: 'lights' }],
	['#/device/wled-shelf', { name: 'lights' }],
	['#/Scenes', { name: 'scenes' }],
	['#/Playlists', { name: 'scenes' }],
	['#/Integrations', { name: 'settings' }],
	['#/Settings', { name: 'settings' }]
])("%s, a link of LedFx 2's page, leads to $name", (hash, route) => {
	expect(parseRoute(hash)).toEqual(route);
});

test.each([
	'#/lights',
	'#/lights/',
	'#/lights/a/b',
	'#/lights/%E0%A4%A',
	'#/light-settings',
	'#/nothing',
	'#/devices/x/y',
	'#/scenes/x',
	'#/effect-editor',
	'#/effect-editor/vrt_1/'
])('%s is not found', (hash) => {
	expect(parseRoute(hash)).toEqual({ name: 'not-found' });
});
