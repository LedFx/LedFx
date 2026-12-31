<!--
	Nothing but a picture, for a screen, a projector, or another program such as OBS. What is over it
	shows only while somebody moves the mouse or touches the screen.
-->
<script lang="ts">
	import MinimizeIcon from '@lucide/svelte/icons/minimize';
	import type { Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import IconButton from '$lib/components/icon-button.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, type Address } from '$lib/router.svelte';

	interface Props {
		/** What the picture is of. Undefined when there is none. */
		name: string | undefined;
		/** The page about it, for whoever came here by the link. */
		about: Address;
		children: Snippet;
	}
	let { name, about, children }: Props = $props();

	const AWAKE_MS = 3000;
	let isAwake = $state(false);
	let falls: ReturnType<typeof setTimeout>;
	function wake() {
		isAwake = true;
		clearTimeout(falls);
		falls = setTimeout(() => (isAwake = false), AWAKE_MS);
	}

	/** Two quick taps with a finger happen by chance. */
	const hasMouse = new MediaQuery('pointer: fine');

	let leaving = false;
	function leave() {
		if (leaving) return;
		leaving = true;
		if (document.fullscreenElement) void document.exitFullscreen();
		if (history.state?.place > 0) {
			history.back();
		} else {
			goTo(about, { replace: true });
		}
	}
</script>

<svelte:window
	onpointermove={wake}
	onpointerdown={wake}
	onkeydown={({ key }) => key === 'Escape' && leave()}
/>
<!-- In full screen the browser keeps Escape to itself. -->
<svelte:document onfullscreenchange={() => !document.fullscreenElement && leave()} />

<!-- Not on the window: the double click that led here goes on to that. -->
<main
	ondblclick={() => hasMouse.current && leave()}
	class={[
		'dark relative min-h-dvh bg-stage text-foreground scheme-dark',
		name !== undefined && !isAwake && 'cursor-none'
	]}
>
	{#if name !== undefined}
		<h1 tabindex="-1" class="sr-only">{name}</h1>
	{/if}
	{@render children()}
	{#if name !== undefined}
		<IconButton
			label={m.full_screen_page_leave()}
			icon={MinimizeIcon}
			class={[
				'absolute top-2 right-2 size-10 text-stage-foreground focus-visible:opacity-100 md:size-8',
				!isAwake && 'pointer-events-none opacity-0'
			]}
			onclick={leave}
		/>
	{/if}
</main>

<style>
	main {
		--stage: #000;
	}
</style>
