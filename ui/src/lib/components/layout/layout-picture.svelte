<!--
	The LEDs as somebody sees them from the front. What a press on a block does depends on the tool: move
	it, or point at a place in it. With the keyboard, the arrow keys do either.
-->
<script lang="ts">
	import type { DeviceId } from '$lib/api/types';
	import { ledsOf, pathOver, wireOrder, type Block, type Layout } from '$lib/layout/layout';

	export interface Spot {
		block: number;
		/** From the top left of the block. */
		column: number;
		row: number;
	}
	interface Props {
		layout: Layout;
		nameOf: (block: number) => string;
		countOf: (device: DeviceId) => number | undefined;
		selected?: number;
		/** Without it, it is only a picture. */
		tool?: 'move' | 'places';
		onmove?: (block: number, to: { x: number; y: number }, goesOn: boolean) => void;
		/** From where the pointer went down to where it is. isDone: it was let go. */
		onpoint?: (from: Spot, to: Spot, isDone: boolean) => void;
		/** The arrow keys went to a place, which changes nothing. */
		onlook?: (at: Spot) => void;
		class?: string;
	}
	let {
		layout,
		nameOf,
		countOf,
		selected = $bindable(),
		tool,
		onmove,
		onpoint,
		onlook,
		class: className
	}: Props = $props();

	const LARGEST_PLACE_PX = 36;
	/** A strip is one LED high. Lower than this, nobody could take hold of it. */
	const LOWEST_ROW_PX = 14;
	const TALLEST_PX = 520;
	/** Below this, dots would blur into a pattern of their own. */
	const SMALLEST_DOT_PX = 5;

	let width = $state(0);
	const fitted = $derived.by(() => {
		const place = Math.min(
			LARGEST_PLACE_PX,
			(width || 600) / layout.across,
			Math.max(TALLEST_PX / layout.down, 1)
		);
		return { x: place, y: Math.max(place, Math.min(LOWEST_ROW_PX, TALLEST_PX / layout.down)) };
	});
	/** While something is dragged, the picture under it keeps its size. */
	let held = $state.raw<{ x: number; y: number }>();
	const place = $derived(held ?? fitted);

	/** The wire, by the ends of its lines: enough to draw it, however many LEDs there are. */
	function wireOf({ across, down, wiring }: Block): string {
		const order = wireOrder({ across, down }, wiring);
		const length = wiring.along === 'rows' ? across : down;
		return order
			.filter((_, step) => step % length === 0 || step % length === length - 1)
			.map((at) => `${(at % across) + 0.5},${Math.floor(at / across) + 0.5}`)
			.join(' ');
	}
	/** The places without a light in them. */
	function emptyOf(block: Block): string {
		const { leds } = ledsOf(block, countOf(block.device));
		return pathOver(block, (at) => leds[at] === undefined);
	}
	const drawings = $derived(
		layout.blocks.map((block) => ({
			wire: block.drawn ? '' : wireOf(block),
			empty: emptyOf(block),
			start: block.drawn ? undefined : wireOrder(block, block.wiring)[0]!
		}))
	);

	// ---- Pointer and keys
	let from: { spot: Spot; x: number; y: number; block: Block } | undefined;
	let hasMoved = false;
	/** Where the keys are. */
	let cursor = $state<Spot>();

	const within = (value: number, count: number) => Math.min(count - 1, Math.max(0, value));
	function spotAt(at: number, event: PointerEvent): Spot {
		const { across, down } = layout.blocks[at]!;
		const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
		return {
			block: at,
			column: within(Math.floor((event.clientX - box.left) / place.x), across),
			row: within(Math.floor((event.clientY - box.top) / place.y), down)
		};
	}
	function down(at: number, event: PointerEvent) {
		if (event.button !== 0) return;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		held = fitted;
		hasMoved = false;
		selected = at;
		cursor = undefined;
		const spot = spotAt(at, event);
		from = { spot, x: event.clientX, y: event.clientY, block: layout.blocks[at]! };
		if (tool === 'places') onpoint?.(spot, spot, false);
	}
	function move(at: number, event: PointerEvent) {
		if (!from) return;
		if (tool === 'places') return onpoint?.(from.spot, spotAt(at, event), false);
		const x = Math.max(0, from.block.x + Math.round((event.clientX - from.x) / place.x));
		const y = Math.max(0, from.block.y + Math.round((event.clientY - from.y) / place.y));
		const now = layout.blocks[at]!;
		if (x === now.x && y === now.y) return;
		onmove?.(at, { x, y }, hasMoved);
		hasMoved = true;
	}
	function up(at: number, event: PointerEvent) {
		if (from && tool === 'places') onpoint?.(from.spot, spotAt(at, event), true);
		from = undefined;
		held = undefined;
	}

	const ARROWS: Record<string, [number, number]> = {
		ArrowLeft: [-1, 0],
		ArrowRight: [1, 0],
		ArrowUp: [0, -1],
		ArrowDown: [0, 1]
	};
	function press(at: number, event: KeyboardEvent) {
		const { x, y, across, down } = layout.blocks[at]!;
		const by = ARROWS[event.key];
		const isApply = event.key === 'Enter' || event.key === ' ';
		if (!by && !isApply) return;
		event.preventDefault();
		selected = at;
		if (tool === 'move') {
			if (by) onmove?.(at, { x: Math.max(0, x + by[0]), y: Math.max(0, y + by[1]) }, false);
			return;
		}
		const now = cursor?.block === at ? cursor : { block: at, column: 0, row: 0 };
		if (by) {
			cursor = {
				block: at,
				column: within(now.column + by[0], across),
				row: within(now.row + by[1], down)
			};
			onlook?.(cursor);
		} else {
			cursor = now;
			onpoint?.(now, now, true);
		}
	}
</script>

{#snippet inside(block: Block, at: number)}
	{const { wire, empty, start } = $derived(drawings[at]!)}
	<span
		class={['absolute inset-0', place.x >= SMALLEST_DOT_PX ? 'dots' : 'bg-current opacity-60']}
		style:background-size="{place.x}px {place.y}px"
	></span>
	<svg
		viewBox="0 0 {block.across} {block.down}"
		preserveAspectRatio="none"
		aria-hidden="true"
		class="absolute inset-0 size-full"
	>
		<path d={empty} class="fill-stage" />
		<polyline points={wire} class="wire" />
	</svg>
	{#if start !== undefined}
		<span
			class="absolute aspect-square -translate-1/2 rounded-full bg-current ring-2 ring-stage"
			style:width="{Math.max(10, place.x * 0.8)}px"
			style:left="{((start % block.across) + 0.5) * place.x}px"
			style:top="{(Math.floor(start / block.across) + 0.5) * place.y}px"
		></span>
	{/if}
	{#if cursor?.block === at}
		<span
			class="absolute border-2 border-ring"
			style:left="{cursor.column * place.x}px"
			style:top="{cursor.row * place.y}px"
			style:width="{place.x}px"
			style:height="{place.y}px"
		></span>
	{/if}
{/snippet}

<div class={['overflow-auto rounded-xl bg-stage p-4 text-stage-foreground sm:p-6', className]}>
	<div bind:clientWidth={width}>
		<div
			class="empty-places relative mx-auto"
			style:width="{layout.across * place.x}px"
			style:height="{layout.down * place.y}px"
			style:background-size="{place.x}px {place.y}px"
		>
			{#each layout.blocks as block, at (at)}
				{const look = $derived({
					left: `${block.x * place.x}px`,
					top: `${block.y * place.y}px`,
					width: `${block.across * place.x}px`,
					height: `${block.down * place.y}px`
				})}
				{#if tool}
					<button
						type="button"
						aria-label={nameOf(at)}
						aria-pressed={selected === at}
						class={[
							'absolute touch-none outline-1 outline-current/40 focus-visible:outline-2 focus-visible:outline-ring',
							'aria-pressed:z-10 aria-pressed:text-primary aria-pressed:outline-2 aria-pressed:outline-primary',
							tool === 'move' ? 'cursor-move!' : 'cursor-crosshair!'
						]}
						style:left={look.left}
						style:top={look.top}
						style:width={look.width}
						style:height={look.height}
						onpointerdown={(event) => down(at, event)}
						onpointermove={(event) => move(at, event)}
						onpointerup={(event) => up(at, event)}
						onpointercancel={(event) => up(at, event)}
						onkeydown={(event) => press(at, event)}
						onfocus={() => (selected = at)}
						onblur={() => (cursor = undefined)}
					>
						{@render inside(block, at)}
					</button>
				{:else}
					<span
						class="absolute"
						style:left={look.left}
						style:top={look.top}
						style:width={look.width}
						style:height={look.height}
					>
						{@render inside(block, at)}
					</span>
				{/if}
			{/each}
		</div>
	</div>
</div>

<style>
	.dots {
		background-image: radial-gradient(circle closest-side, currentColor 55%, transparent 65%);
	}
	/* Places where nothing is yet. */
	.empty-places {
		background-image: radial-gradient(
			circle closest-side,
			color-mix(in oklab, currentColor 22%, transparent) 18%,
			transparent 28%
		);
	}
	.wire {
		fill: none;
		stroke: currentColor;
		stroke-width: 1.5px;
		vector-effect: non-scaling-stroke;
		opacity: 0.7;
	}
</style>
