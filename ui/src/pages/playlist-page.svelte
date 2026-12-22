<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import type { PlaylistId, Settings } from '$lib/api/types';
	import { SECONDS_LIMITS } from '$lib/api/v2/playlists';
	import PageHeader from '$lib/components/page-header.svelte';
	import Player from '$lib/components/player.svelte';
	import PlaylistScenes from '$lib/components/playlist-scenes.svelte';
	import RemoveButton from '$lib/components/remove-button.svelte';
	import SettingsForm from '$lib/components/settings-form.svelte';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
	import { parseFields } from '$lib/schema/fields';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { playPlaylist } from '$lib/state/play-playlist';
	import NotFoundPage from './not-found-page.svelte';

	const share = { type: 'integer', minimum: 10, maximum: 300 };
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
	const isPlaying = $derived(ledfx.player?.playlist === id && !ledfx.player.paused);
	const press = () =>
		isPlaying
			? attempt(m.player_failed(), () => ledfx.api.control('pause'))
			: attempt(m.playlist_page_failed(), () => playPlaylist(ledfx, id));
</script>

{#if playlist}
	<PageHeader back={{ to: href({ name: 'scenes' }), label: m.page_scenes() }} title={playlist.name}>
		<RemoveButton
			name={playlist.name}
			description={m.shared_playlist_remove_about()}
			remove={() => ledfx.api.removePlaylist(id)}
			next={{ name: 'scenes' }}
		/>
		<!-- One button, so that it keeps the focus. -->
		<Button size="lg" onclick={press}>
			{#if isPlaying}
				<PauseIcon />{m.playlist_page_pause()}
			{:else}
				<PlayIcon />{m.playlist_page_play()}
			{/if}
		</Button>
	</PageHeader>
	<Player pageOf={id} />

	<div class="grid grid-cols-1 items-start gap-6 lg:grid-cols-2">
		<section aria-labelledby="scenes">
			<h2 id="scenes" class="mb-3 font-medium">{m.shared_scenes()}</h2>
			<PlaylistScenes {playlist} />
		</section>
		<section aria-labelledby="settings">
			<h2 id="settings" class="mb-3 font-medium">{m.playlist_page_settings()}</h2>
			<SettingsForm
				label={m.playlist_page_form()}
				fields={FIELDS}
				config={{ ...playlist }}
				{save}
			/>
		</section>
	</div>
{:else}
	<NotFoundPage />
{/if}
