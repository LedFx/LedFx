<!-- What goes with a removal, for its dialog. -->
<script lang="ts">
	import { messageOf } from '$lib/api/errors';
	import ErrorText from './error-text.svelte';

	let { sentences }: { sentences: Promise<string[]> } = $props();
</script>

{#await sentences then shown}
	<ul class="grid gap-1.5 text-sm empty:hidden">
		{#each shown as sentence (sentence)}<li>{sentence}</li>{/each}
	</ul>
{:catch error}
	<ErrorText message={messageOf(error)} />
{/await}
