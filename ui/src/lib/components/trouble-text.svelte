<!-- What LedFx says is wrong, and since when: the date too, when it wasn't today. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { Trouble } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { withStop, region } from '$lib/text';

	let { trouble }: { trouble: Trouble } = $props();
	const since = $derived(new Date(trouble.since));
	const isToday = $derived(since.toDateString() === new Date().toDateString());
	const shown = $derived(
		isToday
			? since.toLocaleTimeString(region())
			: since.toLocaleString(region(), { dateStyle: 'medium', timeStyle: 'short' })
	);
</script>

<ParaglideMessage
	message={m.trouble_text_since}
	inputs={{ reason: withStop(trouble.reason), when: shown }}
>
	{#snippet time({ children })}
		<time datetime={trouble.since}>{@render children?.()}</time>
	{/snippet}
</ParaglideMessage>
