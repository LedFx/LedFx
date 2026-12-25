<script lang="ts">
	// Goes when the classic page does.
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { HAS_CLASSIC_PAGE } from '$lib/classic';
	import { m } from '$lib/paraglide/messages.js';
</script>

{#if HAS_CLASSIC_PAGE}
	<p class="text-sm text-muted-foreground">
		<ParaglideMessage message={m.classic_link_about}>
			{#snippet link({ children })}
				<a href="classic/" class="text-link">{@render children?.()}</a>
			{/snippet}
		</ParaglideMessage>
	</p>
{/if}
