<script lang="ts">
	import type { Snippet } from 'svelte';

	let { title, children }: { title: string; children: Snippet } = $props();
</script>

<div class="grid place-content-center gap-1 rounded-xl border border-dashed px-6 py-14 text-center">
	<h2 class="font-medium">{title}</h2>
	<div class="max-w-prose text-sm text-balance text-muted-foreground">{@render children()}</div>
</div>
