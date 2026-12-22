<!-- A small link to a light, with a dot that says whether it is on. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';

	let { light }: { light: Virtual } = $props();
</script>

<a
	href={href({ name: 'light', id: light.id })}
	class="relative inline-flex max-w-full items-center gap-2 rounded-full border bg-card px-3 py-1 text-sm hover:bg-accent"
>
	<span class={['size-2 shrink-0 rounded-full', light.active ? 'bg-primary' : 'bg-input']}></span>
	<span class="truncate">{light.name}</span>
	<span class="sr-only">{light.active ? m.light_chip_on() : m.light_chip_off()}</span>
</a>
