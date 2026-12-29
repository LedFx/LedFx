// What the menu holds, and which pages belong to each entry.
import AudioLinesIcon from '@lucide/svelte/icons/audio-lines';
import CompassIcon from '@lucide/svelte/icons/compass';
import CpuIcon from '@lucide/svelte/icons/cpu';
import LightbulbIcon from '@lucide/svelte/icons/lightbulb';
import SettingsIcon from '@lucide/svelte/icons/settings';
import SparklesIcon from '@lucide/svelte/icons/sparkles';
import type { Component } from 'svelte';
import { m } from '$lib/paraglide/messages.js';
import type { Address, Route } from '$lib/router.svelte';

export const SECTIONS: {
	name: () => string;
	route: Address;
	icon: Component;
	covers: Route['name'][];
}[] = [
	{
		name: m.page_lights,
		route: { name: 'lights' },
		icon: LightbulbIcon,
		covers: [
			'lights',
			'light',
			'light-settings',
			'light-layout',
			'own-effects',
			'effect-editor',
			'colors'
		]
	},
	{
		name: m.page_scenes,
		route: { name: 'scenes' },
		icon: SparklesIcon,
		covers: ['scenes', 'live', 'playlist', 'venues', 'venue']
	},
	{
		name: m.page_audio,
		route: { name: 'audio' },
		icon: AudioLinesIcon,
		covers: ['audio', 'now-playing', 'sound-server', 'add-sound-server']
	},
	{
		name: m.page_devices,
		route: { name: 'devices' },
		icon: CpuIcon,
		covers: ['devices', 'device', 'add-device', 'hub']
	},
	{ name: m.page_explore, route: { name: 'explore' }, icon: CompassIcon, covers: ['explore'] },
	{
		name: m.page_settings,
		route: { name: 'settings' },
		icon: SettingsIcon,
		covers: [
			'settings',
			'integration',
			'add-integration',
			'log',
			'about',
			'licenses',
			'report-file'
		]
	}
];
