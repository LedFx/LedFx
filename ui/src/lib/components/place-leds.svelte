<!-- The way to where the LEDs of a light are, for one that has them in a single row. -->
<script lang="ts">
	import type { VirtualId } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';

	let { id }: { id: VirtualId } = $props();
</script>

<p class="text-sm text-muted-foreground">
	{m.place_leds_ask()}
	<a href={href({ name: 'light-layout', id })} class="text-link">{m.place_leds_go()}</a>
</p>
