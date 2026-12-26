<!-- While there is no connection: that it is lost, or that LedFx is away to update itself. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();
	/** It is back in half a minute, on a slow computer in a whole one. */
	const PATIENCE_MS = 120_000;
	let isLate = $state(false);
	$effect(() => {
		const timer = setTimeout(() => (isLate = true), PATIENCE_MS);
		return () => clearTimeout(timer);
	});
</script>

{#if !ledfx.install.isUnderWay}
	{m.app_shell_connection_lost()}
{:else}
	{isLate ? m.update_away_late() : m.update_now_away()}
{/if}
