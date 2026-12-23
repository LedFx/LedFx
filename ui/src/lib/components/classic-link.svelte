<script lang="ts">
	// Goes with the classic page, before the release candidate of LedFx 3.0.0.
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { m } from '$lib/paraglide/messages.js';
</script>

<p class="text-sm text-muted-foreground">
	<ParaglideMessage message={m.classic_link_about}>
		{#snippet link({ children })}
			<a href="classic/" class="text-link">{@render children?.()}</a>
		{/snippet}
	</ParaglideMessage>
</p>
