<!-- How the wire goes through a few LEDs. lit: LEDs of it that shine, counted along the wire. -->
<script lang="ts">
	import { wireOrder, type Wiring } from '$lib/layout/layout';

	interface Props {
		wiring: Wiring;
		across?: number;
		down?: number;
		lit?: number[];
		/** Only the LEDs. */
		hideWire?: boolean;
		class?: string;
	}
	let { wiring, across = 4, down = 3, lit, hideWire = false, class: className }: Props = $props();

	const points = $derived(
		wireOrder({ across, down }, wiring).map((place) => ({
			x: (place % across) + 0.5,
			y: Math.floor(place / across) + 0.5
		}))
	);
	const isLit = (at: number) => (lit ? lit.includes(at) : at === 0);
</script>

<svg viewBox="0 0 {across} {down}" aria-hidden="true" class={['rounded-md bg-stage', className]}>
	{#if !hideWire}
		<polyline
			points={points.map(({ x, y }) => `${x},${y}`).join(' ')}
			class="fill-none stroke-stage-foreground/50"
			stroke-width="0.08"
			stroke-linejoin="round"
		/>
	{/if}
	{#each points as { x, y }, at (at)}
		<circle
			cx={x}
			cy={y}
			r={isLit(at) ? 0.28 : 0.13}
			class={isLit(at) ? 'fill-primary' : 'fill-stage-foreground'}
		/>
	{/each}
</svg>
