<!-- The track that plays, as its source names it. As high with one as without, since songs come and go. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import MusicIcon from '@lucide/svelte/icons/music';
	import type { SongAction } from '$lib/api/types';
	import { keepFocusIn } from '$lib/focus';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import PlayTime from './play-time.svelte';
	import SpotifyLink from './spotify-link.svelte';
	import Transport from './transport.svelte';

	const ledfx = useLedFx();
	const track = $derived(ledfx.nowPlaying?.track);
	const actions = $derived(ledfx.nowPlaying?.actions ?? []);
	const cover = $derived(ledfx.nowPlaying?.cover);
	const LABELS = {
		previous: m.track_previous,
		play: m.track_play,
		pause: m.track_pause,
		next: m.track_next
	};
	const press = (action: SongAction) =>
		attempt(m.track_failed(), () => ledfx.api.controlSong(action));
	let section = $state<HTMLElement>();
	// What the player can do changes: there may be no next song, or it plays elsewhere now.
	$effect.pre(() => {
		void [track, actions];
		keepFocusIn(section);
	});
	/** The address of a cover that didn't come. */
	let missing = $state<string>();
</script>

<div
	bind:this={section}
	class="flex min-h-30 min-w-0 items-center gap-4"
	role="group"
	aria-label={m.page_now_playing()}
>
	{#if track && cover && cover !== missing}
		<img
			src={cover}
			alt=""
			class="size-16 shrink-0 rounded-lg bg-muted object-cover"
			onerror={() => (missing = cover)}
		/>
	{:else}
		<span class="grid size-16 shrink-0 place-items-center rounded-lg bg-muted">
			<MusicIcon class="size-6 text-muted-foreground" aria-hidden="true" />
		</span>
	{/if}
	<div class="in-turns flex-1 items-center">
		<p class={['text-sm text-muted-foreground', track && 'invisible']}>{m.track_nothing()}</p>
		{#if track}
			<div>
				<p class="truncate font-medium">{track.title}</p>
				<p class="truncate text-sm text-muted-foreground">{track.about}</p>
				<PlayTime progress={track.progress} isPaused={track.isPaused} />
				{#if actions.length > 0 || track.spotifyUrl}
					<div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
						<Transport can={actions} isPaused={track.isPaused} labels={LABELS} {press} />
						{#if track.spotifyUrl}<SpotifyLink url={track.spotifyUrl} />{/if}
					</div>
				{/if}
			</div>
		{/if}
	</div>
</div>
