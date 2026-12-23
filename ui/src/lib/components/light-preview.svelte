<!--
	The live picture of a light: a row of LEDs for a strip, a grid for a matrix.
	It asks LedFx for frames only while it can be seen.
-->
<script lang="ts">
	import { untrack } from 'svelte';
	import { GAP, type Virtual } from '$lib/api/types';
	import { lengthOf, pathOver } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { Painter, paintGlow, pixelsIn, type Frame } from '$lib/preview/frame';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	interface Props {
		light: Virtual;
		large?: boolean;
		/** Large, and as low as a strip of buttons: something else needs the height. */
		low?: boolean;
	}
	let { light, low = false, large = low }: Props = $props();
	const ledfx = useLedFx();

	/** Below this size, separate LEDs would blur into a pattern of their own. */
	const SMALLEST_LED_PX = 7;
	const GUESS_PX = 500;

	let leds = $state<HTMLCanvasElement>();
	let glow = $state<HTMLCanvasElement>();
	let inView = $state(false);
	let pageVisible = $state<DocumentVisibilityState>('visible');
	let ledsWidth = $state(0);
	let stage = $state.raw<DOMRectReadOnly>();
	let size = $state.raw<{ rows: number; columns: number }>();

	// Known before the first frame, so that nothing moves when it comes.
	const isMatrix = $derived((size?.rows ?? light.config.rows ?? 1) > 1);
	const ledPx = $derived(size ? ledsWidth / size.columns : 0);
	/** What somebody tries out shows also on a light that has no effect. */
	const isLit = $derived(light.active || !!light.draft);
	const note = $derived.by(() => {
		if (!isLit) return m.shared_off();
		if (size) return '';
		if (preferences.previewsPaused) return m.light_preview_paused();
		// It sends what a light shows also while it is paused, but not of one that hasn't shown anything yet.
		return ledfx.paused ? m.light_preview_ledfx_paused() : '';
	});

	function watchView(stage: HTMLElement) {
		const observer = new IntersectionObserver(([entry]) => (inView = !!entry?.isIntersecting));
		observer.observe(stage);
		return () => observer.disconnect();
	}

	/** LedFx sends what the effect draws, also where there is no LED. */
	const gaps = $derived.by(() => {
		const { segments, config, pixel_count: count } = light;
		if (config.mapping === 'copy' || !segments.some(({ device_id }) => device_id === GAP)) return;
		const isGap = segments.flatMap((segment) =>
			Array<boolean>(lengthOf(segment)).fill(segment.device_id === GAP)
		);
		const down = Number(config.rows ?? 1);
		const across = Math.floor(count / down);
		return { across, down, path: pathOver({ across, down }, (place) => !!isGap[place]) };
	});

	/** One light alone gets all that the screen has. Many small ones together must not flood a phone. */
	const quality = $derived(
		large ? { density: devicePixelRatio, fps: 120 } : { density: 1, fps: 60 }
	);
	const maxPixels = $derived.by(() => {
		if (!stage?.width || !stage.height) return;
		const rows = Math.max(Number(light.config.rows ?? 1), 1);
		const columns = Math.max(Math.ceil(light.pixel_count / rows), 1);
		const { density } = quality;
		return pixelsIn(
			{ width: stage.width * density, height: stage.height * density },
			{ rows, columns }
		);
	});

	const id = $derived(light.id);
	const watching = $derived(
		isLit && inView && pageVisible === 'visible' && !preferences.previewsPaused
	);
	$effect(() => {
		if (!watching || !maxPixels) return;
		const watched = id;
		const wanted = { maxPixels, fps: quality.fps };
		// It may draw at once, and what that reads is no reason to start again.
		return untrack(() => ledfx.previews.watch(watched, wanted, draw));
	});

	const painter = $derived(leds && new Painter(leds));
	function draw(frame: Frame) {
		if (size?.rows !== frame.rows || size.columns !== frame.columns) {
			size = { rows: frame.rows, columns: frame.columns };
		}
		// Until it is laid out it has no size: the next frame puts that right.
		const { clientWidth, clientHeight } = leds!;
		painter?.paint(frame, {
			width: Math.round((clientWidth || GUESS_PX) * quality.density),
			height: Math.round((clientHeight || GUESS_PX) * quality.density)
		});
		if (glow) paintGlow(glow, leds!);
	}
</script>

<svelte:document bind:visibilityState={pageVisible} />

<div
	{@attach watchView}
	bind:contentRect={stage}
	class={[
		'relative grid place-items-center overflow-hidden bg-stage',
		!large && 'h-28 p-4',
		large && 'rounded-xl',
		low && 'h-20 p-3 md:h-32 md:p-5',
		large && !low && 'p-5 sm:p-8',
		large && !low && (isMatrix ? 'h-44 sm:h-64 lg:h-80' : 'h-28 sm:h-36 lg:h-40')
	]}
>
	<div
		class={['relative', isMatrix ? 'h-full max-w-full' : 'w-full', !(isLit && size) && 'invisible']}
		style:aspect-ratio={isMatrix && size ? `${size.columns} / ${size.rows}` : undefined}
		style:height={isMatrix ? undefined : `${Math.min(Math.max(ledPx, 10), large ? 28 : 14)}px`}
	>
		{#if large}
			<canvas
				bind:this={glow}
				aria-hidden="true"
				class={[
					'absolute w-full opacity-55 blur-2xl',
					isMatrix ? 'inset-0 h-full' : '-inset-y-6 h-[calc(100%+3rem)]'
				]}
			></canvas>
		{/if}
		<canvas
			bind:this={leds}
			bind:clientWidth={ledsWidth}
			aria-label={m.light_preview_label({ name: light.name })}
			data-testid="preview"
			class={[
				'relative size-full [image-rendering:pixelated]',
				ledPx >= SMALLEST_LED_PX ? 'leds' : !isMatrix && 'rounded-full'
			]}
			style:--columns={size?.columns}
			style:--rows={size?.rows}
		></canvas>
		{#if gaps}
			<svg
				viewBox="0 0 {gaps.across} {gaps.down}"
				preserveAspectRatio="none"
				aria-hidden="true"
				class="absolute inset-0 size-full"
			>
				<path d={gaps.path} class="fill-stage" />
			</svg>
		{/if}
	</div>
	{#if note}
		<p class="absolute text-sm text-stage-foreground">{note}</p>
	{/if}
</div>

<style>
	/* One round LED per canvas pixel. */
	.leds {
		mask: radial-gradient(circle closest-side, #000 78%, transparent 92%) 0 0 /
			calc(100% / var(--columns)) calc(100% / var(--rows));
	}
</style>
