<!--
	When LedFx comes back as another version than the page was loaded with, the page loads itself again.
	Where that would lose something, it asks.
-->
<script module lang="ts">
	/**
	 * LedFx's own word when the page began, not what the page was made for: a page that a server in
	 * between keeps would load itself for ever. It stays when this notice goes and comes with the menu.
	 */
	let loadedWith = $state<string>();
</script>

<script lang="ts">
	import { tick } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { router } from '$lib/router.svelte';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { hasUnsaved, saved } from '$lib/state/unsaved';

	const ledfx = useLedFx();

	const running = $derived(ledfx.system && `${ledfx.system.version} ${ledfx.system.github_sha}`);
	const isOther = $derived(running !== loadedWith && connection.times > 1);
	let asks = $state(false);

	$effect(() => {
		loadedWith ??= running;
	});
	$effect(() => {
		void router.current; // what was unsaved may have gone with its page
		if (isOther) void loadAgain();
	});

	async function loadAgain() {
		await tick();
		await saved();
		if (!isOther) return;
		asks = hasUnsaved();
		if (!asks) location.reload();
	}
</script>

<div role="status" class="contents">
	{#if isOther && asks}
		<p class="bg-accent banner">
			{m.reload_notice_updated()}
			<!-- The browser asks when something is still unsaved. -->
			<button type="button" class="underline underline-offset-4" onclick={() => location.reload()}>
				{m.reload_notice_load()}
			</button>
		</p>
	{/if}
</div>
