<!-- Plays, pauses and skips: a playlist or a song. It has what can be done now, always in this order. -->
<script lang="ts" generics="Action extends 'previous' | 'play' | 'pause' | 'next' | 'stop'">
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import SkipBackIcon from '@lucide/svelte/icons/skip-back';
	import SkipForwardIcon from '@lucide/svelte/icons/skip-forward';
	import SquareIcon from '@lucide/svelte/icons/square';
	import IconButton from './icon-button.svelte';

	interface Props {
		can: readonly Action[];
		isPaused: boolean;
		/** What each button says of the thing that plays. */
		labels: Record<Action, () => string>;
		press: (action: Action) => void;
		/** For a thumb that nobody looks at. */
		big?: boolean;
	}
	let { can, isPaused, labels, press, big = false }: Props = $props();

	const ICONS = {
		previous: SkipBackIcon,
		play: PlayIcon,
		pause: PauseIcon,
		next: SkipForwardIcon,
		stop: SquareIcon
	};
	const has = (action: string) => (can as readonly string[]).includes(action);
	const plays = $derived(has('play') && (isPaused || !has('pause')));
	/** Play and pause are one button, which keeps the focus as it changes. */
	const buttons = $derived([
		{ id: 'previous', action: 'previous' },
		{ id: 'play', action: plays ? 'play' : 'pause' },
		{ id: 'next', action: 'next' },
		{ id: 'stop', action: 'stop' }
	] as { id: string; action: Action }[]);
</script>

<div class="flex gap-1">
	{#each buttons as { id, action } (id)}
		{#if has(action)}
			<IconButton
				size="icon-lg"
				class={big ? 'size-12 [&_svg]:size-6!' : undefined}
				data-plays={id === 'play' ? '' : undefined}
				label={labels[action]()}
				icon={ICONS[action]}
				onclick={() => press(action)}
			/>
		{/if}
	{/each}
</div>
