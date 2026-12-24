<!-- A link to another site, in a sentence. It opens in a tab of its own, so that the lights stay in sight. -->
<script lang="ts">
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import type { Snippet } from 'svelte';

	let { href, children }: { href: string; children?: Snippet } = $props();
</script>

<a {href} target="_blank" rel="noreferrer" class="text-link">
	{@render children?.()}<ExternalLinkIcon
		class="ml-1 inline size-3.5 align-[-0.125em]"
		aria-hidden="true"
	/>
</a>
