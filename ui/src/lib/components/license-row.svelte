<!-- Somebody's work, with its license. Pressed, it shows what the license says. -->
<script lang="ts">
	import type { License } from '$lib/api/v2/licenses';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import { connection } from '$lib/state/connection.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import ErrorText from './error-text.svelte';
	import OpenRow from './open-row.svelte';
	import OutsideLink from './outside-link.svelte';
	import ScrollText from './scroll-text.svelte';

	let { license }: { license: License } = $props();
	const { name, version, license: kind, url } = $derived(license);

	/** Undefined until it has been read. */
	let text = $state.raw<string | null>();
	const reading = new Reading(async () => {
		text = await license.text();
	});
	let open = $state(false);
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		if (open && text === undefined) void reading.read();
	});
</script>

<OpenRow {name} detail={version} note={kind} bind:open>
	<p><OutsideLink href={url}>{m.license_row_from({ name })}</OutsideLink></p>
	{#if reading.problem}
		<ErrorText message={reading.problem} />
	{:else if text === undefined}
		<Skeleton class="h-80" />
		<span class="sr-only">{m.shared_loading()}</span>
	{:else if text === null}
		<p class="text-muted-foreground">{m.license_row_no_text()}</p>
	{:else}
		<ScrollText label={m.license_row_text({ name })} {text} />
	{/if}
</OpenRow>
