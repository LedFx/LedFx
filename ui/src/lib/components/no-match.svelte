<!-- A search or a filter that leaves nothing, and the way back to the whole list. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';

	/** text: a whole sentence. showAll: clears what filters. */
	let { text, showAll }: { text: string; showAll: () => void } = $props();
</script>

<p class="text-sm text-muted-foreground">
	{text}
	<button type="button" class="text-link" onclick={showAll}>{m.action_show_all()}</button>
</p>
