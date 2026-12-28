<!-- For a party or a gig: what you need in the moment, big enough for a thumb in the dark. -->
<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import ListMusicIcon from '@lucide/svelte/icons/list-music';
	import XIcon from '@lucide/svelte/icons/x';
	import type { Playlist, Scene, Venue } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import FlashButton from '$lib/components/flash-button.svelte';
	import IconButton from '$lib/components/icon-button.svelte';
	import LightsOffButton from '$lib/components/lights-off-button.svelte';
	import LivePads from '$lib/components/live-pads.svelte';
	import LiveTile from '$lib/components/live-tile.svelte';
	import OwnPicture from '$lib/components/own-picture.svelte';
	import Player from '$lib/components/player.svelte';
	import ScenePicture from '$lib/components/scene-picture.svelte';
	import SliderControl from '$lib/components/schema-form/slider-control.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { togglePlaylist } from '$lib/state/toggle-playlist';
	import { startScene } from '$lib/state/start-scene';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();
	const [scenesInOrder, playlistsInOrder, venuesInOrder] = [
		keptOrder<Scene>(),
		keptOrder<Playlist>(),
		keptOrder<Venue>()
	];
	const scenes = $derived(scenesInOrder(ledfx.scenes));
	const playlists = $derived(playlistsInOrder(ledfx.playlists));
	const venues = $derived(venuesInOrder(ledfx.venues));

	const draft = new Draft((changes) => ledfx.api.updateConfig(changes));
	const values = $derived(draft.over(ledfx.config));
</script>

<div class="flex min-h-dvh flex-col gap-4">
	<header class="flex items-center justify-between">
		<h1 tabindex="-1" class="text-xl font-semibold tracking-tight">{m.page_live()}</h1>
		<IconButton
			size="icon-lg"
			class="-mr-3 size-12 [&_svg]:size-6!"
			label={m.live_page_leave()}
			icon={XIcon}
			href={href({ name: 'scenes' })}
		/>
	</header>

	<div class="flex-1">
		{#if scenes.length > 0}
			<h2 class="sr-only">{m.scenes_page_your()}</h2>
			<ul class="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-4">
				{#each scenes as scene (scene.id)}
					<li>
						<LiveTile
							name={scene.name}
							current={scene.active}
							start={() => startScene(ledfx, scene)}
						>
							<ScenePicture {scene} />
						</LiveTile>
					</li>
				{/each}
			</ul>
		{:else}
			<EmptyState title={m.scenes_page_no_scenes()}>{m.scenes_page_no_scenes_about()}</EmptyState>
		{/if}
		{#each venues as venue (venue.id)}<LivePads {venue} />{/each}
		{#if playlists.length > 0}
			<PageSection title={m.scenes_page_playlists()} class="mt-6">
				<ul class="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-4">
					{#each playlists as playlist (playlist.id)}
						<li>
							<LiveTile
								name={playlist.name}
								current={ledfx.isPlaying(playlist.id)}
								start={() => togglePlaylist(ledfx, playlist.id)}
								failure={m.player_failed()}
							>
								<OwnPicture path={playlist.picture}>
									{#snippet instead()}
										<span class="grid h-full place-content-center">
											<ListMusicIcon class="size-8 text-muted-foreground" aria-hidden="true" />
										</span>
									{/snippet}
								</OwnPicture>
							</LiveTile>
						</li>
					{/each}
				</ul>
			</PageSection>
		{/if}
	</div>

	<!-- Under the thumb, whatever is above. A phone on its side has no height for that. -->
	<section
		aria-label={m.shared_all_lights()}
		class="bottom-0 -mx-4 border-t bg-background px-4 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))] [@media(height>=36rem)]:sticky"
	>
		<Player big />
		{#each ledfx.fieldsOf(ledfx.settings.lights) as field (field.key)}
			{#if field.kind === 'slider'}
				<div class="mb-3 [&_[data-slot=slider-thumb]]:size-7 [&_[data-slot=slider-track]]:h-3!">
					<p class="text-sm text-muted-foreground" aria-hidden="true">{field.label}</p>
					<SliderControl
						label={field.label}
						disabled={false}
						value={Number(values[field.key] ?? field.default)}
						min={field.min}
						max={field.max}
						step={field.step}
						percentOf={field.percentOf}
						onchange={(value) => draft.set(field.key, value)}
					/>
				</div>
			{/if}
		{/each}
		<div class="flex gap-3">
			<FlashButton />
			<LightsOffButton class="h-16 flex-1 text-base" />
		</div>
	</section>
</div>
