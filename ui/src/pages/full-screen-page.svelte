<!--
	Nothing but a light's picture, for a screen, a projector, or another program such as OBS. What is
	over it shows only while somebody moves the mouse or touches the screen.
-->
<script lang="ts">
	import MinimizeIcon from '@lucide/svelte/icons/minimize';
	import { MediaQuery } from 'svelte/reactivity';
	import type { VirtualId } from '$lib/api/types';
	import IconButton from '$lib/components/icon-button.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();
	const light = $derived(ledfx.virtual(id));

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
			goTo({ name: 'light', id }, { replace: true });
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
		light && !isAwake && 'cursor-none'
	]}
>
	{#if light}
		<h1 tabindex="-1" class="sr-only">{light.name}</h1>
		<LightPreview {light} full />
		<IconButton
			label={m.full_screen_page_leave()}
			icon={MinimizeIcon}
			class={[
				'absolute top-2 right-2 size-10 text-stage-foreground focus-visible:opacity-100 md:size-8',
				!isAwake && 'pointer-events-none opacity-0'
			]}
			onclick={leave}
		/>
	{:else if ledfx.loaded}
		<NotFoundPage />
	{/if}
</main>

<style>
	main {
		--stage: #000;
	}
</style>
