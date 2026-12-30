<!--
	What LedFx draws, live: a row of LEDs for a strip, a grid for a matrix. It asks LedFx for frames
	only while it can be seen.
-->
<script lang="ts">
	import { untrack } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { Painter, paintGlow, pixelsIn, rearranged, type Frame } from '$lib/preview/frame';
	import type { Pictured } from '$lib/preview/previews';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { preferences } from '$lib/state/preferences.svelte';

	interface Props {
		/** Something else only when it is another: each new one starts the picture again. */
		of: Pictured;
		label: string;
		pixels: number;
		rows: number;
		/** Why there is no picture at all. */
		off?: string;
		/** What to say until the first picture comes. */
		waiting?: string;
		/** Where there is no LED, for all that LedFx draws there. */
		gaps?: { across: number; down: number; path: string };
		large?: boolean;
		/** Large, and as low as a strip of buttons: something else needs the height. */
		low?: boolean;
		/** Nothing but the pixels, as large as the window. */
		full?: boolean;
		/** One of several beside a large one, which must not be slower for them. */
		small?: boolean;
		/** With what belongs to its LEDs below a strip, or beside a matrix. */
		slim?: boolean;
		/** For each place, which LED of LedFx's frames it shows, if they come in another order. */
		wire?: readonly (number | undefined)[];
	}
	let {
		of,
		label,
		pixels,
		rows,
		off,
		waiting = '',
		gaps,
		low = false,
		large = low,
		full = false,
		small = false,
		slim = false,
		wire
	}: Props = $props();
	const ledfx = useLedFx();

	/** Below this size, separate LEDs would blur into a pattern of their own. */
	const SMALLEST_LED_PX = 7;
	const GUESS_PX = 500;
	/** The most that LedFx lets anybody ask for: a frame then comes with every LED. */
	const EVERY_LED = 2 ** 24;

	let leds = $state<HTMLCanvasElement>();
	let glow = $state<HTMLCanvasElement>();
	let inView = $state(false);
	let pageVisible = $state<DocumentVisibilityState>('visible');
	let ledsWidth = $state(0);
	let stage = $state.raw<DOMRectReadOnly>();
	let size = $state.raw<{ rows: number; columns: number }>();

	// Known before the first frame, so that nothing moves when it comes.
	const isMatrix = $derived((size?.rows ?? rows) > 1);
	const ledPx = $derived(size ? ledsWidth / size.columns : 0);
	const note = $derived.by(() => {
		if (full) return '';
		if (off) return off;
		if (size) return '';
		return preferences.previewsPaused ? m.light_preview_paused() : waiting;
	});

	const width = $derived.by(() => {
		if (!(full || small) || !isMatrix || !size || !stage) return;
		return Math.min(stage.width, (stage.height * size.columns) / size.rows);
	});
	/** As high as an LED is wide, where separate ones show. */
	const height = $derived.by(() => {
		if (isMatrix) return;
		return Math.min(Math.max(ledPx, 10), full ? (stage?.height ?? 10) : large ? 28 : 14);
	});

	function watchView(stage: HTMLElement) {
		const observer = new IntersectionObserver(([entry]) => (inView = !!entry?.isIntersecting));
		observer.observe(stage);
		return () => observer.disconnect();
	}

	/** One light alone gets all that the screen has. Many small ones together must not flood a phone. */
	const quality = $derived.by(() => {
		if (large || full) return { density: devicePixelRatio, fps: 120, most: Infinity };
		return { density: 1, fps: small ? 15 : 60, most: small ? 4096 : Infinity };
	});
	const maxPixels = $derived.by(() => {
		if (!stage?.width || !stage.height) return;
		if (wire) return EVERY_LED;
		const columns = Math.max(Math.ceil(pixels / rows), 1);
		const { density, most } = quality;
		const room = { width: stage.width * density, height: stage.height * density };
		return Math.min(pixelsIn(room, { rows, columns }), most);
	});

	// In another program, such as OBS, nobody could let it go on again.
	const isPaused = $derived(preferences.previewsPaused && !full);
	const watching = $derived(!off && inView && pageVisible === 'visible' && !isPaused);
	$effect(() => {
		if (!watching || !maxPixels) return;
		const watched = of;
		const wanted = { maxPixels, fps: quality.fps };
		// It may draw at once, and what that reads is no reason to start again.
		return untrack(() => ledfx.previews.watch(watched, wanted, draw));
	});

	const painter = $derived(leds && new Painter(leds));
	function draw(sent: Frame) {
		const frame = wire ? rearranged(sent, wire, rows) : sent;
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
		full && 'h-dvh',
		small && 'aspect-[8/5] rounded-sm p-1',
		slim && (isMatrix ? 'size-44 p-4' : 'h-12 px-4'),
		!large && !full && !small && !slim && 'h-28 p-4',
		large && 'rounded-xl',
		low && 'h-20 p-3 md:h-32 md:p-5',
		large && !low && 'p-5 sm:p-8',
		large && !low && (isMatrix ? 'h-44 sm:h-64 lg:h-80' : 'h-28 sm:h-36 lg:h-40')
	]}
>
	<div
		class={[
			'relative',
			!isMatrix ? 'w-full' : !full && !small && 'h-full max-w-full',
			(off || !size) && 'invisible'
		]}
		style:aspect-ratio={isMatrix && size ? `${size.columns} / ${size.rows}` : undefined}
		style:width={width && `${width}px`}
		style:height={height && `${height}px`}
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
			aria-label={label}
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
		<p class={['absolute text-center text-stage-foreground', small ? 'text-xs' : 'text-sm']}>
			{note}
		</p>
	{/if}
</div>

<style>
	/* One round LED per canvas pixel. */
	.leds {
		mask: radial-gradient(circle closest-side, #000 78%, transparent 92%) 0 0 /
			calc(100% / var(--columns)) calc(100% / var(--rows));
	}
</style>
