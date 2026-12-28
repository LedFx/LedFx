<script lang="ts">
	import { tick } from 'svelte';
	import PageSection from '$lib/components/page-section.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import PlayIcon from '@lucide/svelte/icons/play';
	import type { PlaylistId, Settings } from '$lib/api/types';
	import { SECONDS_LIMITS } from '$lib/api/v2/playlists';
	import PageHeader from '$lib/components/page-header.svelte';
	import Player from '$lib/components/player.svelte';
	import PlaylistScenes from '$lib/components/playlist-scenes.svelte';
	import MoreMenu from '$lib/components/more-menu.svelte';
	import RemoveDialog from '$lib/components/remove-dialog.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
	import { parseFields } from '$lib/schema/fields';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { togglePlaylist } from '$lib/state/toggle-playlist';
	import NotFoundPage from './not-found-page.svelte';

	const share = { type: 'integer', minimum: 10, maximum: 300, 'x-ledfx-percent-of': 100 };
	const FIELDS = parseFields(
		{
			required: ['name'],
			properties: {
				name: { type: 'string', title: m.shared_name() },
				seconds: {
					type: 'number',
					title: m.playlist_page_seconds(),
					description: m.playlist_page_seconds_about(),
					minimum: SECONDS_LIMITS.min,
					maximum: SECONDS_LIMITS.max,
					default: 30
				},
				shuffle: {
					type: 'boolean',
					title: m.playlist_page_shuffle(),
					description: m.playlist_page_shuffle_about(),
					default: false
				},
				shortest: {
					...share,
					title: m.playlist_page_shortest(),
					description: m.playlist_page_shortest_about(),
					default: 100
				},
				longest: { ...share, title: m.playlist_page_longest(), default: 100 }
			}
		},
		{ advanced: ['shortest', 'longest'] }
	);

	let { id }: { id: PlaylistId } = $props();
	const ledfx = useLedFx();
	const playlist = $derived(ledfx.playlist(id));

	async function save(changes: Settings) {
		// Both, since LedFx may still have others that were switched off.
		if (playlist && ('shortest' in changes || 'longest' in changes)) {
			const { shortest, longest } = playlist;
			changes = { shortest, longest, ...changes };
		}
		await ledfx.api.savePlaylist(changes, id);
	}
	/** The player has the button that pauses it and plays on, as on every page. */
	const isLoaded = $derived(ledfx.player?.playlist === id);
	let player = $state<Player>();
	let button = $state<HTMLElement | null>(null);
	$effect.pre(() => {
		if (isLoaded && button && button === document.activeElement)
			void tick().then(() => document.querySelector<HTMLElement>('[data-plays]')?.focus());
	});
	let removing = $state(false);
</script>

{#if playlist}
	<PageHeader back={{ to: href({ name: 'scenes' }), label: m.page_scenes() }} title={playlist.name}>
		<!-- It keeps its room: the menu beside it stays. -->
		<Button
			bind:ref={button}
			size="lg"
			class={{ invisible: isLoaded }}
			onclick={() => {
				player?.show();
				void attempt(m.shared_not_started({ name: playlist.name }), () =>
					togglePlaylist(ledfx, id)
				);
			}}
		>
			<PlayIcon />{m.playlist_page_play()}
		</Button>
		<MoreMenu name={playlist.name} remove={() => (removing = true)} />
	</PageHeader>
	<RemoveDialog
		bind:open={removing}
		name={playlist.name}
		description={m.shared_playlist_remove_about()}
		remove={() => ledfx.api.removePlaylist(id)}
		next={{ name: 'scenes' }}
	/>
	<Player bind:this={player} />

	<div class="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
		<PageSection title={m.shared_scenes()}>
			<PlaylistScenes {playlist} />
		</PageSection>
		<PageSection title={m.playlist_page_settings()}>
			<SettingsForm
				label={m.playlist_page_form()}
				fields={FIELDS}
				config={{ ...playlist }}
				{save}
			/>
		</PageSection>
	</div>
{:else}
	<NotFoundPage />
{/if}
