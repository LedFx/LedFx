<!-- The playlist that plays, on every page where it changes what you see. Nothing without one. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { keepFocusIn } from '$lib/focus';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ByItself from './by-itself.svelte';
	import PlayTime from './play-time.svelte';
	import Transport from './transport.svelte';

	interface Props {
		/** Its buttons are for a thumb that nobody looks at. It comes at once, above a bar at the bottom. */
		big?: boolean;
	}
	let { big = false }: Props = $props();
	const ledfx = useLedFx();
	const player = $derived(ledfx.player);

	const LABELS = {
		previous: m.player_previous,
		play: m.player_play,
		pause: m.player_pause,
		next: m.player_next,
		stop: m.player_stop
	};
	const CAN = Object.keys(LABELS) as (keyof typeof LABELS)[];
	const press = (action: keyof typeof LABELS) =>
		attempt(m.player_failed(), () => ledfx.api.control(action === 'play' ? 'resume' : action));

	let place = $state<ByItself>();
	/** For a press that starts it on this page. */
	export const show = () => place?.show();

	let section = $state<HTMLElement>();
	// It goes when the playlist is stopped, also elsewhere.
	$effect.pre(() => {
		if (!player) keepFocusIn(section);
	});
</script>

{#if big}
	{@render controls()}
{:else}
	<ByItself
		bind:this={place}
		when={!!player}
		says={player
			? m.player_plays({ name: ledfx.playlist(player.playlist)?.name ?? '' })
			: undefined}
	>
		{@render controls()}
	</ByItself>
{/if}

{#snippet controls()}
	{#if player}
		<section bind:this={section} aria-label={m.player_label()} class="mb-6 panel">
			<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3">
				<div class="min-w-40 flex-1">
					<p class="truncate font-medium">
						{ledfx.scene(player.scene)?.name ?? m.shared_removed_scene()}
					</p>
					<p class="truncate text-sm text-muted-foreground">
						<ParaglideMessage
							message={m.player_place}
							inputs={{
								place: player.place,
								count: player.count,
								name: ledfx.playlist(player.playlist)?.name ?? ''
							}}
						>
							{#snippet link({ children })}
								<a href={href({ name: 'playlist', id: player.playlist })} class="text-link">
									{@render children?.()}
								</a>
							{/snippet}
						</ParaglideMessage>
					</p>
					<PlayTime progress={player.progress} isPaused={player.paused} />
				</div>
				<Transport can={CAN} isPaused={player.paused} labels={LABELS} {press} {big} />
			</div>
		</section>
	{/if}
{/snippet}
