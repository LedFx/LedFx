<!-- How an effect runs over three strips: on through all of them, across them as a picture, or on each. -->
<script lang="ts">
	let { as }: { as: 'line' | 'picture' | 'each' } = $props();

	/** Which LEDs the effect is on now. */
	const LIT = {
		line: (x: number, y: number) => (y === 0 && x > 4) || (y === 1 && x < 3),
		picture: (x: number, y: number) => Math.hypot(x - 3.5, (y - 1) * 1.5) < 2.2,
		each: (x: number) => x > 1 && x < 5
	};
	const LEDS = Array.from({ length: 24 }, (_, i) => ({ x: i % 8, y: Math.floor(i / 8) }));
</script>

<svg viewBox="0 0 8 4.5" aria-hidden="true" class="w-full rounded-md bg-stage">
	{#each LEDS as { x, y } (`${x} ${y}`)}
		<circle
			cx={x + 0.5}
			cy={y * 1.25 + 1}
			r="0.3"
			class={LIT[as](x, y) ? 'fill-primary' : 'fill-stage-foreground/40'}
		/>
	{/each}
</svg>
