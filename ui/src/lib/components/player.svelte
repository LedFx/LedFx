<!-- The playlist that plays, on every page where it changes what you see. Nothing without one. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import SkipBackIcon from '@lucide/svelte/icons/skip-back';
	import SkipForwardIcon from '@lucide/svelte/icons/skip-forward';
	import SquareIcon from '@lucide/svelte/icons/square';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { PlaylistId } from '$lib/api/types';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import IconButton from './icon-button.svelte';

	interface Props {
		/** The playlist whose page this is on: the page has the button that plays and pauses it. */
		pageOf?: PlaylistId;
		/** Its buttons are for a thumb that nobody looks at. */
		big?: boolean;
	}
	let { pageOf, big = false }: Props = $props();
	const ledfx = useLedFx();
	const player = $derived(ledfx.player);

	const press = (action: Parameters<typeof ledfx.api.control>[0]) =>
		attempt(m.player_failed(), () => ledfx.api.control(action));
</script>

{#snippet button(label: string, icon: typeof PlayIcon, action: Parameters<typeof press>[0])}
	<IconButton
		size="icon-lg"
		class={big ? 'size-12 [&_svg]:size-6!' : undefined}
		{label}
		{icon}
		onclick={() => press(action)}
	/>
{/snippet}

{#if player}
	<section aria-label={m.player_label()} class="relative mb-6 overflow-hidden panel">
		<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3">
			<div class="min-w-40 flex-1">
				<p class="truncate font-medium">
					{ledfx.scene(player.scene)?.name ?? m.shared_removed_scene()}
				</p>
				<p class="truncate text-sm text-muted-foreground">
					<ParaglideMessage
						message={player.paused ? m.player_paused : m.player_place}
						inputs={{
							place: player.place,
							count: player.count,
							name: ledfx.playlist(player.playlist)?.name ?? ''
						}}
					>
						{#snippet link({ children })}
							<a href={href({ name: 'playlist', id: player.playlist })} class="hover:underline">
								{@render children?.()}
							</a>
						{/snippet}
					</ParaglideMessage>
				</p>
			</div>
			<div class="flex gap-1">
				{@render button(m.player_previous(), SkipBackIcon, 'previous')}
				{#if player.playlist !== pageOf}
					<!-- One button, so that it keeps the focus. -->
					{@render button(
						player.paused ? m.player_resume() : m.player_pause(),
						player.paused ? PlayIcon : PauseIcon,
						player.paused ? 'resume' : 'pause'
					)}
				{/if}
				{@render button(m.player_next(), SkipForwardIcon, 'next')}
				{@render button(m.player_stop(), SquareIcon, 'stop')}
			</div>
		</div>
		{#key player}
			<div
				aria-hidden="true"
				class="time absolute inset-x-0 bottom-0 h-0.5 origin-left bg-primary"
				style:animation-duration="{player.duration}ms"
				style:animation-delay="{player.left - player.duration}ms"
				style:animation-play-state={player.paused ? 'paused' : 'running'}
			></div>
		{/key}
	</section>
{/if}

<style>
	.time {
		animation: fill linear both;
	}
	@keyframes fill {
		from {
			transform: scaleX(0);
		}
	}
</style>
