// What LedFx can do, as the Explore page lists it. A new feature gets an entry here.
import ArchiveIcon from '@lucide/svelte/icons/archive';
import BlocksIcon from '@lucide/svelte/icons/blocks';
import BookmarkIcon from '@lucide/svelte/icons/bookmark';
import CombineIcon from '@lucide/svelte/icons/combine';
import DiscIcon from '@lucide/svelte/icons/disc-3';
import GridIcon from '@lucide/svelte/icons/grid-2x2';
import ListMusicIcon from '@lucide/svelte/icons/list-music';
import MapPinIcon from '@lucide/svelte/icons/map-pin';
import MicIcon from '@lucide/svelte/icons/mic';
import MonitorIcon from '@lucide/svelte/icons/monitor';
import MoonIcon from '@lucide/svelte/icons/moon-star';
import PartyIcon from '@lucide/svelte/icons/party-popper';
import PaletteIcon from '@lucide/svelte/icons/palette';
import PlugIcon from '@lucide/svelte/icons/plug';
import RadioIcon from '@lucide/svelte/icons/radio-tower';
import LogIcon from '@lucide/svelte/icons/scroll-text';
import SparklesIcon from '@lucide/svelte/icons/sparkles';
import EffectIcon from '@lucide/svelte/icons/wand-sparkles';
import type { Component } from 'svelte';
import { GAP, type Virtual } from '$lib/api/types';
import { hasEffect, hasInput } from '$lib/first-steps';
import { GUIDES } from '$lib/integration-guides';
import { m } from '$lib/paraglide/messages.js';
import type { Address } from '$lib/router.svelte';
import type { LedFx } from '$lib/state/ledfx.svelte';
import { byName } from '$lib/text';

export interface Feature {
	icon: Component;
	name: string;
	about: string;
	/** The way there. None while it leads to a light and there is none. */
	to?: Address;
	isUsed: boolean;
}

interface Entry {
	icon: Component;
	name: () => string;
	about: () => string;
	to: (ledfx: LedFx) => Address | undefined;
	/** Without one, nothing tells whether somebody uses it. */
	isUsed?: (ledfx: LedFx) => boolean;
}

/** A page of a light: of the first that fits, or of the first. */
const onLight =
	(name: 'light' | 'light-layout', fits: (light: Virtual) => unknown = () => false) =>
	({ virtuals }: LedFx): Address | undefined => {
		const light = virtuals.find(fits) ?? virtuals[0];
		return light && { name, id: light.id };
	};
const hasRows = ({ config }: Virtual) => Number(config.rows) > 1;
const spans = ({ segments }: Virtual) =>
	new Set(segments.map(({ device_id }) => device_id).filter((id) => id !== GAP)).size > 1;

const GROUPS: { name: () => string; features: Entry[] }[] = [
	{
		name: m.features_group_move,
		features: [
			{
				icon: EffectIcon,
				name: m.features_effects,
				about: m.features_effects_about,
				to: onLight('light'),
				isUsed: hasEffect
			},
			{
				icon: BookmarkIcon,
				name: m.features_presets,
				about: m.features_presets_about,
				to: onLight('light', ({ effect }) => effect)
			},
			{
				icon: PaletteIcon,
				name: m.features_colors,
				about: m.features_colors_about,
				to: () => ({ name: 'colors' }),
				isUsed: ({ palette }) =>
					[...palette.colors, ...palette.gradients].some(({ builtin }) => !builtin)
			},
			{
				icon: BlocksIcon,
				name: m.own_effects_title,
				about: m.features_own_effects_about,
				to: () => ({ name: 'own-effects' }),
				isUsed: ({ savedEffects }) => savedEffects.length > 0
			},
			{
				icon: CombineIcon,
				name: m.features_across,
				about: m.features_across_about,
				to: () => ({ name: 'lights' }),
				isUsed: ({ virtuals }) => virtuals.some(spans)
			},
			{
				icon: MonitorIcon,
				name: m.features_full_screen,
				about: m.features_full_screen_about,
				to: onLight('light', hasRows)
			},
			{
				icon: MapPinIcon,
				name: m.features_layout,
				about: m.features_layout_about,
				to: onLight('light-layout', hasRows),
				isUsed: ({ virtuals }) => virtuals.some(hasRows)
			}
		]
	},
	{
		name: m.features_group_mood,
		features: [
			{
				icon: SparklesIcon,
				name: m.page_scenes,
				about: m.features_scenes_about,
				to: () => ({ name: 'scenes' }),
				isUsed: ({ scenes }) => scenes.length > 0
			},
			{
				icon: ListMusicIcon,
				name: m.features_playlists,
				about: m.features_playlists_about,
				to: () => ({ name: 'scenes' }),
				isUsed: ({ playlists }) => playlists.length > 0
			},
			{
				icon: PartyIcon,
				name: m.page_live,
				about: m.features_live_about,
				to: () => ({ name: 'live' })
			},
			{
				icon: GridIcon,
				name: m.page_venues,
				about: m.features_pads_about,
				to: () => ({ name: 'venues' }),
				isUsed: ({ venues }) => venues.length > 0
			},
			{
				icon: MoonIcon,
				name: m.features_silence,
				about: m.features_silence_about,
				to: () => ({ name: 'audio' }),
				isUsed: ({ config }) =>
					(config.silence_scene as { enabled?: boolean } | undefined)?.enabled === true
			}
		]
	},
	{
		name: m.features_group_music,
		features: [
			{
				icon: MicIcon,
				name: m.features_input,
				about: m.features_input_about,
				to: () => ({ name: 'audio' }),
				isUsed: hasInput
			},
			{
				icon: RadioIcon,
				name: m.features_servers,
				about: m.features_servers_about,
				to: () => ({ name: 'add-sound-server' }),
				isUsed: ({ soundServers }) => soundServers.length > 0
			},
			{
				icon: DiscIcon,
				name: m.page_now_playing,
				about: m.features_plays_about,
				to: () => ({ name: 'now-playing' }),
				isUsed: ({ nowPlaying }) =>
					Object.values(nowPlaying?.uses ?? {}).some(({ enabled }) => enabled)
			}
		]
	}
];

const CARE: (typeof GROUPS)[number] = {
	name: m.features_group_care,
	features: [
		{
			icon: ArchiveIcon,
			name: m.settings_backup,
			about: m.features_backup_about,
			to: () => ({ name: 'settings' })
		},
		{
			icon: LogIcon,
			name: m.page_log,
			about: m.features_log_about,
			to: () => ({ name: 'log' })
		}
	]
};

/** The integrations that somebody can add, as LedFx describes them. One that is there leads to it. */
function integrations(ledfx: LedFx): Feature[] {
	return ledfx.integrationTypes
		.filter(({ canAdd }) => canAdd)
		.toSorted(byName)
		.map(({ id: type, name, summary }) => {
			const added = ledfx.integrations.find((each) => each.type === type);
			return {
				icon: GUIDES[type]?.icon ?? PlugIcon,
				name,
				about: summary,
				to: added ? { name: 'integration', id: added.id } : { name: 'add-integration', type },
				isUsed: added !== undefined
			};
		});
}

export function featureGroups(ledfx: LedFx): { name: string; features: Feature[] }[] {
	const drawn = ({ name, features }: (typeof GROUPS)[number]) => ({
		name: name(),
		features: features.map((entry) => ({
			icon: entry.icon,
			name: entry.name(),
			about: entry.about(),
			to: entry.to(ledfx),
			isUsed: entry.isUsed?.(ledfx) ?? false
		}))
	});
	return [
		...GROUPS.map(drawn),
		{ name: m.features_group_connect(), features: integrations(ledfx) },
		drawn(CARE)
	];
}
