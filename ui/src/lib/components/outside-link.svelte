<!-- A link to another site, in a sentence. It opens in a tab of its own, so that the lights stay in sight. -->
<script lang="ts">
	import type { Snippet } from 'svelte';

	let { href, children }: { href: string; children?: Snippet } = $props();
</script>

<a {href} target="_blank" rel="noreferrer" class="text-link">{@render children?.()}</a>
