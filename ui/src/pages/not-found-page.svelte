<script lang="ts">
	import EmptyState from '$lib/components/empty-state.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import { m } from '$lib/paraglide/messages.js';
</script>

<PageHeader title={m.not_found_title()} />
<EmptyState title={m.not_found_heading()}>
	{m.not_found_about()}
	<a href="#/" class="text-link">{m.shared_all_lights()}</a>
</EmptyState>
